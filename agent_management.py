"""Dashboard trade management (break-even / trailing / partial) for PROMOTED Live Test agents.

The user chose: an agent with Trade live ON follows the dashboard's Settings → Trade management, in its
simulation AND its live trade, so simulation and live stay the same. It works by adding the dashboard
settings to the agent's SIMULATED position when it opens; the simulator then keeps the tightest of the
agent's own stop and the dashboard stop, and the live mirror (agent_execution.mirror) copies every
simulated stop move and partial to the broker. No broker call happens here.

Same meaning as trade_management.manage for BBMA / Confluence / ORB:
  * trailing: from trailing_start_r, trailing_distance_r behind price (R = initial risk);
  * break-even and the partial fire when TP1 is reached, and only a trade with a first target before its
    final target has a TP1. Agents give a TP1 only through their own partial (partial_price); then
    break-even moves the stop to entry + breakeven_offset_points, and the agent's own partial stays the
    TP1 partial (the dashboard does not add a second one). Single-target agents get the trailing only.
Settings are captured when the simulated trade opens ("applies to new entries; open positions keep
their plan"), the same as the dashboard does for the strategies.

Per-agent settings (meta `agent_management`, set in the agent's Settings popup), each part optional:
  * exits {'breakeven_r': R or None, 'trailing': bool} replace the dashboard rules for that agent:
    break-even at `breakeven_r` R (stop to entry + the dashboard breakeven_offset_points), trailing only
    if `trailing` is true (dashboard start/distance). Without them the agent follows the dashboard.
  * 'window' {'enabled','start','end'} (HH:MM, MT5 server time, like the strategies' trade windows):
    no NEW simulated entry outside it (SKIP OUTSIDE_TRADE_WINDOW), so no live entry either; open
    trades are not affected.
  * 'stop_points' (MT5 points): a fixed stop that distance from the fill replaces the agent's own stop
    on NEW entries (simulation, so also the live trade, which copies the simulated stop). R is measured
    on that stop. A trade whose own target is then less than 1R away is skipped (RR_TOO_LOW_FIXED_STOP).
"""
from __future__ import annotations

import json
import math

import agent_execution
from trade_controls import controls, validate_windows, in_trade_window, server_minute

KEY = 'agent_management'


def validate_override(value) -> dict:
    if not isinstance(value, dict) or not value or set(value) - {'breakeven_r', 'trailing', 'window', 'stop_points'}:
        raise ValueError('Expected breakeven_r / trailing, window and/or stop_points')
    out = {}
    if 'stop_points' in value:
        sp = value['stop_points']
        if isinstance(sp, bool) or not isinstance(sp, (int, float)) or not math.isfinite(sp) or not 1 <= sp <= 1_000_000:
            raise ValueError('Fixed stop must be 1 to 1,000,000 points')
        out['stop_points'] = float(sp)
    if 'breakeven_r' in value or 'trailing' in value:
        be = value.get('breakeven_r')
        if be is not None:
            if isinstance(be, bool) or not isinstance(be, (int, float)) or not math.isfinite(be) or not 0 < be <= 20:
                raise ValueError('Break-even must be above 0R and up to 20R')
            be = float(be)
        trailing = value.get('trailing', False)
        if not isinstance(trailing, bool):
            raise ValueError('trailing must be true or false')
        out.update(breakeven_r=be, trailing=trailing)
    if 'window' in value:
        out['window'] = validate_windows({'BBMA': value['window']})['BBMA']   # same rules as the strategies
    return out


def has_custom_exits(o) -> bool:
    return bool(o) and 'trailing' in o


def load_overrides(store) -> dict:
    """{agent_id: {'breakeven_r', 'trailing'}}; {} if none or unreadable."""
    try:
        with store.connect() as db:
            row = db.execute('SELECT value FROM meta WHERE key=?', (KEY,)).fetchone()
        value = json.loads(row['value']) if row else {}
        out = {}
        for aid, v in (value.items() if isinstance(value, dict) else ()):
            try:
                out[aid] = validate_override(v)
            except ValueError:
                pass
        return out
    except Exception:
        return {}


def save_override(store, agent_id, value) -> dict:
    """Set one agent's management override (None = follow the dashboard). Returns all overrides."""
    if not isinstance(agent_id, str) or not agent_id or len(agent_id) > 300:
        raise ValueError('Expected agent_id')
    clean = None if value is None else validate_override(value)
    with store.connect() as db:
        if clean is not None and not db.execute('SELECT 1 FROM live_test_agents WHERE id=?', (agent_id,)).fetchone():
            raise ValueError('Unknown Live Test agent')
        row = db.execute('SELECT value FROM meta WHERE key=?', (KEY,)).fetchone()
        current = json.loads(row['value']) if row else {}
        if not isinstance(current, dict):
            current = {}
        if clean is None:
            current.pop(agent_id, None)
        else:
            current[agent_id] = clean
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (KEY, json.dumps(current)))
    return current


