"""Live Test variants: a copy of a paper agent with fixed exit, stop and hours rules in config['variant_rules']
(not 'variant': the IFVG agent already uses that key for its own setup name).

Block keys (an "own" or empty choice is left out, so the same choice always gives the same config id):
  breakeven  'off' | {'r', 'offset_points'}
  trailing   'off' | {'start_r', 'distance_r'}
  stop_points number
  window     {'start', 'end'}  HH:MM MT5 server time
"""
import copy

import trade_controls

FIELD = 'variant_rules'
KEYS = {'breakeven', 'trailing', 'stop_points', 'window'}


def _num(value, lo, hi, name, low_open=False):
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'{name} must be a number')
    if v != v or v > hi or v < lo or (low_open and v <= lo):
        raise ValueError(f'{name} must be {"above" if low_open else "from"} {lo:g} and up to {hi:g}')
    return v


def _rule(raw, name, fields):
    if raw in (None, 'own'):
        return None
    if raw == 'off':
        return 'off'
    if not isinstance(raw, dict) or set(raw) != {f[0] for f in fields}:
        raise ValueError(f'{name} must be own, off or set to values')
    return {k: _num(raw[k], lo, hi, f'{name} {label}', low_open) for k, label, lo, hi, low_open in fields}


def normalise(raw: dict) -> dict:
    """The clean variant block, or ValueError with a message for the dashboard."""
    if not isinstance(raw, dict) or set(raw) - KEYS:
        raise ValueError('Unknown variant setting')
    clean = {}
    be = _rule(raw.get('breakeven'), 'Break-even', [('r', 'R', 0, 20, True), ('offset_points', 'offset', 0, 1000, False)])
    tr = _rule(raw.get('trailing'), 'Trailing', [('start_r', 'start R', .1, 10, False), ('distance_r', 'distance R', .1, 10, False)])
    if be is not None:
        clean['breakeven'] = be
    if tr is not None:
        clean['trailing'] = tr
    if raw.get('stop_points') not in (None, ''):
        clean['stop_points'] = _num(raw['stop_points'], 1, 1_000_000, 'Fixed stop points')
    if raw.get('window') is not None:
        w = raw['window']
        if not isinstance(w, dict):
            raise ValueError('Hours need From and To')
        clean['window'] = trade_controls.validate_pair_hours({'hours': w})['hours'].copy()
    if not clean:
        raise ValueError('Change at least one rule from the agent\'s own')
    return clean


def is_variant(config) -> bool:
    return isinstance((config or {}).get(FIELD), dict)


def make_config(base_config: dict, variant: dict) -> dict:
    cfg = copy.deepcopy(base_config or {})
    cfg[FIELD] = copy.deepcopy(variant)
    return cfg


def apply_exits(pos: dict, variant: dict) -> None:
    be, tr = variant.get('breakeven'), variant.get('trailing')
    if be == 'off':
        for k in ('be_trigger_r', 'be_offset_points', 'be_on_partial'):
            pos.pop(k, None)
    elif be:
        pos.update(be_trigger_r=be['r'], be_offset_points=be['offset_points'], be_on_partial=False)
    if tr == 'off':
        for k in ('trail_activation_r', 'trail_distance_r'):
            pos.pop(k, None)
    elif tr:
        pos.update(trail_activation_r=tr['start_r'], trail_distance_r=tr['distance_r'])


def entry_block(variant: dict, now: float, offset_hours: float):
    w = variant.get('window')
    if not w:
        return None
    minute = trade_controls.server_minute(now, offset_hours or 0)
    if trade_controls.in_trade_window({'A': dict(w, enabled=True)}, 'A', minute):
        return None
    return ('OUTSIDE_TRADE_WINDOW',
            f"Outside this variant's trading hours ({w['start']}-{w['end']} MT5 server time)")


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


def adjust_signal(variant: dict, signal: dict, quote):
    if variant.get('stop_points'):
        return apply_fixed_stop(signal, quote, variant['stop_points'])
    return signal, None


def describe(variant: dict) -> str:
    parts = []
    be, tr = variant.get('breakeven'), variant.get('trailing')
    if be == 'off':
        parts.append('no BE')
    elif be:
        parts.append(f"BE {be['r']:g}R")
    if tr == 'off':
        parts.append('no trail')
    elif tr:
        parts.append(f"trail {tr['start_r']:g}R/{tr['distance_r']:g}R")
    if variant.get('stop_points'):
        parts.append(f"stop {variant['stop_points']:g} pt")
    if variant.get('window'):
        parts.append(f"{variant['window']['start']}–{variant['window']['end']}")
    return ', '.join(parts)
