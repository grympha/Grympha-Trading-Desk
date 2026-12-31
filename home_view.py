"""Home page (command center) data: one read-only roll-up of what the desk already stores.

Reads dashboard.sqlite3 only (bot snapshot, Live Test, Signal Agent feed, Market Scout). Nothing here
can place, change or close an order.
"""
from __future__ import annotations

import json
import time
from collections import defaultdict

# Short display names for the holographic strategy cards; unknown strategies fall back to their id.
SHORT = {
    'LIVE_BBMA': 'BBMA LIVE', 'LIVE_CONFLUENCE': 'CONFLUENCE 4/5+', 'LIVE_ORB': 'LIVE ORB',
    'H4_LIQ_SWEEP_FVG': 'H4 SWEEP + FVG', 'H4_SWING_SWEEP_FVG_ENGULF': 'H4 SWING ENGULF',
    'CMS_SSR': 'CMS SSR', 'CMS_SR_FLIP': 'CMS S/R FLIP', 'CMS_FAKEOUT_V1': 'CMS FAKEOUT',
    'CMS_SUPPLY_DEMAND': 'CMS SUPPLY/DEMAND', 'CRT_H1_M5': 'CRT H1 · M5', 'NY_SWEEP_LONDON': 'NY SWEEP LONDON',
    'INVERSE_FVG_RETEST': 'INVERSE FVG', 'SNR_ZONES': 'S&R ZONES', 'EW_IMPULSE': 'ELLIOTT WAVE', 'CONFLUENCE_SCORE': 'CONFLUENCE TEST', 'CONFLUENCE_SKIP': 'CONFLUENCE SKIP TEST', 'CONFLUENCE_WIDE': 'CONFLUENCE WIDE', 'D1_BREAKOUT': 'DAILY BREAKOUT', 'XAU_H1_DONCHIAN': 'H1 DONCHIAN', 'XAU_H4_WEEKLY_BRK': 'H4 WEEKLY BRK', 'XAU_H1_SESSION_MOM': 'H1 SESSION MOM', 'XAU_D1_NR7': 'D1 NR7', 'XAU_D1_DONCHIAN_W1': 'D1 DONCHIAN', 'XAU_TSMOM40_PB': 'MOMENTUM 40D', 'BTC_OB_BREAKOUT': 'BTC OB BREAKOUT', 'CONFLUENCE_SESSION': 'CONFLUENCE SESSION TEST', 'LONDON_ORB': 'LONDON ORB', 'CONFLUENCE_RSI': 'CONFLUENCE RSI TEST', 'BBMA_H4': 'BBMA H4 TEST', 'PREV_CANDLE_BREAKOUT_H1': 'PREV CANDLE BRK',
    'COUNTER_TREND_SCALP': 'COUNTER SCALP', 'AMD_PO3': 'AMD · PO3', 'ORB_BREAKOUT_RETEST': 'GOLD ORB RETEST',
    'MOMENTUM_M5_M1': 'MOMENTUM M5/M1', 'ADVOCATE_EMA_PULLBACK': 'ADVOCATE EMA', 'TREND_PULLBACK_M5': 'TREND PULLBACK M5', 'OB_BREAKOUT_M30': 'OB BREAKOUT M30',
}
BINS = [('-1R', -9e9, -.75), ('-.5', -.75, -.25), ('0', -.25, .25), ('+.5', .25, .75), ('+1', .75, 1.25),
        ('+1.5', 1.25, 1.75), ('+2', 1.75, 2.5), ('+3', 2.5, 3.5), ('+4+', 3.5, 9e9)]
DAY = 86400
WINDOW_DAYS = 30
HEAT_DAYS = 14
from live_test import VALID  # noqa: E402  (trade data-quality flag for a clean, countable trade)


def short_name(strategy_id):
    return SHORT.get(strategy_id, strategy_id.replace('_', ' '))


def _r(x, n=2):
    return None if x is None else round(x, n)