def position_fields(c: dict, pos: dict, override: dict | None = None) -> dict:
    """Extra simulated-position fields for dashboard management settings `c` (trade_controls), or for
    the agent's own override when it has one."""
    if has_custom_exits(override):
        return _override_fields(c, pos, override)
    out = {}
    if c.get('trailing_enabled'):
        out.update(mgmt_trail_activation_r=float(c['trailing_start_r']),
                   mgmt_trail_distance_r=float(c['trailing_distance_r']))
    tp1, risk = pos.get('partial_price'), pos.get('risk') or 0.0
    if c.get('breakeven_enabled') and tp1 is not None and risk > 0:
        sign = 1 if pos['side'] == 'BUY' else -1
        reach = sign * (float(tp1) - pos['entry_price']) / risk
        if reach > 0:
            out.update(mgmt_be_trigger_r=round(reach, 6),
                       mgmt_be_offset_points=float(c.get('breakeven_offset_points') or 0.0))
    if out:
        out['dashboard_management'] = dict(
            trailing=[c['trailing_start_r'], c['trailing_distance_r']] if c.get('trailing_enabled') else None,
            breakeven_offset_points=c.get('breakeven_offset_points') if 'mgmt_be_trigger_r' in out else None)
    return out


def _override_fields(c, pos, o):
    out = {}
    if o.get('trailing'):
        out.update(mgmt_trail_activation_r=float(c['trailing_start_r']),
                   mgmt_trail_distance_r=float(c['trailing_distance_r']))
    if o.get('breakeven_r'):
        out.update(mgmt_be_trigger_r=float(o['breakeven_r']),
                   mgmt_be_offset_points=float(c.get('breakeven_offset_points') or 0.0))
    out['dashboard_management'] = dict(
        custom=True, breakeven_r=o.get('breakeven_r'),
        breakeven_offset_points=c.get('breakeven_offset_points') if o.get('breakeven_r') else None,
        trailing=[c['trailing_start_r'], c['trailing_distance_r']] if o.get('trailing') else None)
    return out


def planner(store, cfg):
    """Callable(agent_id, pos) -> extra position fields for a promoted agent, else {}. Given to the Live
    Test / Quant engine so those modules never import the live bridge themselves."""
    def plan(agent_id, pos):
        try:
            if agent_id not in agent_execution.load(store):
                return {}
            return position_fields(controls(store, cfg), pos, load_overrides(store).get(agent_id))
        except Exception:
            return {}

    offset = (cfg or {}).get('tick_timestamp_offset_hours') or 0

    def entry_block(agent_id, now):
        """(reason, detail) when a promoted agent's own trading hours forbid a new entry now, else None."""
        try:
            if agent_id not in agent_execution.load(store):
                return None
            win = (load_overrides(store).get(agent_id) or {}).get('window')
            if win and not in_trade_window({'A': win}, 'A', server_minute(now, offset)):
                return ('OUTSIDE_TRADE_WINDOW',
                        f"Outside this agent's trading hours ({win['start']}-{win['end']} MT5 server time)")
        except Exception:
            return None
        return None

    def entry_signal(agent_id, signal, quote):
        """(signal, block): the signal with a promoted agent's fixed stop applied, and a (reason, detail)
        SKIP when that stop leaves the target under 1R. Unchanged (signal, None) otherwise."""
        try:
            if agent_id not in agent_execution.load(store):
                return signal, None
            pts = (load_overrides(store).get(agent_id) or {}).get('stop_points')
            return (apply_fixed_stop(signal, quote, pts) if pts else (signal, None))
        except Exception:
            return signal, None

    plan.entry_block = entry_block
    plan.entry_signal = entry_signal
    return plan


def apply_fixed_stop(signal, quote, points):
    """Replace the signal's stop with one `points` MT5 points from the fill (BUY Ask / SELL Bid, or the
    agent's own entry_price). Returns (signal, block)."""
    buy = signal['side'] == 'BUY'
    sign = 1 if buy else -1
    entry = float(signal.get('entry_price') or (quote.ask if buy else quote.bid))
    dist = float(points) * quote.point
    sl = round(entry - sign * dist, quote.digits)
    tp = signal.get('initial_tp')
    if tp is not None and sign * (float(tp) - entry) < dist:
        return signal, ('RR_TOO_LOW_FIXED_STOP',
                        f'target {sign * (float(tp) - entry) / dist:.2f}R away with the fixed {points:g}-point stop')
    extra = dict(signal.get('extra') or {}, fixed_stop_points=float(points), agent_stop_loss=signal['initial_sl'])
    return dict(signal, initial_sl=sl, extra=extra), None
