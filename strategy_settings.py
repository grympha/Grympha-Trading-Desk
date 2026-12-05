"""Which setups each strategy may use, chosen in the dashboard (Settings → Strategy setups).

Stored in the dashboard database (meta key 'strategy_settings') and read by the bot every
cycle, so changes apply without a restart. Defaults come from config.json until the first save.
BBMA: CSA re-entry, Momentum re-entry, MHV reversal (experimental), and optional `skip_late_atr`
(off when absent; 1-10): skip an entry when the last closed H1 candle is more than that many H1 ATRs
beyond the H1 EMA50 in the trade's direction (bbma_bot.late_in_trend). Added 1 Dec 2026.
Confluence: minimum five-factor score (H4 trend direction is always required), with an
optional score per pair (`pair_scores`) that overrides the default for that pair, and
`skip_extended_r` (default 1.5, 0 = off): skip a signal when price already moved more than that many
stop distances in the signal's direction during the last hour (4 closed M15 candles). Added 30 Nov 2026
after a 1-year replay: +28R over XAUUSD/XAGUSD/BTCUSD/ETHUSD (better on 3 of 4).
Optional `pair_hours` {symbol: {start, end}} (HH:MM MT5 server time, 1 Dec 2026): that pair opens new
Confluence entries only inside its own hours, instead of the Confluence trade window (Settings).
BBMA has the same optional `pair_hours` (5 Dec 2026, from the 1-year trade-hour study): that pair opens new
BBMA entries (all setups) only inside its own hours, instead of the BBMA trade window.
ORB: trading on/off, trading days, skipped months, signals per day, stop-loss buffer/factor, take-profit mode.
"""
from __future__ import annotations
import json
import re

KEY = 'strategy_settings'
BBMA_SETUPS = {'csa_reentry': 'CSA_REENTRY', 'momentum_reentry': 'MOMENTUM_REENTRY', 'mhv': 'MHV_REVERSAL'}
SCORES = (3, 4, 5)
SKIP_EXTENDED_DEFAULT = 1.5
PAIR = re.compile(r'[A-Za-z0-9._#+-]{1,32}')


def defaults(cfg: dict | None = None) -> dict:
    cfg = cfg or {}
    score = int((cfg.get('confluence') or {}).get('min_score', 4))
    return {'bbma': {'csa_reentry': True, 'momentum_reentry': True, 'mhv': bool(cfg.get('enable_mhv', False))},
            'confluence': {'min_score': score if score in SCORES else 4, 'pair_scores': {},
                           'skip_extended_r': SKIP_EXTENDED_DEFAULT},
            'orb': orb_defaults(cfg)}


ORB_KEYS = {'trade', 'skip_weekdays', 'skip_months', 'signals_per_day', 'sl_multiplier',
            'buy_sl_buffer_points', 'sell_sl_buffer_points', 'tp_mode', 'fixed_rr'}


def orb_defaults(cfg: dict | None = None) -> dict:
    o = (cfg or {}).get('orb') or {}
    return {'trade': bool(o.get('trade', False)), 'skip_weekdays': list(o.get('skip_weekdays', [2, 3])),
            'skip_months': list(o.get('skip_months', [12])), 'signals_per_day': int(o.get('signals_per_day', 1)),
            'sl_multiplier': float(o.get('sl_multiplier', 0.9)), 'buy_sl_buffer_points': int(o.get('buy_sl_buffer_points', 60)),
            'sell_sl_buffer_points': int(o.get('sell_sl_buffer_points', 100)), 'tp_mode': o.get('tp_mode', 'dynamic'),
            'fixed_rr': float(o.get('fixed_rr', 2.0))}


def _number(v, lo, hi, name, integer=False):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not lo <= v <= hi:
        raise ValueError(f'{name} must be between {lo} and {hi}')
    if integer:
        if float(v) != int(v):
            raise ValueError(f'{name} must be a whole number')
        return int(v)
    return float(v)


def validate_orb(orb) -> dict:
    if not isinstance(orb, dict) or set(orb) != ORB_KEYS:
        raise ValueError('ORB settings must contain: ' + ', '.join(sorted(ORB_KEYS)))
    if not isinstance(orb['trade'], bool):
        raise ValueError('ORB trade must be true/false')
    days, months = orb['skip_weekdays'], orb['skip_months']
    if not isinstance(days, list) or not all(type(d) is int and 0 <= d <= 4 for d in days) or len(set(days)) != len(days):
        raise ValueError('ORB skipped weekdays must be Mon=0 .. Fri=4')
    if len(days) == 5:
        raise ValueError('ORB must trade on at least one weekday')
    if not isinstance(months, list) or not all(type(m) is int and 1 <= m <= 12 for m in months) or len(set(months)) != len(months):
        raise ValueError('ORB skipped months must be 1 .. 12')
    if len(months) == 12:
        raise ValueError('ORB must trade in at least one month')
    if orb['tp_mode'] not in ('dynamic', 'fixed'):
        raise ValueError('ORB take-profit mode must be dynamic or fixed')
    return {'trade': orb['trade'], 'skip_weekdays': sorted(days), 'skip_months': sorted(months),
            'signals_per_day': _number(orb['signals_per_day'], 1, 3, 'Signals per day', True),
            'sl_multiplier': _number(orb['sl_multiplier'], 0.5, 1.0, 'SL distance factor'),
            'buy_sl_buffer_points': _number(orb['buy_sl_buffer_points'], 0, 2000, 'BUY SL buffer', True),
            'sell_sl_buffer_points': _number(orb['sell_sl_buffer_points'], 0, 2000, 'SELL SL buffer', True),
            'tp_mode': orb['tp_mode'], 'fixed_rr': _number(orb['fixed_rr'], 1.0, 5.0, 'Fixed RR')}


