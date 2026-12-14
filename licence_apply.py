"""The live strategies (BBMA / Confluence / ORB) on a User PC follow the Admin's settings.

Admin PC: `snapshot(store, cfg)` copies the current strategy settings into a licence when it is
issued — setups, Confluence scores / own hours / skip filter, ORB rules, pairs on/off, partial close,
break-even, trailing, BBMA TP mode and Auto Early Exit.
User PC: `apply(store, cfg, strategies, desk)` writes them at every bot start (the User cannot change
them in the dashboard). Strategies not in the licence trade nothing: all their pairs are switched off
(and ORB trading is off). The User keeps their own lots, risk %, position cap and trading hours, and the
pairs on/off and Confluence score / own hours per pair they chose (meta licence_user_choices; until
they choose, Admin's apply).
Follow Admin (desk['follow_admin'], on unless Admin unticks it in the Users tab): the User's own picks are
ignored and Admin's trading hours and position cap apply too; the User keeps only lots and risk sizing.
Follow licences are re-issued automatically when Admin's desk changes (licence_follow.py, Admin PC).
"""
from __future__ import annotations

import json

STRATEGIES = ('BBMA', 'CONFLUENCE', 'ORB')
MGMT_KEYS = ('partial_enabled', 'partial_percent', 'breakeven_enabled', 'breakeven_offset_points',
             'trailing_enabled', 'trailing_start_r', 'trailing_distance_r')


def _meta(store, key, default=None):
    with store.connect() as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    return json.loads(row['value']) if row else default


def snapshot(store, cfg) -> dict:
    from pair_controls import disabled_pairs
    from strategy_settings import load
    from structural_tp import mode
    from trade_controls import controls
    t = controls(store, cfg)
    return dict(strategy_settings=load(store, cfg), disabled_pairs=disabled_pairs(store),
                management={k: t[k] for k in MGMT_KEYS}, bbma_tp_mode=mode(store),
                trade_windows=t['trade_windows'], max_positions=t['max_positions'],
                auto_early_exit=_meta(store, 'auto_early_exit'))


def summary(store, cfg) -> dict:
    """{strategy: pairs switched on} for the Users tab."""
    from pair_controls import disabled_pairs
    configured = _meta(store, 'strategies', {}) or {}
    off = disabled_pairs(store)
    return {s: [p for p in (configured.get(s) or {}).get('symbols', []) if p not in off.get(s, [])] for s in STRATEGIES}


def apply(store, cfg, strategies, desk) -> dict:
    """User PC: the licensed strategies with the Admin's settings; the others switched off."""
    import strategy_settings as ss
    from pair_controls import save as save_pairs
    from structural_tp import save_mode
    from trade_controls import controls, validate
    licensed = set(strategies or [])
    desk = desk or {}
    settings = desk.get('strategy_settings') or ss.load(store, cfg)
    settings = json.loads(json.dumps(settings))
    if 'ORB' not in licensed:
        settings.setdefault('orb', {})['trade'] = False
    follow = desk.get('follow_admin', True) is not False
    choices = {} if follow else (_meta(store, 'licence_user_choices', {}) or {})   # the User's own picks (dashboard_access)
    if 'CONFLUENCE' in licensed:
        for k in ('pair_scores', 'pair_hours'):
            if k in choices:
                settings.setdefault('confluence', {})[k] = choices[k]
    if 'BBMA' in licensed and 'bbma_pair_hours' in choices:
        settings.setdefault('bbma', {})['pair_hours'] = choices['bbma_pair_hours']
    try:
        ss.save(store, settings)
    except ValueError:                                             # a stale pick never blocks Admin's settings
        settings['confluence'] = json.loads(json.dumps((desk.get('strategy_settings') or ss.load(store, cfg))['confluence']))
        ss.save(store, settings)
    configured = _meta(store, 'strategies', {}) or {}
    admin_off = desk.get('disabled_pairs') or {}
    user_off = choices.get('disabled_pairs') or {}
    off = {}
    for s in STRATEGIES:
        mine = list((configured.get(s) or {}).get('symbols', []))
        chosen = user_off[s] if s in user_off else admin_off.get(s, [])
        off[s] = mine if s not in licensed else [p for p in chosen if p in mine]
    save_pairs(store, off)
    hours = {k: desk[k] for k in ('trade_windows', 'max_positions') if follow and k in desk}
    if desk.get('management') or hours:
        cur = {k: v for k, v in controls(store, cfg).items() if k != 'strategy_lots'}
        cur.update({k: desk['management'][k] for k in MGMT_KEYS if k in (desk.get('management') or {})})
        cur.update(hours)
        values = validate(cur)
        with store.connect() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('trade_controls', json.dumps(values)))
    if desk.get('bbma_tp_mode') in ('existing', 'structural'):
        save_mode(store, {'mode': desk['bbma_tp_mode']})
    if desk.get('auto_early_exit') is not None:
        with store.connect() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('auto_early_exit', json.dumps(desk['auto_early_exit'])))
    return dict(strategies=sorted(licensed), pairs_on={s: [p for p in (configured.get(s) or {}).get('symbols', []) if p not in off[s]]
                                                       for s in STRATEGIES})
