"""Bot Desk tab: one small read-only summary of what each desk bot is doing right now.

Built from the same reports the other tabs use (Live Test, Signal Agent, pair-record gate, Market Scout,
Quant Agent, Trade Review) plus the latest real orders. Read-only: it never changes settings or trades.
Each section is guarded so one broken report leaves the other bots working.
"""
from __future__ import annotations

import json
import re
import time

CACHE_SECONDS = 15              # the Live Test report takes seconds; polls inside this reuse the last build
_cache = {}
WORK_SECONDS = 30 * 60          # a bot that acted in the last 30 min counts as working
SCOUT_STALE = 2 * 3600
GRADE_FEED = 200                # newest Signal Agent grades read per build          # the hourly market report is late after this
TOP_MIN_TRADES = 5               # the board's leaders need at least this many closed Live Test trades
TV_SYMBOLS = ('XAUUSD', 'BTCUSD', 'ETHUSD', 'XAGUSD', 'EURUSD', 'GBPUSD', 'USDJPY')
TV_BARS = 60
OPEN_STATES = ('OPEN',)
RISK_SAID_NO = {'BLOCKED_NEWS': 'news pause', 'SKIPPED_CAPACITY': 'trade limit full',
                'SKIPPED_WINDOW': 'outside trading hours', 'SKIPPED_WEEKEND': 'weekend rule', 'SKIPPED_DAILY_TARGET': 'daily target reached'}


def _safe(fn, default):
    try:
        return fn()
    except Exception:
        return default


def _meta(store, key):
    with store.connect() as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    return json.loads(row[0]) if row and row[0] else {}


def _scanner(store):
    from live_test import LiveTestEngine
    import agent_execution
    agents = [a for a in LiveTestEngine(store).report().get('agents', []) if not a.get('superseded')]
    live = agent_execution.load(store)
    running = [a for a in agents if a.get('status') == 'RUNNING']
    tested = [a for a in agents if ((a.get('stats') or {}).get('valid_trades') or 0) >= TOP_MIN_TRADES]
    capped = lambda a: (a.get('stats') or {}).get('net_r_capped', (a.get('stats') or {}).get('net_r')) or 0
    top = sorted(tested, key=lambda a: -capped(a))[:5]   # +-5R cap per trade, as Live Test's Best
    return dict(running=len(running), live=sum(a.get('id') in live for a in agents),
                top=[dict(label=a.get('label') or a.get('strategy_id'), symbol=a.get('symbol'),
                          net_r=round(capped(a), 1),
                          trades=(a.get('stats') or {}).get('valid_trades') or 0,
                          win=round(100 * ((a.get('stats') or {}).get('win_rate') or 0))) for a in top],
                feed=sum(a.get('feed_status') == 'LIVE' for a in running),
                net_r=round(sum((a.get('stats') or {}).get('net_r') or 0 for a in agents), 1))


def _grader(store):
    from signal_agent import report
    r = report(store, limit=GRADE_FEED)    # the morning recap counts today's grades from these
    feed = [dict(t=f.get('entry_time'), label=f.get('label'), symbol=f.get('symbol'), side=f.get('side'),
                 grade=f.get('grade')) for f in (r.get('feed') or [])[:GRADE_FEED]]
    return dict(grades={g['grade']: g.get('signals', 0) for g in r.get('by_grade') or []}, feed=feed)


def _gate(store):
    import record_gate
    p = record_gate.panel(store)
    states = {}
    for row in p.get('rows') or []:
        states[row.get('state')] = states.get(row.get('state'), 0) + 1
    return dict(mode=str(p.get('mode') or '').lower(), allowed=states.get('ALLOWED', 0),
                proposed=states.get('PROPOSED_BLOCK', 0), blocked=states.get('BLOCKED', 0))


def _scout(store):
    from market_scout import report_view
    r = report_view(store)
    return dict(ok=r.get('status') == 'OK', at=r.get('generated_epoch'), note=r.get('news_error') or '')


def _quant(store):
    from quant_agent import report_view
    import quant_runner
    r = report_view(store)
    v = r.get('verdicts') or {}
    job = _safe(lambda: (quant_runner._load(store) or {}).get('state'), None)   # read only (status() may write)
    return dict(at=r.get('last_run_epoch'), job=job, edge=v.get('EDGE (keep testing live)', 0),
                losing=v.get('LOSING (switch off)', 0), total=sum(v.values()))


