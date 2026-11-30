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
"""
from __future__ import annotations

import agent_execution
from trade_controls import controls


def position_fields(c: dict, pos: dict) -> dict:
    """Extra simulated-position fields for dashboard management settings `c` (trade_controls)."""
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


def planner(store, cfg):
    """Callable(agent_id, pos) -> extra position fields for a promoted agent, else {}. Given to the Live
    Test / Quant engine so those modules never import the live bridge themselves."""
    def plan(agent_id, pos):
        try:
            if agent_id not in agent_execution.load(store):
                return {}
            return position_fields(controls(store, cfg), pos)
        except Exception:
            return {}
    return plan
