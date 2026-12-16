"""Daily profit target and daily loss limit (Settings -> Trade management, `daily_target` / `daily_loss` in the
account currency; 0 = off). Either one, when reached, stops the bot for the day the same way.

Today's bot result = P/L of every deal booked today with a bot magic number (profit + commission + swap +
fee) + the floating P/L (profit + swap) of the bot's positions opened today; trades still open from an
earlier day count only once they close. No hit in the first 15 minutes after server midnight (wide spreads). The day follows the MT5 server clock
and resets at server midnight, like the dashboard's daily history. When the result reaches the target:
every open bot position is closed at market (B6 Guide agent trades run for days: they are neither counted
nor closed), the bot's pending entries are cancelled and no new entry is
opened until the next server day. Manual trades are never counted or touched; Live Test simulation is
unaffected. The hit is remembered for the day (the closes must not re-open trading); a changed target
re-arms it. Checked once per bot cycle, so the final total can land a little above or below the target.
"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone

STATE_KEY = 'daily_target_state'
ROLLOVER_SECONDS = 15 * 60   # first minutes after server midnight: spreads are wide, the target waits
HOLDS_THROUGH = ('B6_GUIDE',)   # H4 agents whose trades run for days: the target close leaves them open


def closes(payload) -> bool:
    """Is this open bot trade closed when the target is hit? (B6 Guide trades are left to their own SL/TP.)"""
    return str((payload or {}).get('agent_id') or '').split('|')[0] not in HOLDS_THROUGH


def day_window(server_epoch):
    """[start, end) of the MT5 server day holding `server_epoch` (server wall time written as UTC)."""
    start = int(server_epoch) // 86400 * 86400
    return start, start + 86400


def day_result(mt5, cfg, server_epoch, magics=None, skip=()):
    """(closed today, floating now) for the bot's own trades, without the positions in `skip` (B6 Guide).
    Raises when the broker data is missing."""
    if magics is None:
        from demo_execution import MAGIC
        magics = set(MAGIC.values())
    start, end = day_window(server_epoch)
    correction = float((cfg or {}).get('history_timestamp_offset_hours', 0) or 0)
    deals = mt5.history_deals_get(datetime.fromtimestamp(start - 2 * 86400, timezone.utc),
                                  datetime.fromtimestamp(end + 2 * 86400, timezone.utc))
    positions = mt5.positions_get()
    if deals is None or positions is None:
        raise RuntimeError('Broker deals/positions unavailable')
    realised, seen = 0.0, set()
    for d in deals:
        if int(getattr(d, 'magic', 0)) not in magics or d.ticket in seen or int(getattr(d, 'position_id', 0) or 0) in skip:
            continue
        stamp = d.time_msc / 1000 if getattr(d, 'time_msc', 0) else getattr(d, 'time', None)
        if stamp is None or not start <= float(stamp) - correction * 3600 < end:
            continue
        seen.add(d.ticket)
        realised += sum(float(getattr(d, k, 0) or 0) for k in ('profit', 'commission', 'swap', 'fee'))
    def opened_today(p):   # yesterday's open trades are not today's profit (no time: counted)
        t = getattr(p, 'time', None)
        return t is None or float(t) - correction * 3600 >= start
    floating = sum(float(p.profit) + float(getattr(p, 'swap', 0) or 0) for p in positions
                   if int(p.magic) in magics and int(getattr(p, 'identifier', 0) or 0) not in skip and opened_today(p))
    if not (math.isfinite(realised) and math.isfinite(floating)):
        raise RuntimeError('Non-finite broker P/L')
    return realised, floating


def b6_positions(ex) -> set:
    """MT5 position ids of the B6 Guide trades in this bot's ledger (position id, else the order comment)."""
    held = [p for p in (json.loads(r['payload']) for r in ex.rows()) if not closes(p)]
    ids = {int(p['position_id']) for p in held if p.get('position_id')}
    tags = {p['tag'] for p in held if not p.get('position_id') and p.get('tag')}
    if tags:
        ids |= {int(v.identifier) for v in (ex.mt5.positions_get() or []) if getattr(v, 'comment', None) in tags}
    return ids


def load_state(store):
    with store.connect() as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', (STATE_KEY,)).fetchone()
    return json.loads(row['value']) if row else {}


def evaluate(ex):
    """Update today's state for executor `ex`; returns it. state['hit'] = stop and close for the day."""
    from trade_controls import controls
    c = controls(ex.store, ex.cfg)
    target, loss = float(c.get('daily_target') or 0), float(c.get('daily_loss') or 0)
    now_server = ex.server_epoch((ex.cfg.get('symbols') or ['XAUUSD'])[0])
    day = datetime.fromtimestamp(day_window(now_server)[0], timezone.utc).date().isoformat()
    old = load_state(ex.store)
    same = old.get('day') == day and old.get('target') == target and float(old.get('loss') or 0) == loss
    state = old if same else dict(day=day, target=target, loss=loss, hit=False)
    state.pop('error', None)
    try:
        skip = b6_positions(ex)                                    # B6 Guide trades: not counted, not closed
        realised, floating = day_result(ex.mt5, ex.cfg, now_server, skip=skip)
        state.update(realised=round(realised, 2), floating=round(floating, 2), total=round(realised + floating, 2))
        settled = now_server - day_window(now_server)[0] >= ROLLOVER_SECONDS   # midnight spreads: no close yet
        total = realised + floating
        reason = 'target' if target > 0 and total >= target else 'loss' if loss > 0 and total <= -loss else None
        if settled and not state['hit'] and reason:
            state.update(hit=True, reason=reason, hit_epoch=time.time(), hit_total=total)
    except Exception as exc:                            # unknown P/L: no close, trading as before
        state['error'] = str(exc)[:160]
    state.update(updated=time.time(), currency=getattr(ex.mt5.account_info(), 'currency', ''))
    with ex.store.connect() as db:
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (STATE_KEY, json.dumps(state)))
    return state


def describe(state):
    cur = state.get('currency') or ''
    if state.get('reason') == 'loss':
        return (f"Daily loss limit reached ({state.get('hit_total', 0):.2f}, limit -{state.get('loss', 0):g} {cur}): "
                f"bot trades closed and no new entries until MT5 server midnight.").replace('  ', ' ')
    return (f"Daily target reached ({state.get('hit_total', 0):.2f} of {state.get('target', 0):g} {cur}): "
            f"bot trades closed and no new entries until MT5 server midnight.").replace('  ', ' ')