def _today_closed(db, tables):
    """Today's closed P/L on the connected MT5 account: net of every BUY/SELL deal booked today
    (profit + commission + swap + fee), as the bot's daily history reads it from MT5 every 30 s.
    None when the bot has not loaded today yet (shown as a dash, never as 0). The account scope
    is read here and never returned (the snapshot hides it too)."""
    if 'daily_history' not in tables:
        return None
    meta = {r[0]: json.loads(r[1]) for r in db.execute(
        "SELECT key, value FROM meta WHERE key IN ('daily_scope', 'daily_today')")}
    scope, day = meta.get('daily_scope'), meta.get('daily_today')
    if not scope or not day:
        return None
    row = db.execute('SELECT payload FROM daily_history WHERE account_scope=? AND day=?', (scope, day)).fetchone()
    data = json.loads(row['payload']) if row and row['payload'] else None
    if not data or data.get('status') != 'READY' or data.get('date') != day:
        return None
    return round(sum(float(d.get('net') or 0) for d in data.get('deals') or []), 2)


CHART_STRATEGIES = ('BBMA', 'CONFLUENCE', 'ORB')


def pair_activity(row):
    """Average range of the last 2 closed H1 candles / the pair's own average H1 range (80 h); None if unknown.
    Closed candles only, so the value (and the Auto pick) changes once an hour, when a new H1 candle closes."""
    bars = [c for c in ((row.get('charts') or {}).get('H1') or [])
            if c.get('high') is not None and c.get('low') is not None]
    if len(bars) < 20:
        return None
    rng = [c['high'] - c['low'] for c in bars]
    base = sum(rng[:-2]) / (len(rng) - 2)
    return (rng[-1] + rng[-2]) / 2 / base if base > 0 else None


def chart_view(snap, strategy='BBMA', pair='AUTO'):
    """The Home chart: one strategy's pair (or a promoted agent's pair) as M15 candles. pair 'AUTO' = the most
    active OPEN market (fresh data, market not closed), the same rule as the Overview chart, so at the weekend
    only the crypto pairs compete. Read-only."""
    meta = snap.get('meta') or {}
    agents = meta.get('agent_execution') or {}
    rows = [x for x in snap.get('symbols') or [] if x.get('symbol')]
    agent = None
    if isinstance(strategy, str) and strategy.startswith('agent:') and strategy[6:] in agents:
        agent = agents[strategy[6:]]
    elif strategy not in CHART_STRATEGIES:
        strategy = 'BBMA'
    if agent:
        mine = [x for x in rows if x['symbol'] == agent.get('symbol')]
        mine.sort(key=lambda x: not ((x.get('charts') or {}).get('M15') or x.get('chart')))
        mine = mine[:1]
    else:
        mine = [x for x in rows if (x.get('strategy') or 'BBMA') == strategy]
    pairs = sorted({x['symbol'] for x in mine})
    auto = None
    if not agent:
        scored = [(pair_activity(x), x['symbol']) for x in mine if x.get('health') == 'OK' and x.get('fresh')]
        scored = sorted(((r, s) for r, s in scored if r is not None), reverse=True)
        if scored:
            auto = dict(symbol=scored[0][1], ratio=round(scored[0][0], 2))
    if agent:
        symbol = agent.get('symbol')
    elif pair == 'AUTO' or pair not in pairs:
        symbol = auto['symbol'] if auto else ('XAUUSD' if 'XAUUSD' in pairs else (pairs[0] if pairs else None))
    else:
        symbol = pair
    row = next((x for x in mine if x['symbol'] == symbol), None) or {}
    charts = row.get('charts') or {}
    tf = 'M15' if charts.get('M15') else (row.get('chart_timeframe') or 'M5')
    src = charts.get(tf) or row.get('chart') or []
    candles = [dict(t=c['time'], o=c['open'], h=c['high'], l=c['low'], c=c['close']) for c in src[-64:]
               if None not in (c.get('open'), c.get('high'), c.get('low'), c.get('close'))]
    options = [dict(value=s, label=dict(BBMA='BBMA', CONFLUENCE='Confluence', ORB='ORB')[s]) for s in CHART_STRATEGIES] + \
        [dict(value='agent:' + aid, label=f"{a.get('label') or a.get('strategy_id')} · {a.get('symbol')}", agent=True)
         for aid, a in sorted(agents.items(), key=lambda kv: (kv[1].get('symbol') or '', kv[1].get('label') or ''))]
    return dict(strategy=('agent:' + strategy[6:]) if agent else strategy, pair='AGENT' if agent else pair,
                symbol=symbol, timeframe=tf, candles=candles, pairs=pairs, auto=auto, options=options,
                market=row.get('health'), bid=(row.get('quote') or {}).get('bid'))


