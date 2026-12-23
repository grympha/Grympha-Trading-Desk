"""Daily profit target and daily loss limit (Settings -> Trade management, `daily_target` / `daily_loss` in the
account currency; 0 = off). Either one, when reached, stops the bot for the day the same way.

Today's bot result = P/L of every deal booked today on a position the bot opened, also when it was closed by
phone or web (those closing deals carry magic 0) (profit + commission + swap + fee) + the floating P/L (profit + swap) of the bot's positions opened today; trades still open from an
earlier day count only once they close. No hit in the first 15 minutes after server midnight (wide spreads). The day follows the MT5 server clock
and resets at server midnight, like the dashboard's daily history. When the result reaches the target:
every open bot position is closed at market (B6 Guide agent trades run for days: they are neither counted
nor closed), the bot's pending entries are cancelled and no new entry is
opened until the next server day. Manual trades are never counted or touched; Live Test simulation is
unaffected. The hit is remembered for the day (the closes must not re-open trading); a changed target
re-arms it. Checked once per bot cycle, so the final total can land a little above or below the target.
Auto increase (`daily_target_step` > 0, `daily_target_steps` times): the targets form a ladder (e.g. 150, 160,
170 ... up to target + steps x step). After a target close, once no bot trade is open, trading resumes aiming for
the next rung; after a closed loss the target drops back to the first rung above the day's closed result (reached 170, fell to
145: next close at 150; fell to 155: at 160). Reaching the top rung stops the day. Once the bot has resumed after a target, the loss line moves up to breakeven (day result 0)
unless `daily_target_breakeven` is off.
A loss-limit hit always stops the day.
"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone

STATE_KEY = 'daily_target_state'
LOOKBACK_DAYS = 60   # deal history read, to find the opening deal of a trade closed today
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
    deals = mt5.history_deals_get(datetime.fromtimestamp(start - LOOKBACK_DAYS * 86400, timezone.utc),
                                  datetime.fromtimestamp(end + 2 * 86400, timezone.utc))
    positions = mt5.positions_get()
    if deals is None or positions is None:
        raise RuntimeError('Broker deals/positions unavailable')
    def pid(d):
        return int(getattr(d, 'position_id', 0) or 0)
    own = {pid(d) for d in deals if int(getattr(d, 'magic', 0)) in magics} - {0}
    realised, seen = 0.0, set()
    for d in deals:
        ours = int(getattr(d, 'magic', 0)) in magics or pid(d) in own
        if not ours or d.ticket in seen or pid(d) in skip:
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


def rung_above(state, total) -> float:
    """The first ladder target above `total`: target, target + step, ... (no ladder: the target)."""
    target, step = float(state.get('target') or 0), float(state.get('step') or 0)
    if step <= 0 or total < target:
        return target
    return round(target + (math.floor((total - target) / step + 1e-9) + 1) * step, 2)


def top(state) -> float:
    """The last ladder target: the step the first target close reached + `steps` increases."""
    if state.get('top') is not None:
        return float(state['top'])
    return float(state.get('target') or 0) + float(state.get('step') or 0) * int(state.get('steps') or 0)


def first_top(state, total) -> float:
    target, step = float(state.get('target') or 0), float(state.get('step') or 0)
    reached = rung_above(state, total) - step if step > 0 else target
    return round(max(target, reached) + step * int(state.get('steps') or 0), 2)


def next_goal(state) -> float:
    """After a target close: the rung above both the target just reached and the day's result."""
    return rung_above(state, max(float(state.get('goal') or 0), float(state.get('hit_total') or 0)))


def resumes(state) -> bool:
    """A target hit that trading comes back from (a rung left below the top); a loss-limit hit never does."""
    return bool(state.get('hit') and state.get('reason') == 'target' and float(state.get('step') or 0) > 0
                and next_goal(state) <= top(state) + 1e-9)


def open_bot_trades(ex, skip) -> bool:
    """Any bot position still open (B6 Guide's left out)? Unknown counts as open."""
    from demo_execution import MAGIC
    positions = ex.mt5.positions_get()
    return positions is None or any(int(p.magic) in set(MAGIC.values()) and int(getattr(p, 'identifier', 0) or 0)
                                    not in skip for p in positions)


