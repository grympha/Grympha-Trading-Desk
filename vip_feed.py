"""VIP signal feed (18 Dec 2026): parsed V.I.P TRADES posts for the VIP_SIGNALS paper agent.

Storage: meta `vip_signals` = the last 200 parsed posts {id, epoch, side, lo, hi, sl, tps}, keyed by the
channel message id. The listener reads ONE channel (config `vip.channel`, default ELITE TRADING GROUP, the
private channel that forwards the V.I.P TRADES posts) with the user's own Telegram login (Telethon):
read-only, never sends anything with that login. It needs TG_API_ID / TG_API_HASH in .env and the session
file made once by `vip_login.py`; without them it does nothing. Each logged post gets a confirmation through
the Grympha alert bot. Paper only: nothing here can place an order.
"""
from __future__ import annotations
import json
import logging
import threading
import time
from pathlib import Path

import vip_parse

KEY = 'vip_signals'
KEEP = 200
ROOT = Path(__file__).resolve().parent
SESSION = ROOT / 'vip_user'                 # Telethon adds .session; never committed (.gitignore)
DEFAULT_CHANNEL = 'ELITE TRADING GROUP'


def matches(name, title) -> bool:
    """Channel titles often use styled Unicode letters (bold 𝐄𝐋𝐈𝐓𝐄): compare their plain (NFKC) form."""
    import unicodedata
    return unicodedata.normalize('NFKC', title).lower() in unicodedata.normalize('NFKC', name or '').lower()


def recent(store, since) -> list[dict]:
    try:
        with store.connect() as db:
            row = db.execute('SELECT value FROM meta WHERE key=?', (KEY,)).fetchone()
        return [s for s in (json.loads(row['value']) if row else []) if s.get('epoch', 0) >= since]
    except Exception:
        return []


def add(store, msg_id, epoch, sig) -> bool:
    """Store one parsed post; False when that message id is already stored."""
    with store.connect() as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', (KEY,)).fetchone()
        rows = json.loads(row['value']) if row else []
        if any(r['id'] == msg_id for r in rows):
            return False
        rows = (rows + [dict(id=msg_id, epoch=float(epoch), **sig)])[-KEEP:]
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (KEY, json.dumps(rows)))
    return True


def message_text(sig) -> str:
    return (f"VIP logged (paper): {sig['side']} {sig['lo']:g}-{sig['hi']:g}, SL {sig['sl']:g}, "
            f"TP {'/'.join(f'{t:g}' for t in sig['tps'])}")


def handle(store, msg_id, epoch, text, notify=None) -> dict | None:
    sig = vip_parse.parse(text)
    if sig and add(store, msg_id, epoch, sig):
        if notify:
            try:
                notify(message_text(sig))
            except Exception as exc:
                logging.warning('VIP confirmation not sent: %s', exc)
        return sig
    return None


def _keys():
    from telegram_config import ENV_PATH, _parse
    env = _parse(ENV_PATH)
    try:
        return int(env.get('TG_API_ID', '')), env.get('TG_API_HASH', '')
    except ValueError:
        return None


def _notify(text):
    import telegram_config
    act = telegram_config.active()
    if act:
        telegram_config.send(act[0], act[1], text)


def start(store, cfg=None):
    """Start the listener thread when keys and a logged-in session exist; returns the thread or None."""
    if Path(getattr(store, 'path', '')).resolve() != (ROOT / 'dashboard.sqlite3').resolve():
        return None     # only the bot's own database: tests and tools never open a second login on the session
    keys = _keys()
    if not keys or not keys[1] or not SESSION.with_suffix('.session').exists():
        logging.info('VIP feed off: no TG_API_ID/TG_API_HASH or no vip_user.session (run vip_login.py)')
        return None
    title = ((cfg or {}).get('vip') or {}).get('channel') or DEFAULT_CHANNEL
    th = threading.Thread(target=_loop, args=(store, keys, title), daemon=True, name='vip-feed')
    th.start()
    return th


def _loop(store, keys, title):
    import asyncio
    wait = 30
    while True:
        try:
            if asyncio.run(_listen(store, keys, title)) == 'STOP':
                return
            wait = 30
        except Exception as exc:
            logging.warning('VIP feed error (retry in %ss): %s', wait, exc)
        time.sleep(wait)
        wait = min(wait * 2, 900)


async def _listen(store, keys, title):
    from telethon import TelegramClient, events
    client = TelegramClient(str(SESSION), keys[0], keys[1])
    await client.connect()
    try:
        if not await client.is_user_authorized():
            logging.warning('VIP feed: session not logged in; run vip_login.py')
            return 'STOP'
        chat = None
        async for d in client.iter_dialogs():
            if d.is_channel and matches(d.name, title):
                chat = d.entity
                break
        if chat is None:
            logging.warning('VIP feed: channel %r not found in your chats', title)
            return 'STOP'

        @client.on(events.NewMessage(chats=chat))
        async def _on(ev):
            m = ev.message
            handle(store, m.id, m.date.timestamp(), m.message or '', notify=_notify)

        logging.info('VIP feed listening to %s', title)
        await client.run_until_disconnected()
    finally:
        await client.disconnect()
