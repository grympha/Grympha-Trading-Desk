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
WORK_SECONDS = 2 * 3600
TOP_MIN_TRADES = 5               # the board's leaders need at least this many closed Live Test trades
TV_SYMBOLS = ('XAUUSD', 'BTCUSD', 'ETHUSD', 'XAGUSD', 'EURUSD', 'GBPUSD', 'USDJPY')
TV_BARS = 60          # a bot that acted in the last 2 h counts as working
OPEN_STATES = ('OPEN',)
RISK_SAID_NO = {'BLOCKED_NEWS': 'news pause', 'SKIPPED_CAPACITY': 'trade limit full',
                'SKIPPED_WINDOW': 'outside trading hours', 'SKIPPED_WEEKEND': 'weekend rule'}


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
    r = report(store, limit=12)
    feed = [dict(t=f.get('entry_time'), label=f.get('label'), symbol=f.get('symbol'), side=f.get('side'),
                 grade=f.get('grade')) for f in (r.get('feed') or [])[:12]]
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
    r = report_view(store)
    v = r.get('verdicts') or {}
    return dict(at=r.get('last_run_epoch'), edge=v.get('EDGE (keep testing live)', 0),
                losing=v.get('LOSING (switch off)', 0), total=sum(v.values()))


def _review(store):
    from trade_review import summary
    r = summary(store)
    return dict(status=r.get('status') or '', total=r.get('total') or 0)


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


def _orders(store, limit=40, mt5_offset=0):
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
                events.append(dict(t=p['exit_epoch'] - mt5_offset * 3600, who='trader',  # deal time is MT5 server wall time
                                   text=f"Closed {symbol} {'' if r is None else ('+' if r >= 0 else '') + format(r, '.2f') + ' USD'} · {name}"))
    return dict(open=open_n, events=events)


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
    log = []
    for f in (out['grader'] or {}).get('feed', []):
        log.append(dict(t=f['t'], who='grader', text=f"{f['label']} on {f['symbol']} {f['side']}: grade {f['grade']}"))
    log += (out['orders'] or {}).get('events', [])
    log = sorted((e for e in log if e.get('t')), key=lambda e: -e['t'])[:30]
    out['log'] = log
    last = {}
    for e in log:
        last.setdefault(e['who'], e['t'])
    out['last_action'] = last
    out['work_seconds'] = WORK_SECONDS
    _cache[id(store)] = (now, out)
    return out