def load_state(store):
    with store.connect() as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', (STATE_KEY,)).fetchone()
    return json.loads(row['value']) if row else {}


def evaluate(ex):
    """Update today's state for executor `ex`; returns it. state['hit'] = stop and close for the day."""
    from trade_controls import controls
    c = controls(ex.store, ex.cfg)
    target, loss = float(c.get('daily_target') or 0), float(c.get('daily_loss') or 0)
    step, steps = float(c.get('daily_target_step') or 0), int(c.get('daily_target_steps') or 0)
    be_lock = c.get('daily_target_breakeven', True) is not False
    now_server = ex.server_epoch((ex.cfg.get('symbols') or ['XAUUSD'])[0])
    day = datetime.fromtimestamp(day_window(now_server)[0], timezone.utc).date().isoformat()
    old = load_state(ex.store)
    same = (old.get('day') == day and old.get('target') == target and float(old.get('loss') or 0) == loss
            and float(old.get('step') or 0) == step and int(old.get('steps') or 0) == steps)
    state = old if same else dict(day=day, target=target, loss=loss, step=step, steps=steps, hit=False)
    state.setdefault('goal', target)
    state.setdefault('steps_done', 0)
    state.pop('error', None)
    try:
        skip = b6_positions(ex)                                    # B6 Guide trades: not counted, not closed
        realised, floating = day_result(ex.mt5, ex.cfg, now_server, skip=skip)
        state.update(realised=round(realised, 2), floating=round(floating, 2), total=round(realised + floating, 2))
        settled = now_server - day_window(now_server)[0] >= ROLLOVER_SECONDS   # midnight spreads: no close yet
        total = realised + floating
        if step > 0 and not state['hit'] and state['steps_done'] > 0:   # after a closed loss: back down the ladder
            state['goal'] = min(float(state['goal']), rung_above(state, realised))   # open-trade dips don't count
        goal = float(state['goal'])
        # after a target (auto increase resumed) the loss line moves up to breakeven: a target day never ends in a loss
        floor = 0.0 if be_lock and state['steps_done'] > 0 else -loss if loss > 0 else None
        state['breakeven'] = be_lock
        reason = 'target' if target > 0 and total >= goal else 'loss' if floor is not None and total <= floor else None
        if settled and not state['hit'] and reason:
            state.update(hit=True, reason=reason, hit_epoch=time.time(), hit_total=total)
            if reason == 'target' and state.get('top') is None:
                state['top'] = first_top(state, total)
        elif resumes(state) and not open_bot_trades(ex, skip):
            # auto increase: the target close is done, trade on for `step` more
            state.update(hit=False, reason=None, steps_done=state['steps_done'] + 1, goal=next_goal(state),
                         resumed_epoch=time.time())
    except Exception as exc:                            # unknown P/L: no close, trading as before
        state['error'] = str(exc)[:160]
    state.update(updated=time.time(), currency=getattr(ex.mt5.account_info(), 'currency', ''))
    with ex.store.connect() as db:
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (STATE_KEY, json.dumps(state)))
    return state


def describe(state):
    cur = state.get('currency') or ''
    if state.get('reason') == 'loss' and int(state.get('steps_done') or 0) > 0 and state.get('breakeven', True):
        return (f"Day fell back to breakeven after reaching the target ({state.get('hit_total', 0):.2f} {cur}): "
                f"bot trades closed and no new entries until MT5 server midnight.").replace('  ', ' ')
    if state.get('reason') == 'loss':
        return (f"Daily loss limit reached ({state.get('hit_total', 0):.2f}, limit -{state.get('loss', 0):g} {cur}): "
                f"bot trades closed and no new entries until MT5 server midnight.").replace('  ', ' ')
    goal = state.get('goal', state.get('target', 0))
    if resumes(state):
        return (f"Daily target reached ({state.get('hit_total', 0):.2f} of {goal:g} {cur}): bot trades closed; "
                f"trading resumes once they are closed, next target {next_goal(state):g} "
                f"(top {top(state):g}).").replace('  ', ' ')
    return (f"Daily target reached ({state.get('hit_total', 0):.2f} of {goal:g} {cur}): "
            f"bot trades closed and no new entries until MT5 server midnight.").replace('  ', ' ')