def _review(store):
    from trade_review import summary
    r = summary(store)
    return dict(status=r.get('status') or '', total=r.get('total') or 0, at=r.get('updated_epoch'))


def _charts(store):
    """Newest stored candles per TV pair (the strategies save them each cycle while MT5 is connected)."""
    best = {}
    with store.connect() as db:
        rows = db.execute(f"SELECT symbol, updated, payload FROM strategy_symbols WHERE symbol IN ({','.join('?' * len(TV_SYMBOLS))})",
                          TV_SYMBOLS).fetchall()
    for symbol, updated, payload in rows:
        charts = (_safe(lambda: json.loads(payload or '{}'), {}) or {}).get('charts') or {}
        tf = next((t for t in ('M15', 'M5', 'H1', 'H4') if charts.get(t)), None)
        if not tf:
            continue
        bars = charts[tf][-TV_BARS:]
        end = bars[-1].get('time') or updated
        if symbol not in best or end > best[symbol]['end']:
            best[symbol] = dict(symbol=symbol, tf=tf, end=end,
                                bars=[[b['open'], b['high'], b['low'], b['close']] for b in bars])
    return [best[s] for s in TV_SYMBOLS if s in best]


def _orders(store, limit=120, mt5_offset=0):
    scope = _safe(lambda: _meta(store, 'demo_scope'), None)   # current account; older accounts' rows stay out
    where, args = ('WHERE account_hash=?', (scope,)) if isinstance(scope, str) and scope else ('', ())
    with store.connect() as db:
        rows = db.execute(f'SELECT status, strategy, symbol, payload FROM demo_orders {where} ORDER BY updated DESC LIMIT ?',
                          (*args, limit)).fetchall()
        open_n = db.execute(f"SELECT COUNT(*) FROM demo_orders {where} {'AND' if where else 'WHERE'} "
                            f"status IN ({','.join('?' * len(OPEN_STATES))})", (*args, *OPEN_STATES)).fetchone()[0]
    events = []
    for status, strategy, symbol, payload in rows:
        p = _safe(lambda: json.loads(payload or '{}'), {})
        name = p.get('agent_label') or re.sub(r'\s*#\w+$', '', p.get('tag') or '') or strategy   # agent's own name; tag without its #id
        sent = p.get('submitted_epoch') or p.get('created')
        if status in RISK_SAID_NO:
            events.append(dict(t=p.get('created') or sent, who='risk', text=f'Stopped {symbol} {name}: {RISK_SAID_NO[status]}'))
        elif status == 'BLOCKED':
            events.append(dict(t=p.get('created') or sent, who='gate', text=f'Blocked {symbol} {name}'))
        elif sent and status in ('OPEN', 'CLOSED'):
            events.append(dict(t=sent, who='trader', text=f"Sent {p.get('side', '')} {symbol} {p.get('volume', '')} lot · {name}"))
            if status == 'CLOSED' and p.get('exit_epoch'):
                r = p.get('realised')
                events.append(dict(t=p['exit_epoch'] - mt5_offset * 3600, who='trader', usd=r,  # deal time is MT5 server wall time
                                   text=f"Closed {symbol} {'' if r is None else ('+' if r >= 0 else '') + format(r, '.2f') + ' USD'} · {name}"))
    return dict(open=open_n, events=events)


def _day_start(now, mt5_offset):
    """Today's 00:00 on the MT5 server clock, as MT5 wall seconds and as a real epoch."""
    wall = (now + mt5_offset * 3600) // 86400 * 86400
    return wall, wall - mt5_offset * 3600


