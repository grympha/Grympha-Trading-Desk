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
    by_pos = {}
    for d in deals:
        if int(getattr(d, 'type', -1)) not in (0, 1) or d.ticket in seen:   # buy/sell only: no deposits
            continue
        seen.add(d.ticket)
        t = (d.time_msc / 1000 if getattr(d, 'time_msc', 0) else d.time) - shift
        pl = sum(float(getattr(d, k, 0) or 0) for k in ('profit', 'commission', 'swap', 'fee'))
        closed = int(getattr(d, 'entry', 0)) in (1, 3)
        p = by_pos.setdefault(getattr(d, 'position_id', 0) or d.ticket, dict(pl=0.0, close=None, open=None))
        p['pl'] += pl
        if closed:
            p['close'] = max(p['close'] or t, t)
        elif p['open'] is None:                                  # the entry deal: what was traded, by whom
            p.update(open=t, symbol=d.symbol, side='BUY' if int(d.type) == 0 else 'SELL', lots=round(float(d.volume), 2),
                     magic=int(getattr(d, 'magic', 0) or 0), comment=str(getattr(d, 'comment', '') or '')[:40])
        for key, since in (('today', start), ('week', server_now - 7 * DAY)):
            if since <= t <= server_now + 60:
                out[key] += pl
                out['trades_' + key] += closed
    return dict(balance=round(float(a.balance), 2), equity=round(float(a.equity), 2), currency=getattr(a, 'currency', ''),
                today=round(out['today'], 2), week=round(out['week'], 2), trades_today=out['trades_today'],
                trades_week=out['trades_week'], open_positions=len(positions),
                floating=round(sum(float(p.profit) + float(getattr(p, 'swap', 0) or 0) for p in positions), 2),
                agents_on=int(agents_on), sent=int(time.time() if now is None else now),
                control=control or {},   # trading_switch.report: trading off / last Close all
                trades=_trades(by_pos, server_now), server_now=int(server_now))


def _trades(by_pos, server_now, cap=600):
    """One row per position closed in the last 7 days (entry deal known), newest first, for Admin's compare."""
    rows = [dict(symbol=p['symbol'], side=p['side'], lots=p['lots'], open=int(p['open']), close=int(p['close']),
                 pl=round(p['pl'], 2), magic=p['magic'], comment=p['comment'])
            for p in by_pos.values() if p['close'] and p['open'] is not None and p['close'] >= server_now - 7 * DAY]
    return sorted(rows, key=lambda r: -r['close'])[:cap]


def compare(mine, theirs, window=300) -> dict | None:
    """Admin's closed trades against one User's: same symbol, side and bot (magic), opened within `window` s.
    Only trades opened before the older of the two reports (less 5 min) count, so a late report is no 'missed'."""
    if not isinstance(theirs, dict) or 'trades' not in theirs or not mine or 'trades' not in mine:
        return None
    cut = min(mine.get('server_now') or 0, theirs.get('server_now') or 0) - 300
    a = [r for r in mine['trades'] if r['open'] <= cut]
    b = [r for r in theirs['trades'] if r['open'] <= cut]
    start = max(min((r['open'] for r in a), default=cut), min((r['open'] for r in b), default=cut)) - window
    a = [r for r in a if r['open'] >= start]                 # same span on both sides (7 days each, clocks apart)
    b = [r for r in b if r['open'] >= start]
    free, rows = list(b), []
    for r in sorted(a, key=lambda r: r['open']):
        hits = [x for x in free if (x['symbol'], x['side'], x['magic']) == (r['symbol'], r['side'], r['magic'])
                and abs(x['open'] - r['open']) <= window]
        if hits:
            x = min(hits, key=lambda x: abs(x['open'] - r['open']))
            free.remove(x)
            rows.append(dict(status='same', open=r['open'], mine=r, theirs=x, delay=x['open'] - r['open']))
        else:
            rows.append(dict(status='mine_only', open=r['open'], mine=r))
    rows += [dict(status='theirs_only', open=x['open'], theirs=x) for x in free]
    rows.sort(key=lambda r: -r['open'])
    ratios = sorted(x['theirs']['lots'] / x['mine']['lots'] for x in rows if x['status'] == 'same' and x['mine']['lots'])
    n = lambda k: sum(x['status'] == k for x in rows)
    return dict(same=n('same'), mine_only=n('mine_only'), theirs_only=n('theirs_only'), rows=rows[:200],
                lots_ratio=round(ratios[len(ratios) // 2], 2) if ratios else None,
                mine_pl=round(sum(x['mine']['pl'] for x in rows if 'mine' in x), 2),
                theirs_pl=round(sum(x['theirs']['pl'] for x in rows if 'theirs' in x), 2))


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


def save_own(report, root=licence.ROOT) -> None:
    """Admin PC: this account's own report (admin/own_report.json), the 'yours' side of compare()."""
    path = root / 'admin' / 'own_report.json'
    tmp = path.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(report), encoding='utf-8')
    tmp.replace(path)


def comparisons(root=licence.ROOT) -> dict:
    """Admin PC: compare() for every User report, by account (None where a report has no trade list yet)."""
    mine = licence._read_json(root / 'admin' / 'own_report.json', None)
    reports = licence._read_json(root / 'admin' / 'reports.json', {}) or {}
    return {acct: compare(mine, r) for acct, r in reports.items()}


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
