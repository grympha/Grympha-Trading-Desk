"""Admin PC: 'Follows your settings' licences follow Admin's whole desk, kept in step automatically.

Every follow licence gets all three live strategies (Admin's pairs on/off and ORB trade setting decide
what actually trades), exactly the agents Admin has on Trade live with Admin's exit rules, and Admin's
current settings snapshot (licence_apply.snapshot). When any of it differs from the licence, the licence
is re-saved (same password, licence id and end date; licence.issue keep=True) and published, so the
User's launcher fetches it within ~2 minutes. Licences with 'Own pairs and hours' keep their own lists;
only the results-report target (admin/report.json, user_report.py) is kept in step on every licence.
"""
from __future__ import annotations

import json
import time

import licence


def desired(store, cfg) -> dict:
    """What every follow licence should carry now, read from this (Admin) desk."""
    import agent_execution, agent_management, licence_apply, trading_switch
    with store.connect() as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', (agent_execution.KEY,)).fetchone()
    agents = sorted(json.loads(row['value']) if row else {})
    rules = {a: r for a, r in agent_management.load_overrides(store).items() if a in agents}
    return dict(strategies=list(licence.LIVE_STRATEGIES), agents=agents, agent_rules=rules,
                desk=dict(licence_apply.snapshot(store, cfg), follow_admin=True),
                controls=trading_switch.users(store))   # per User: trading off / Close all (Users tab)


def _same(a, b) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def refresh(want: dict, root=licence.ROOT, publish=None, now=None, only=None) -> list:
    """Re-save and publish every live follow licence that differs from `want` (`only`: just that account),
    and any licence whose trading switch / Close all (want['controls']) changed. Returns the accounts done."""
    import trading_switch
    if publish is None:
        import licence_sync
        publish = licence_sync.publish
    now = time.time() if now is None else now
    want = json.loads(json.dumps(want, default=str))                  # same JSON form the licence stores
    target = licence.report_target(root)
    done = []
    controls = want.pop('controls', None) or {}
    for acct, x in licence.issued(root).items():
        if only is not None and str(acct) != str(only):
            continue
        if x.get('expires', 0) <= now:
            continue
        cur = licence.current(acct, root)
        if cur is None or cur['expires'] <= now:
            continue
        follow = x.get('follow_admin') is not False
        if follow:
            src = want
        else:                       # own pairs and hours: only the report target is kept in step
            src = dict(strategies=cur.get('strategies') or [], agents=cur.get('agents') or [],
                       agent_rules=cur.get('agent_rules') or {}, desk=dict(cur.get('desk') or {}, follow_admin=False))
        desk = {k: v for k, v in src['desk'].items() if k not in ('trading_off', 'close_all')}
        src = dict(src, desk=dict(desk, **trading_switch.desk_fields(controls.get(str(acct)))))
        if _same(cur.get('report'), target) and all(
                _same(cur.get(k) or ({} if k in ('desk', 'agent_rules') else []), src[k])
                for k in ('strategies', 'agents', 'agent_rules', 'desk')):
            continue
        lic = licence.issue(acct, cur['name'], None, tabs=cur['tabs'], agents=src['agents'],
                            agent_rules=src['agent_rules'], strategies=src['strategies'], desk=src['desk'],
                            keep=True, expires=cur['expires'], now=now, root=root)
        licence.mark_published(acct, publish(root, lic), root=root, now=now)
        done.append(str(acct))
    return done