def validate(values) -> dict:
    if not isinstance(values, dict) or set(values) != {'bbma', 'confluence', 'orb'}:
        raise ValueError('Expected bbma, confluence and orb settings')
    bbma, conf, orb = values['bbma'], values['confluence'], values['orb']
    orb = validate_orb(orb)
    late = bbma.get('skip_late_atr', 0) if isinstance(bbma, dict) else 0
    bbma_hours = bbma.get('pair_hours') or {} if isinstance(bbma, dict) else {}
    if isinstance(bbma, dict):
        bbma = {k: v for k, v in bbma.items() if k not in ('skip_late_atr', 'pair_hours')}
    if not isinstance(bbma, dict) or set(bbma) != set(BBMA_SETUPS) or not all(isinstance(v, bool) for v in bbma.values()):
        raise ValueError('BBMA setups must be true/false for: ' + ', '.join(BBMA_SETUPS))
    if not any(bbma.values()):
        raise ValueError('Keep at least one BBMA setup on (or turn BBMA off per pair in Pairs on / off)')
    late = 0.0 if late in (None, 0) else _number(late, 1.0, 10.0, 'BBMA skip-if-late limit (ATR)')
    if late:                                     # stored only when on: off keeps the settings as before
        bbma['skip_late_atr'] = late
    from trade_controls import validate_pair_hours
    bbma_hours = validate_pair_hours(bbma_hours)
    if bbma_hours:                               # stored only when set: none keeps the settings as before
        bbma['pair_hours'] = bbma_hours
    if not isinstance(conf, dict) or 'min_score' not in conf or not set(conf) <= {'min_score', 'pair_scores', 'skip_extended_r', 'pair_hours'} \
            or type(conf['min_score']) is not int or conf['min_score'] not in SCORES:
        raise ValueError('Confluence minimum score must be 3, 4 or 5')
    pairs = conf.get('pair_scores') or {}
    if not isinstance(pairs, dict) or not all(isinstance(k, str) and PAIR.fullmatch(k) and type(v) is int and v in SCORES
                                              for k, v in pairs.items()):
        raise ValueError('Confluence pair scores must be 3, 4 or 5 per pair')
    # a pair set to the default score is the same as no override; keep only real overrides
    pairs = {k: v for k, v in sorted(pairs.items()) if v != conf['min_score']}
    skip = conf.get('skip_extended_r', SKIP_EXTENDED_DEFAULT)   # absent (saved before 30 Nov 2026) = default
    skip = 0.0 if skip in (None, 0) else _number(skip, 0.5, 5.0, 'Confluence skip-if-extended limit (R)')
    from trade_controls import validate_pair_hours
    hours = validate_pair_hours(conf.get('pair_hours') or {})
    out = {'min_score': conf['min_score'], 'pair_scores': pairs, 'skip_extended_r': skip}
    if hours:                                    # stored only when set: none keeps the settings as before
        out['pair_hours'] = hours
    return {'bbma': dict(bbma), 'confluence': out, 'orb': dict(orb)}


def confluence_score(settings: dict, symbol: str) -> int:
    """The minimum Confluence score for one pair: its own score if set, else the default."""
    conf = settings['confluence']
    return int((conf.get('pair_scores') or {}).get(symbol, conf['min_score']))


def load(store, cfg: dict | None = None) -> dict:
    base = defaults(cfg)
    if store is None:
        return base
    try:
        with store.connect() as db:
            row = db.execute('SELECT value FROM meta WHERE key=?', (KEY,)).fetchone()
        if not row:
            return base
        saved = json.loads(row['value'])
        if isinstance(saved, dict):  # settings saved before ORB (or before an ORB option) existed keep their values
            saved['orb'] = {**base['orb'], **(saved.get('orb') or {})}
        return validate(saved)
    except Exception:
        return base  # a damaged value never stops the bot; it falls back to config.json


def save(store, values) -> dict:
    clean = validate(values)
    from pair_controls import entry_lock
    with entry_lock, store.connect() as db:
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (KEY, json.dumps(clean)))
    return clean


def bbma_overrides(settings: dict) -> dict:
    """Extra keys for the BBMA analysis config: MHV switch and the allowed re-entry setup types."""
    b = settings['bbma']
    out = {'enable_mhv': b['mhv'], '_allowed_setups': [t for k, t in BBMA_SETUPS.items() if b[k]]}
    if b.get('skip_late_atr'):
        out['skip_late_atr'] = float(b['skip_late_atr'])
    return out