def _today(store, now, mt5_offset=0):
    """Today's real trades (since 00:00 MT5): closed count, net USD and R, wins/losses, best and worst
    agent, and what is open now with its risk to the stop and floating profit."""
    wall0, _ = _day_start(now, mt5_offset)
    scope = _safe(lambda: _meta(store, 'demo_scope'), None)
    where, args = ('AND account_hash=?', (scope,)) if isinstance(scope, str) and scope else ('', ())
    with store.connect() as db:
        rows = db.execute(f"SELECT status, strategy, payload FROM demo_orders WHERE (status='OPEN' OR (status='CLOSED' AND updated>=?)) {where}",
                          (now - 2 * 86400, *args)).fetchall()
    out = dict(closed=0, wins=0, losses=0, net_usd=0.0, net_r=0.0, open=0, open_risk_usd=0.0, floating_usd=0.0,
               best=None, worst=None)
    by_agent = {}
    for status, strategy, payload in rows:
        p = _safe(lambda: json.loads(payload or '{}'), {})
        name = p.get('agent_label') or re.sub(r'\s*#\w+$', '', p.get('tag') or '') or strategy
        loss = float((p.get('risk') or {}).get('estimated_loss') or 0)
        if status == 'OPEN':
            out['open'] += 1
            out['open_risk_usd'] += loss
            out['floating_usd'] += float(p.get('profit') or 0)
        elif (p.get('exit_epoch') or 0) >= wall0 and p.get('realised') is not None:
            r = float(p['realised'])
            out['closed'] += 1
            out['wins' if r >= 0 else 'losses'] += 1
            out['net_usd'] += r
            out['net_r'] += r / loss if loss > 0 else 0
            by_agent[name] = by_agent.get(name, 0) + r
    for k in ('net_usd', 'net_r', 'open_risk_usd', 'floating_usd'):
        out[k] = round(out[k], 2)
    if by_agent:
        ranked = sorted(by_agent.items(), key=lambda kv: kv[1])
        out['best'] = dict(name=ranked[-1][0], usd=round(ranked[-1][1], 2))
        out['worst'] = dict(name=ranked[0][0], usd=round(ranked[0][1], 2))
    return out


def _recap(out, events, now, mt5_offset=0):
    """One line per event bot on what happened since 00:00 MT5 (the Desk Lead's morning round)."""
    _, day0 = _day_start(now, mt5_offset)
    t = out.get('today') or {}
    since = [e for e in events if (e.get('t') or 0) >= day0]
    grades, feed = {}, (out.get('grader') or {}).get('feed', [])
    capped = len(feed) >= GRADE_FEED and all((f.get('t') or 0) >= day0 for f in feed)   # more today than we read
    for f in feed:
        if (f.get('t') or 0) >= day0:
            grades[f.get('grade')] = grades.get(f.get('grade'), 0) + 1
    stops = sum(e['who'] == 'risk' for e in since)
    blocks = sum(e['who'] == 'gate' for e in since)
    sign = lambda v: f"{'+' if v >= 0 else ''}{v:.2f}"
    return dict(
        trader=(f"{t['closed']} trade{'s' if t['closed'] != 1 else ''} closed today, net {sign(t['net_usd'])} USD"
                if t.get('closed') else 'No trades closed since 00:00 MT5'),
        grader=(f"{'Latest ' + str(GRADE_FEED) if capped else 'Since 00:00'}: A {grades.get('A', 0)}, B {grades.get('B', 0)}, C/X {grades.get('C', 0) + grades.get('X', 0)}"
                if grades else 'No new setups since 00:00 MT5'),
        risk=f"Stopped {stops} entr{'ies' if stops != 1 else 'y'} today" if stops else 'No entries stopped today',
        gate=f"Blocked {blocks} today" if blocks else 'No blocks today')


def _grade_steps(feed, now):
    """Desk-log steps from the Signal Agent feed: A and B grades one by one; C and X folded into one line
    for the last hour (they are most of the feed and buried the trades)."""
    steps, low = [], [f for f in feed if f.get('t') and f.get('grade') in ('C', 'X') and now - f['t'] < 3600]
    for f in feed:
        if f.get('t') and f.get('grade') not in ('C', 'X'):
            steps.append(dict(t=f['t'], who='grader', text=f"{f['label']} on {f['symbol']} {f['side']}: grade {f['grade']}"))
    if low:
        steps.append(dict(t=max(f['t'] for f in low), who='grader',
                          text=f"{len(low)} setup{'s' if len(low) > 1 else ''} graded C or X in the last hour"))
    return steps


def _hours(sec):
    return f'{sec / 3600:.0f} h' if sec >= 3600 else f'{sec / 60:.0f} min'