def build(store, now=None, chart=None):
    now = time.time() if now is None else now
    since = now - WINDOW_DAYS * DAY
    snap = store.snapshot()
    meta = snap.get('meta') or {}
    acct = meta.get('mt5_account') or {}
    positions = (meta.get('mt5_positions') or {}).get('positions') or []
    floating = sum(float(p.get('profit') or 0) for p in positions)

    with store.connect() as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        agents = [dict(r) for r in db.execute('SELECT id, strategy_id, symbol, status FROM live_test_agents')] \
            if 'live_test_agents' in tables else []
        trades = [json.loads(r['payload']) for r in db.execute(
            'SELECT payload FROM live_test_trades WHERE closed_epoch >= ?', (since,))] \
            if 'live_test_trades' in tables else []
        feed = [json.loads(r['payload']) for r in db.execute(
            'SELECT payload FROM signal_feed ORDER BY epoch DESC LIMIT 400')] if 'signal_feed' in tables else []
        today = _today_closed(db, tables)
    try:
        from market_scout import report_view
        scout_rows = report_view(store).get('rows') or []
    except Exception:
        scout_rows = []

    # ---- strategies (one holographic card each) and pairs ----
    live = [a for a in agents if a['status'] != 'REMOVED']
    by_strat = defaultdict(lambda: dict(agents=0, running=0, pairs=set(), trades=0, wins=0, net_r=0.0))
    for a in live:
        s = by_strat[a['strategy_id']]
        s['agents'] += 1
        s['running'] += a['status'] == 'RUNNING'
        s['pairs'].add(a['symbol'])
    valid = [t for t in trades if t.get('data_quality_status') == VALID and t.get('pnl_r') is not None]
    by_agent = defaultdict(lambda: dict(trades=0, net_r=0.0))
    for t in valid:
        r = float(t['pnl_r'])
        s = by_strat[t.get('strategy_id') or t.get('agent_id', '').split('|')[0]]
        s['trades'] += 1; s['wins'] += r > 0; s['net_r'] += r
        a = by_agent[(t.get('strategy_id'), t.get('symbol'))]
        a['trades'] += 1; a['net_r'] += r
    strategies = []
    for sid, s in by_strat.items():
        if not s['agents']:
            continue
        strategies.append(dict(id=sid, name=short_name(sid), agents=s['agents'], running=s['running'],
                               pairs=sorted(s['pairs']), trades=s['trades'],
                               win_rate=_r(s['wins'] / s['trades'], 3) if s['trades'] else None,
                               net_r=_r(s['net_r']), live=sid.startswith('LIVE_')))
    strategies.sort(key=lambda s: (not s['live'], -s['agents'], s['id']))
    pairs = sorted({a['symbol'] for a in live})
    pair_acc = {p: dict(symbol=p, agents=0, trades=0, net_r=0.0) for p in pairs}
    for a in live:
        pair_acc[a['symbol']]['agents'] += 1
    for t in valid:
        p = pair_acc.get(t.get('symbol'))
        if p:
            p['trades'] += 1; p['net_r'] += float(t['pnl_r'])
    pair_stats = [dict(p, net_r=_r(p['net_r'])) for p in pair_acc.values()]

    # ---- prices: bot quotes (with H1 history) first, Market Scout price for the rest ----
    quotes = {}
    for x in snap.get('symbols') or []:
        q, sym = x.get('quote') or {}, x.get('symbol')
        if not sym or q.get('bid') is None or sym in quotes:
            continue
        h1 = ((x.get('charts') or {}).get('H1') or [])[-30:]
        spark = [c['close'] for c in h1 if c.get('close') is not None]
        ref = h1[-24]['open'] if len(h1) >= 24 else (h1[0]['open'] if h1 else None)
        quotes[sym] = dict(symbol=sym, bid=q['bid'], digits=q.get('digits'), spark=spark,
                           change_pct=_r((q['bid'] - ref) / ref * 100, 3) if ref else None)
    for x in scout_rows:
        sym = x.get('symbol')
        if sym in pairs and sym not in quotes and x.get('price') is not None:
            quotes[sym] = dict(symbol=sym, bid=x['price'], digits=None, spark=[], change_pct=None)
    pick = chart_view(snap, **(chart or {}))
    candles = pick['candles']

    # ---- Live Test roll-ups ----
    dist = [dict(label=b[0], n=sum(1 for t in valid if b[1] <= float(t['pnl_r']) < b[2])) for b in BINS]
    day0 = int(now // DAY) - (HEAT_DAYS - 1)
    heat_acc = defaultdict(lambda: [0.0] * HEAT_DAYS)
    for t in valid:
        d = int((t.get('exit_time') or t.get('entry_time') or 0) // DAY) - day0
        if 0 <= d < HEAT_DAYS:
            heat_acc[t.get('strategy_id')][d] += float(t['pnl_r'])
    busiest = sorted(heat_acc, key=lambda k: -by_strat[k]['trades'])[:9]
    heat = [dict(name=short_name(k), cells=[round(v, 2) for v in heat_acc[k]]) for k in busiest]
    leaders = sorted(({'strategy_id': k[0], 'symbol': k[1], 'net_r': _r(v['net_r']), 'trades': v['trades']}
                      for k, v in by_agent.items()), key=lambda x: -x['net_r'])
    leaders = leaders[:6] + [x for x in leaders[-2:] if x['net_r'] < 0 and x not in leaders[:6]]

    sig = [dict(epoch=f.get('entry_time'), grade=f.get('grade'), strategy_id=f.get('strategy_id'), label=f.get('label'),
                symbol=f.get('symbol'), side=f.get('side')) for f in feed[:14]]
    try:
        from desk_identity import desk_name
        desk = desk_name(meta)
    except Exception:
        desk = ''
    return dict(
        status='OK', server_epoch=now, bot_online=bool(snap.get('bot_online')), desk=desk,
        account=dict(mode=(acct.get('account_type') or 'ANALYSIS').upper() if acct.get('status') else 'ANALYSIS',
                     equity=acct.get('equity'), balance=acct.get('balance'), currency=acct.get('currency'),
                     floating=round(floating, 2), open_positions=len(positions), today_closed=today),
        execution=(meta.get('demo_execution') or {}).get('status'),
        totals=dict(agents=len(live), running=sum(a['status'] == 'RUNNING' for a in live), pairs=len(pairs),
                    strategies=len(strategies), trades_30d=len(valid), net_r_30d=_r(sum(float(t['pnl_r']) for t in valid)),
                    signals_24h=sum(1 for f in feed if (f.get('entry_time') or 0) >= now - DAY)),
        strategies=strategies, pairs=pairs, pair_stats=pair_stats, quotes=[quotes[s] for s in sorted(quotes)], candles=candles, chart=dict(pick, candles=None),
        dist=dist, heat=heat, heat_days=HEAT_DAYS, leaders=leaders, feed=sig, mt5_offset=meta.get('tick_offset', 2),
        note='Read-only summary; nothing on this page can trade. Live Test figures are paper trades; agents with Trade live on also place real orders.')
