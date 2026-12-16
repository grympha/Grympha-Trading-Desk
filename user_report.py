"""User results report: each User bot tells Admin how its account is doing; Admin's Users tab shows it.

Admin sets the target once in admin/report.json {"repo": "owner/name", "token": "..."}: a PRIVATE GitHub
repo and a fine-grained token that can only read/write that repo's contents. Every licence carries it
(licence.issue; licence_follow keeps it in step), so each User bot uploads `build()` every 5 minutes, encrypted
with its licence's sync key (licence_sync.seal) and named by a hash of it. Admin's bot reads them all back
every 2 minutes into admin/reports.json. MT5 is only read (account info, deals, positions).
"""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

import licence
import licence_sync

API = 'https://api.github.com'
SEND_EVERY = 300                                         # every 5 minutes
READ_EVERY = 120                                         # every 2 minutes
DAY = 86400


def build(mt5, server_now, cfg=None, agents_on=0, now=None, control=None) -> dict:
    """Balance, equity, today's and the last 7 days' closed P/L and trade counts, open positions."""
    a, positions = mt5.account_info(), mt5.positions_get()
    start = int(server_now) // DAY * DAY                      # today on the MT5 server clock
    deals = mt5.history_deals_get(datetime.fromtimestamp(server_now - 8 * DAY, timezone.utc),
                                  datetime.fromtimestamp(server_now + 2 * DAY, timezone.utc))
    if a is None or deals is None or positions is None:
        raise RuntimeError('MT5 account data unavailable')
    shift = float((cfg or {}).get('history_timestamp_offset_hours', 0) or 0) * 3600
    out = dict(today=0.0, week=0.0, trades_today=0, trades_week=0)
    seen = set()
    for d in deals:
        if int(getattr(d, 'type', -1)) not in (0, 1) or d.ticket in seen:   # buy/sell only: no deposits
            continue
        seen.add(d.ticket)
        t = (d.time_msc / 1000 if getattr(d, 'time_msc', 0) else d.time) - shift
        pl = sum(float(getattr(d, k, 0) or 0) for k in ('profit', 'commission', 'swap', 'fee'))
        closed = int(getattr(d, 'entry', 0)) in (1, 3)
        for key, since in (('today', start), ('week', server_now - 7 * DAY)):
            if since <= t <= server_now + 60:
                out[key] += pl
                out['trades_' + key] += closed
    return dict(balance=round(float(a.balance), 2), equity=round(float(a.equity), 2), currency=getattr(a, 'currency', ''),
                today=round(out['today'], 2), week=round(out['week'], 2), trades_today=out['trades_today'],
                trades_week=out['trades_week'], open_positions=len(positions),
                floating=round(sum(float(p.profit) + float(getattr(p, 'swap', 0) or 0) for p in positions), 2),
                agents_on=int(agents_on), sent=int(time.time() if now is None else now),
                control=control or {})   # trading_switch.report: trading off / last Close all


def _http(method, url, token, body=None):
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                                          'User-Agent': 'grympha-report'})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as exc:
        return exc.code, {}
    except (OSError, ValueError):                            # offline or a bad reply: try again next time
        return 0, {}


def _url(target, name):
    return f"{API}/repos/{target['repo']}/contents/{name}"


def upload(target, sync, report, http=_http) -> dict:
    """User PC: put this report (sealed with the licence sync key) in Admin's private repo."""
    if not target or not sync:
        return dict(ok=False, message='No report target in this licence')
    url = _url(target, licence_sync.file_name(sync))
    code, cur = http('GET', url, target['token'])
    body = dict(message='Report', content=base64.b64encode(licence_sync.seal(report, sync).encode()).decode())
    if code == 200 and cur.get('sha'):
        body['sha'] = cur['sha']
    code, _ = http('PUT', url, target['token'], body)
    return dict(ok=code in (200, 201), message=f'GitHub {code}')


def fetch_all(target, root=licence.ROOT, http=_http) -> dict:
    """Admin PC: every User's latest report, by account. Missing or unreadable ones are left out."""
    out = {}
    if not target:
        return out
    for acct in licence.issued(root):
        cur = licence.current(acct, root)
        if not cur or not cur.get('sync'):
            continue
        code, f = http('GET', _url(target, licence_sync.file_name(cur['sync'])), target['token'])
        if code != 200:
            continue
        try:
            out[str(acct)] = licence_sync.unseal(base64.b64decode(f['content']).decode(), cur['sync'])
        except (licence.LicenceError, KeyError, ValueError):
            continue
    return out


def collect(root=licence.ROOT) -> int:
    """Admin PC: refresh admin/reports.json from the repo. Returns how many reports were read."""
    got = fetch_all(licence.report_target(root), root=root)
    path = root / 'admin' / 'reports.json'
    old = licence._read_json(path, {}) or {}
    old.update(got)                                          # keep the last known report when a read fails
    tmp = path.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(old, indent=1), encoding='utf-8')
    tmp.replace(path)
    return len(got)