def _states(out, last, now):
    """{bot: {state, why}}: working = acted in the last 30 min, idle = quiet, alert = needs you (why says what)."""
    recent = lambda who: bool(last.get(who)) and now - last[who] < WORK_SECONDS
    st = lambda state, why='': dict(state=state, why=why)
    so, sc, qu, rv, od, rk = (out.get(k) or {} for k in ('scout', 'scanner', 'quant', 'review', 'orders', 'risk'))
    s = {}
    if not so.get('at'):
        s['scout'] = st('alert', 'No market report yet')
    elif 'disconnect' in (so.get('note') or '').lower():
        s['scout'] = st('alert', 'MT5 is down, no calendar')
    elif now - so['at'] > SCOUT_STALE:
        s['scout'] = st('alert', f"Market report is {_hours(now - so['at'])} old")
    else:
        s['scout'] = st('working')
    s['scanner'] = (st('idle') if not sc.get('running') else st('working') if sc.get('feed')
                    else st('alert', 'No live price feed'))
    s['grader'] = st('working') if recent('grader') else st('idle')
    s['gate'] = st('working') if recent('gate') else st('idle')
    s['trader'] = st('working') if od.get('open') or recent('trader') else st('idle')
    cap, open_n = rk.get('max_positions'), od.get('open') or 0
    s['risk'] = (st('alert', f'Trade limit full: {open_n} of {cap} open') if cap and open_n >= cap
                 else st('working') if recent('risk') else st('idle'))
    s['reviewer'] = st('working') if rv.get('at') and now - rv['at'] < WORK_SECONDS else st('idle')
    s['quant'] = (st('working') if qu.get('job') == 'RUNNING' else st('alert', 'Last backtest failed')
                  if qu.get('job') == 'FAILED' else st('idle'))
    return s


def build(store, now=None, mt5_offset=0):
    now = now or time.time()
    hit = _cache.get(id(store))
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    tc = _safe(lambda: _meta(store, 'trade_controls'), {})
    news = _safe(lambda: _meta(store, 'news_filter'), {})
    out = dict(server_epoch=now, mt5_offset=mt5_offset,
               scanner=_safe(lambda: _scanner(store), None),
               grader=_safe(lambda: _grader(store), None),
               gate=_safe(lambda: _gate(store), None),
               scout=_safe(lambda: _scout(store), None),
               quant=_safe(lambda: _quant(store), None),
               review=_safe(lambda: _review(store), None),
               orders=_safe(lambda: _orders(store, mt5_offset=mt5_offset), None),
               charts=_safe(lambda: _charts(store), []),
               risk=dict(max_positions=tc.get('max_positions'), risk_on=bool(tc.get('risk_enabled')),
                         news_on=bool(news.get('enabled', True)),
                         news_minutes=news.get('before_minutes')))
    events = sorted((e for e in (out['orders'] or {}).get('events', []) if e.get('t')), key=lambda e: -e['t'])
    out['today'] = _safe(lambda: _today(store, now, mt5_offset), None)
    feed = (out['grader'] or {}).get('feed', [])
    history = {who: [e for e in events if e['who'] == who][:10] for who in ('trader', 'risk', 'gate')}
    history['grader'] = [dict(t=f['t'], who='grader', text=f"{f['label']} on {f['symbol']} {f['side']}: grade {f['grade']}")
                         for f in feed if f.get('t')][:10]
    out['history'] = history
    out['recap'] = _safe(lambda: _recap(out, events, now, mt5_offset), {})
    # Roster view: which hours each bot was busy today, and the day strip (wins, losses, A grades)
    _, day0 = _day_start(now, mt5_offset)
    hour = lambda t: (t - day0) / 3600
    today = [e for e in events if e['t'] >= day0] + [dict(t=f['t'], who='grader', grade=f.get('grade'))
                                                     for f in feed if (f.get('t') or 0) >= day0]
    activity = {}
    for e in today:
        h = min(23, int(hour(e['t'])))
        activity.setdefault(e['who'], [False] * 24)[h] = True
    out['activity'] = activity
    out['day'] = sorted(([dict(h=round(hour(e['t']), 4), kind='win' if e['usd'] >= 0 else 'loss', usd=e['usd']) for e in today
                          if e.get('usd') is not None] +
                         [dict(h=round(hour(e['t']), 4), kind='a') for e in today if e.get('grade') == 'A']),
                        key=lambda e: e['h'])
    log = _grade_steps(feed, now)
    log += events
    log = sorted((e for e in log if e.get('t')), key=lambda e: -e['t'])[:30]
    out['log'] = log
    last = {}
    for e in log:
        last.setdefault(e['who'], e['t'])
    for f in (out['grader'] or {}).get('feed', []):     # a C/X grade is still the Grader at work
        if f.get('t') and f['t'] > last.get('grader', 0):
            last['grader'] = f['t']
    out['last_action'] = last
    out['states'] = _safe(lambda: _states(out, last, now), {})
    out['work_seconds'] = WORK_SECONDS
    _cache[id(store)] = (now, out)
    return out
