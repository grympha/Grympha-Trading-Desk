"""Trading on/off and Close all, for this account (Overview) and, on the Admin PC, for each User (Users tab).

This desk (meta `trading_switch`): `off` = switched off here, `admin_off` = Admin switched this User
off through the licence (the User cannot switch it back on). Off = no new entries from any live
strategy or agent and pending entries cancelled; open trades keep their SL/TP and management.
Close all (meta `close_all`): a one-shot request; the executor closes every bot trade opened before it
(B6 Guide trades and manual trades are left alone), then marks it done. The bot checks for a request
every second between cycles, so it is sent within ~5 seconds.
Admin PC (meta `user_trading` {acct: {off, close_all: {id, at}}}): carried to each User in the licence
desk (`desk_fields`), fetched by their launcher within ~2 minutes; `apply_licence` on the User PC.
"""
from __future__ import annotations

import json
import secrets
import time

KEY = 'trading_switch'
CLOSE_KEY = 'close_all'
USERS_KEY = 'user_trading'
GIVE_UP = 300            # a Close all still not finished after 5 minutes is marked done with what is left


def _get(store, key, default=None):
    with store.connect() as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    return json.loads(row['value']) if row else default


def _put(store, key, value):
    with store.connect() as db:
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (key, json.dumps(value)))
    return value


def state(store) -> dict:
    return {'off': False, 'admin_off': False, **(_get(store, KEY) or {})}


def is_off(store) -> bool:
    s = state(store)
    return bool(s['off'] or s['admin_off'])


def set_off(store, off: bool, by='you', now=None) -> dict:
    s = state(store)
    if not off and s['admin_off'] and by != 'admin':
        raise PermissionError('Admin switched trading off for this account: only Admin can switch it back on')
    if by == 'admin':
        s['admin_off'] = bool(off)
    else:
        s['off'] = bool(off)
    s.update(at=time.time() if now is None else now, by=by)
    return _put(store, KEY, s)


def request_close(store, by='you', rid=None, at=None) -> dict:
    now = time.time()
    return _put(store, CLOSE_KEY, dict(id=rid or secrets.token_hex(6), at=now if at is None else float(at),
                                       received=now, by=by, done=None))


def pending(store, now=None):
    """The open Close all request, else None (one older than GIVE_UP is closed off as done)."""
    r = _get(store, CLOSE_KEY)
    if not r or r.get('done'):
        return None
    now = time.time() if now is None else now
    if now - float(r.get('received') or r['at']) > GIVE_UP:
        finish(store, r, left=r.get('left'), now=now, note='Stopped after 5 minutes: check MT5 for trades still open.')
        return None
    return r


def covers(req, row, payload) -> bool:
    """Is this bot trade closed by the request? Opened before it, and not a B6 Guide trade."""
    from daily_target import closes
    return bool(req) and float(row['created']) <= float(req['at']) and closes(payload)


def progress(store, req, left: int, now=None):
    """After an executor cycle: `left` trades the request still covers. None left: done."""
    if left:
        return _put(store, CLOSE_KEY, dict(req, left=left))
    return finish(store, req, left=0, now=now)


def finish(store, req, left=0, now=None, note=None):
    return _put(store, CLOSE_KEY, dict(req, done=time.time() if now is None else now, left=left or 0, note=note))


# ----------------------------------------------------------------------------- Admin PC: each User
def users(store) -> dict:
    return _get(store, USERS_KEY, {}) or {}


def set_user(store, acct, off=None, close_all=False, now=None) -> dict:
    """Admin: switch a User's trading on/off and/or ask their bot to close all; returns their entry."""
    all_ = users(store)
    u = dict(all_.get(str(acct)) or {})
    if off is not None:
        u['off'] = bool(off)
    if close_all:
        u['close_all'] = dict(id=secrets.token_hex(6), at=time.time() if now is None else now)
    all_[str(acct)] = u
    _put(store, USERS_KEY, all_)
    return u


def desk_fields(entry) -> dict:
    """What a User's licence desk carries (nothing when never used, so other licences don't change)."""
    out = {}
    if (entry or {}).get('off'):
        out['trading_off'] = True
    if (entry or {}).get('close_all'):
        out['close_all'] = entry['close_all']
    return out


# ----------------------------------------------------------------------------- User PC
def apply_licence(store, desk) -> None:
    """User PC: follow Admin's switch and a new Close all from the licence desk."""
    desk = desk or {}
    if bool(desk.get('trading_off')) != state(store)['admin_off']:
        set_off(store, bool(desk.get('trading_off')), by='admin')
    req = desk.get('close_all')
    if req and req.get('id') and req['id'] != _get(store, 'close_all_seen'):
        _put(store, 'close_all_seen', req['id'])
        request_close(store, by='admin', rid=req['id'], at=req.get('at'))


def report(store) -> dict:
    """For the results report Admin reads: is trading off here, and the last Close all."""
    s, c = state(store), _get(store, CLOSE_KEY) or {}
    return dict(off=bool(s['off']), admin_off=bool(s['admin_off']),
                close_id=c.get('id'), close_done=c.get('done'), close_left=c.get('left'))
