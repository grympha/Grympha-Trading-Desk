"""Who may do what in the dashboard (Admin vs licensed User; see licence.py). Enforced by the server on
every request, not only by hiding tabs: a User's browser cannot read Admin-only data or send Admin-only
changes with a hand-made request.

User may change (Settings): lots per pair and per strategy, risk-based sizing and risk %, the position
cap, the strategy trading hours and the portfolio risk limits; for their licensed live strategies the
pairs on/off and Confluence score and own hours per pair (default = Admin's, kept in meta
licence_user_choices so a licence update does not undo them); Telegram alerts; plus the safety actions
(acknowledge a duplicate bot, back up the database). Everything else that changes trading is Admin only:
strategy setups, default score, skip filters, ORB rules, trade management, early exit, TP mode, agent
rules, Quant runs and the Users tab. With the Live Test tab a User may Start and Pause single agents and
switch Trade live on or off for them (kept in licence_user_choices); the agents Admin's licence set live,
variants and Start/Pause all stay Admin's.
"""
from __future__ import annotations

USER_POSTS = frozenset({'/api/controls', '/api/strategy-lots', '/api/portfolio-controls', '/api/telegram-prefs',
                        '/api/telegram-test', '/api/duplicate-ack', '/api/backup-now',
                        '/api/strategy-settings', '/api/pair-controls', '/api/record-gate',
                        '/api/trading-switch', '/api/close-all'})   # merged: only the User's own choices
CHOICES_KEY = 'licence_user_choices'   # meta: what the User chose; kept when the licence is applied again
USER_CONTROL_KEYS = ('pair_lots', 'risk_enabled', 'risk_percent', 'daily_target', 'daily_loss', 'daily_target_step', 'daily_target_steps', 'daily_target_breakeven', 'max_positions', 'trade_windows')
LOT_CONTROL_KEYS = ('pair_lots', 'risk_enabled', 'risk_percent', 'daily_target', 'daily_loss', 'daily_target_step', 'daily_target_steps', 'daily_target_breakeven')   # all a User keeps when following Admin (their own account size)
# Data a tab needs; a User without the tab cannot read it.
TAB_GETS = {
    'livetest': ('/api/live-test', '/api/live-test-trades', '/api/live-test.csv', '/api/live-test-signals.csv', '/api/signal-agent',
                 '/api/signal-calibration'),
    'quant': ('/api/quant-agent', '/api/quant-run'),
    'review': ('/api/ai-shadow',),   # AI shadow scoring shows on Trade Review
    'scout': ('/api/market-scout',),
    'home': ('/home', '/api/home'),
    'botdesk': ('/api/bot-desk',),
}
ADMIN_GETS = frozenset({'/api/settings-advice', '/api/users', '/api/users-licence'})


def is_admin(access) -> bool:
    return bool(access) and access.get('role') == 'admin'


def get_allowed(access, path) -> bool:
    if is_admin(access):
        return True
    if path in ADMIN_GETS:
        return False
    tabs = set((access or {}).get('tabs') or ())
    return all(path not in paths or tab in tabs for tab, paths in TAB_GETS.items())


def post_allowed(access, path) -> bool:
    if is_admin(access):
        return True
    a = access or {}
    return a.get('role') == 'user' and (path in USER_POSTS or (path in ('/api/live-test-control', '/api/agent-execution')
                                                               and 'livetest' in (a.get('tabs') or ())))


def agent_refusal(access, agent_id) -> str | None:
    """Why a User may not change this Live Test agent (None = allowed): Admin's licence set it live."""
    if not is_admin(access) and agent_id in ((access or {}).get('agents') or ()):
        return 'Set by Admin: this agent trades live'
    return None


def live_test_refusal(access, body) -> str | None:
    """Why this Live Test control is not a User's to send (None = allowed)."""
    if not is_admin(access) and body.get('action') not in ('start', 'pause'):
        return 'Admin only: you can start and pause single agents'
    return agent_refusal(access, body.get('agent_id'))


def follows_admin(access) -> bool:
    """A User whose licence follows Admin's settings (the default): only lots and risk sizing are theirs."""
    a = access or {}
    return a.get('role') == 'user' and (a.get('desk') or {}).get('follow_admin', True) is not False


def user_controls(current: dict, body: dict, follow: bool = False) -> dict:
    """A User's Settings save: only the keys a User may change; the rest stays as Admin set it."""
    merged = dict(current or {})
    for k in (LOT_CONTROL_KEYS if follow else USER_CONTROL_KEYS):
        if k in (body or {}):
            merged[k] = body[k]
    return merged


def user_strategy_settings(current: dict, body: dict, licensed) -> tuple[dict, dict]:
    """A User's strategy save: only Confluence per-pair score and own hours (when Confluence is licensed)
    and BBMA own hours per pair (when BBMA is licensed);
    setups, default score, skip filter and ORB rules stay as Admin set them. Returns (settings, choices)."""
    merged = json_copy(current)
    choices = {}
    conf = (body or {}).get('confluence') if isinstance(body, dict) else None
    if 'CONFLUENCE' in set(licensed or ()) and isinstance(conf, dict):
        for k in ('pair_scores', 'pair_hours'):
            if k in conf:
                merged['confluence'][k] = conf[k] or {}
                choices[k] = conf[k] or {}
    bbma = (body or {}).get('bbma') if isinstance(body, dict) else None
    if 'BBMA' in set(licensed or ()) and isinstance(bbma, dict) and 'pair_hours' in bbma:
        merged['bbma']['pair_hours'] = bbma['pair_hours'] or {}       # BBMA own hours per pair (5 Dec 2026)
        choices['bbma_pair_hours'] = bbma['pair_hours'] or {}
    return merged, choices


def user_pairs(current: dict, body: dict, licensed, configured: dict) -> tuple[dict, dict]:
    """A User's pairs on/off: their licensed strategies only; the others stay fully off.
    Returns (disabled_pairs for every strategy, the User's choices)."""
    if not isinstance(body, dict):
        raise ValueError('Expected a list for every strategy')
    licensed = set(licensed or ())
    out, choices = {}, {}
    for s in ('BBMA', 'CONFLUENCE', 'ORB'):
        mine = list((configured.get(s) or {}).get('symbols', []))
        if s in licensed and isinstance(body.get(s), list):
            out[s] = body[s]
            choices[s] = list(body[s])
        elif s in licensed:
            out[s] = list((current or {}).get(s, []))
        else:
            out[s] = mine
    return out, choices


def json_copy(value):
    import json
    return json.loads(json.dumps(value))


def public_view(access) -> dict:
    """What the page needs to know (no password data)."""
    a = access or {}
    out = dict(role=a.get('role', 'none'), name=a.get('name'), acct=a.get('acct'), expires=a.get('expires'),
               tabs=list(a.get('tabs') or []), agents=a.get('agents'), reason=a.get('reason'),
               strategies=a.get('strategies'), follow_admin=follows_admin(a))
    if is_admin(a):
        out['tabs'] = out['tabs'] + ['users']
    return out
