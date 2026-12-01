"""Daily data pack for outside AI agents (the user's Grok Researcher / Analyst / Strategist /
Reviewer & Risk / Journal Keeper). READ-ONLY: it reads the dashboard database and two files and
writes a JSON + Markdown summary; it never calls MT5, never sends or changes an order and never
changes a setting.

Written once a day after `hour_myt` (default 06:00 Malaysia time, after the New York close) by the
bot loop, or on demand: `python daily_pack.py`. Files: reports/daily_pack/<YYYY-MM-DD>.json/.md and
latest.json / latest.md (the date is the Malaysia date the pack was made).

What is in it (every R figure says how many trades it rests on):
  account (equity/balance unless hidden), trades closed in the last 24 h (USD, R, loss label),
  performance per strategy / promoted agent (24 h, 7 d, since start), open positions, risk per trade
  by strategy x pair (median % of equity, last 14 days) with flags, related open positions in the same
  direction, loss labels (24 h + 7 d), current settings, Live Test agents with >= 30 trades and the
  promoted agents' records, latest Quant results, the experiment list (experiments.json) and health.
Never in it: config.json, .env, account number, server, terminal path, Telegram details.
config.json "daily_pack": {"hide_money": true} replaces USD amounts with R and % only.
"""
from __future__ import annotations

import json
import math
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FOLDER = ROOT / 'reports' / 'daily_pack'
EXPERIMENTS = ROOT / 'experiments.json'
MYT = timezone(timedelta(hours=8))
DAY = 86400
MIN_TRADES = 30
RISK_FLAG_PCT = 1.0
STRATEGIES = ('BBMA', 'CONFLUENCE', 'ORB')
DEAL_REASONS = {0: 'manual', 1: 'manual (mobile)', 2: 'manual (web)', 3: 'bot close', 4: 'stop loss',
                5: 'take profit', 6: 'stop out', 7: 'rollover'}
# Related symbols: open positions in the same direction inside one group are one bigger bet.
GROUPS = {'metals': ('XAUUSD', 'XAGUSD', 'XAUEUR'), 'crypto': ('BTCUSD', 'ETHUSD')}


def _meta(db, key, default=None):
    r = db.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    try:
        return json.loads(r['value']) if r else default
    except (TypeError, ValueError):
        return default


def _table(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone())


def _r(v, d=2):
    return None if v is None or (isinstance(v, float) and not math.isfinite(v)) else round(v, d)


def _block(rows, money=True):
    """n / win rate / R (when known) / USD for a list of closed trades."""
    rs = [t['r'] for t in rows if t.get('r') is not None]
    out = dict(trades=len(rows), win_rate=_r(sum(t['usd'] > 0 for t in rows) / len(rows)) if rows else None,
               r_trades=len(rs), net_r=_r(sum(rs)), avg_r=_r(sum(rs) / len(rs), 3) if rs else None)
    if money:
        out['usd'] = _r(sum(t['usd'] for t in rows))
    return out


def _strategy_name(row_strategy, payload, ledgers):
    if row_strategy.startswith('AGENT'):
        return 'Agent · ' + str(payload.get('agent_label') or ledgers.get(row_strategy) or row_strategy)
    return row_strategy


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime('%Y-%m-%d %H:%M UTC') if epoch else None


def build(store, cfg, now=None) -> dict:
    now = time.time() if now is None else now
    cfg = cfg or {}
    money = not (cfg.get('daily_pack') or {}).get('hide_money', False)
    offset = float(cfg.get('tick_timestamp_offset_hours') or 0) * 3600     # ledger epochs are server time
    with store.connect() as db:
        scope = _meta(db, 'demo_scope')
        account = _meta(db, 'mt5_account', {}) or {}
        promoted = _meta(db, 'agent_execution', {}) or {}
        ledgers = {v.get('ledger'): v.get('label') for v in promoted.values()}
        orders = [dict(key=r['key'], strategy=r['strategy'], symbol=r['symbol'], status=r['status'],
                       created=r['created'], updated=r['updated'], p=json.loads(r['payload']))
                  for r in db.execute('SELECT key, strategy, symbol, status, created, updated, payload FROM demo_orders '
                                      'WHERE account_hash=?', (scope,))] if scope and _table(db, 'demo_orders') else []
        from loss_reason import load as load_reasons, weekly
        reasons = load_reasons(db, scope) if scope else {}
        settings = dict(trade_controls=_meta(db, 'trade_controls', {}), strategy_settings=_meta(db, 'strategy_settings', {}),
                        disabled_pairs=_meta(db, 'disabled_pairs', {}), strategy_lots=_meta(db, 'strategy_lots', {}),
                        agent_management=_meta(db, 'agent_management', {}), bbma_tp_mode=_meta(db, 'bbma_tp_mode'),
                        auto_early_exit=_meta(db, 'auto_early_exit'), news_filter_on=(_meta(db, 'news_filter', {}) or {}).get('enabled'))
        health = _meta(db, 'system_health', {}) or {}
        heartbeat = _meta(db, 'heartbeat')
        lt_agents = [dict(r) for r in db.execute('SELECT id, strategy_id, symbol, config, status FROM live_test_agents')] \
            if _table(db, 'live_test_agents') else []
        lt_trades = defaultdict(list)
        if _table(db, 'live_test_trades'):
            for r in db.execute('SELECT agent_id, payload FROM live_test_trades'):
                lt_trades[r['agent_id']].append(json.loads(r['payload']))

    # ---------------- closed trades on this account ----------------
    closed = []
    for o in orders:
        if o['status'] != 'CLOSED':
            continue
        p = o['p']
        usd = p.get('realised') if p.get('realised') is not None else p.get('profit')
        if usd is None:
            continue
        risk = (p.get('risk') or {})
        loss = risk.get('estimated_loss')
        exit_utc = (p['exit_epoch'] - offset) if p.get('exit_epoch') else o['updated']
        lab = reasons.get(o['key']) or {}
        closed.append(dict(time=exit_utc, closed=_iso(exit_utc), strategy=_strategy_name(o['strategy'], p, ledgers), symbol=o['symbol'],
                           side=p.get('side'), usd=float(usd), r=_r(float(usd) / loss, 2) if loss else None,
                           risk_usd=_r(loss), risk_pct=_r(risk.get('risk_percent')),
                           exit=DEAL_REASONS.get(p.get('close_reason'), p.get('close_reason')),
                           loss_label=lab.get('label'), loss_detail=lab.get('detail')))
    closed.sort(key=lambda t: t['time'])
    day = [t for t in closed if t['time'] >= now - DAY]
    week = [t for t in closed if t['time'] >= now - 7 * DAY]

    perf = []
    for name in sorted({t['strategy'] for t in closed}):
        rows = [t for t in closed if t['strategy'] == name]
        perf.append(dict(strategy=name, last_24h=_block([t for t in rows if t in day], money),
                         last_7d=_block([t for t in rows if t in week], money), since_start=_block(rows, money)))
    total = dict(last_24h=_block(day, money), last_7d=_block(week, money), since_start=_block(closed, money),
                 first_trade=_iso(closed[0]['time']) if closed else None)

    # ---------------- open positions + risk ----------------
    open_pos = [dict(strategy=_strategy_name(o['strategy'], o['p'], ledgers), symbol=o['symbol'], side=o['p'].get('side'),
                     opened=_iso(o['created']), risk_usd=_r((o['p'].get('risk') or {}).get('estimated_loss')) if money else None,
                     risk_pct=_r((o['p'].get('risk') or {}).get('risk_percent')))
                for o in orders if o['status'] in ('OPEN', 'OPEN_PARTIAL')]
    sizing = defaultdict(list)
    for o in orders:
        rp = (o['p'].get('risk') or {}).get('risk_percent')
        if rp is not None and o['created'] >= now - 14 * DAY:
            sizing[(_strategy_name(o['strategy'], o['p'], ledgers), o['symbol'])].append(rp)
    risk_rows = sorted((dict(strategy=s, symbol=sym, orders=len(v), median_risk_pct=_r(statistics.median(v)),
                             max_risk_pct=_r(max(v)), flag=statistics.median(v) > RISK_FLAG_PCT)
                        for (s, sym), v in sizing.items()), key=lambda x: -(x['median_risk_pct'] or 0))
    clusters = []
    for group, syms in GROUPS.items():
        for side in ('BUY', 'SELL'):
            hit = [p for p in open_pos if p['symbol'] in syms and p['side'] == side]
            if len(hit) >= 2:
                clusters.append(dict(group=group, side=side, positions=len(hit), symbols=sorted({p['symbol'] for p in hit})))
    tc = settings['trade_controls'] or {}
    risk = dict(risk_sizing_on=tc.get('risk_enabled'), risk_percent=tc.get('risk_percent'),
                max_positions=tc.get('max_positions'), open_positions=len(open_pos),
                per_strategy_pair=risk_rows, flagged=[r for r in risk_rows if r['flag']], same_direction_clusters=clusters)

    # ---------------- losses ----------------
    exit_server = now + offset
    losses = dict(last_24h=[dict(strategy=t['strategy'], symbol=t['symbol'], side=t['side'], r=t['r'],
                                 **({'usd': _r(t['usd'])} if money else {}), label=t['loss_label'] or 'pending (labelled ~4 h after close)',
                                 detail=t['loss_detail']) for t in day if t['usd'] < 0],
                  last_7d_by_strategy=weekly(reasons, exit_server),
                  last_7d_by_label=dict(Counter(r['label'] for r in reasons.values()
                                                if r.get('exit_epoch') and exit_server - r['exit_epoch'] <= 7 * DAY + 14 * 3600)))

    # ---------------- Live Test ----------------
    from live_test import build_agent, current_live_versions, is_superseded, VALID
    current = current_live_versions(store)
    lt_rows, promoted_rows = [], []
    for a in lt_agents:
        if a['status'] == 'REMOVED' or is_superseded(a['strategy_id'], a['id'], current):
            continue
        trades = [t for t in lt_trades.get(a['id'], []) if t.get('pnl_r') is not None and t.get('data_quality_status') == VALID]
        if len(trades) < MIN_TRADES and a['id'] not in promoted:
            continue
        try:
            label = build_agent(a['strategy_id'], json.loads(a['config'] or '{}')).label()
        except Exception:
            label = a['strategy_id']
        rs = [t['pnl_r'] for t in trades]
        n = len(rs)
        sd = statistics.pstdev(rs) if n > 1 else 0.0
        before = sum(1 for t in trades if t.get('exit_time', 0) < now - DAY)
        row = dict(agent=label, symbol=a['symbol'], status=a['status'], trades_live=a['id'] in promoted, trades=n,
                   win_rate=_r(sum(r > 0 for r in rs) / n) if n else None, net_r=_r(sum(rs)), avg_r=_r(sum(rs) / n, 3) if n else None,
                   t_score=_r((sum(rs) / n) / (sd / math.sqrt(n)) if n and sd > 0 else 0.0),
                   last_7d_r=_r(sum(t['pnl_r'] for t in trades if t.get('exit_time', 0) >= now - 7 * DAY)),
                   crossed=next((m for m in (50, MIN_TRADES) if before < m <= n), None),
                   enough_data=n >= MIN_TRADES, agent_id=a['id'])
        (promoted_rows if a['id'] in promoted else lt_rows).append(row)
    lt_rows.sort(key=lambda r: -(r['net_r'] or 0))
    live_test = dict(note=f'Agents with >= {MIN_TRADES} valid simulated trades; t_score near +-2 or beyond = unlikely to be luck.',
                     promoted_agents=promoted_rows, agents_with_enough_data=lt_rows,
                     milestones=[dict(agent=r['agent'], symbol=r['symbol'], reached=r['crossed']) for r in lt_rows + promoted_rows if r['crossed']])

    # ---------------- Quant (latest backtest per promoted / live agent) ----------------
    try:
        from quant_agent import load_results
        q = load_results(store)
    except Exception:
        q = {}
    # current versions only: promoted agents, agents with enough Live Test data, and the live strategies'
    # running versions on pairs that are switched on; results with no trades are left out
    off = settings['disabled_pairs'] or {}
    live_now = {a['id'] for a in lt_agents if a['status'] != 'REMOVED' and a['strategy_id'] in ('LIVE_BBMA', 'LIVE_CONFLUENCE')
                and not is_superseded(a['strategy_id'], a['id'], current)
                and a['symbol'] not in off.get(a['strategy_id'].replace('LIVE_', ''), [])}
    wanted = set(promoted) | {r['agent_id'] for r in lt_rows} | live_now
    labels = {r['agent_id']: r['agent'] for r in lt_rows + promoted_rows}
    for a in lt_agents:
        if a['id'] in live_now and a['id'] not in labels:
            try:
                labels[a['id']] = build_agent(a['strategy_id'], json.loads(a['config'] or '{}')).label()
            except Exception:
                pass
    quant = sorted((dict(agent=labels.get(aid, aid.split('|')[0]), symbol=aid.split('|')[1], agent_id=aid,
                         verdict=v.get('verdict'), trades=v.get('trades'), net_r=_r(v.get('net_r')),
                         avg_r=_r(v.get('avg_r'), 3), max_dd_r=_r(v.get('max_dd_r')), oos_net_r=_r(v.get('oos_net_r')),
                         days=_r((v['end'] - v['start']) / DAY, 0) if v.get('end') and v.get('start') else None,
                         run=_iso(v.get('created')))
                    for aid, v in q.items() if aid in wanted and v.get('trades')),
                   key=lambda x: (x['symbol'], x['agent']))

    # ---------------- experiments ----------------
    try:
        experiments = json.loads(EXPERIMENTS.read_text(encoding='utf-8')) if EXPERIMENTS.exists() else []
    except (OSError, ValueError):
        experiments = []
    today = datetime.fromtimestamp(now, MYT).date()
    for e in experiments:
        try:
            start = datetime.fromisoformat(e['start']).date()
            e['days_running'] = (today - start).days
            e['review_due'] = bool(e.get('review') and datetime.fromisoformat(e['review']).date() <= today)
        except (KeyError, ValueError, TypeError):
            pass

    acc = dict(type=account.get('account_type'), currency=account.get('currency'))
    if money:
        acc.update(equity=account.get('equity'), balance=account.get('balance'))
    comps = health.get('components') or {}
    return dict(
        generated_utc=_iso(now), generated_myt=datetime.fromtimestamp(now, MYT).strftime('%Y-%m-%d %H:%M MYT'),
        period=dict(last_24h_from=_iso(now - DAY), to=_iso(now)), money_shown=money,
        read_me=('Read-only facts from Grympha Trading Desk for advisory agents. Agents give analysis and '
                 'proposals only; they never place orders or change settings. R = result / planned risk. '
                 f'Treat anything under {MIN_TRADES} trades as too early to judge.'),
        account=acc, totals=total, performance=perf, trades_last_24h=[{k: v for k, v in t.items() if money or k != 'usd'}
                                                                    for t in day],
        open_positions=open_pos, risk=risk, losses=losses, settings=_settings_view(settings, promoted, money),
        live_test=live_test, quant=quant, experiments=experiments,
        health=dict(bot_heartbeat_age_s=_r(now - heartbeat, 0) if isinstance(heartbeat, (int, float)) else None,
                    components={k: v.get('status') for k, v in comps.items()}))


def _settings_view(s, promoted, money):
    tc = s['trade_controls'] or {}
    ledgers = {v.get('ledger'): v.get('label') for v in promoted.values()}
    lots = {(f"Agent · {ledgers.get(k, k)}" if k.startswith('AGENT') else k): v for k, v in (s['strategy_lots'] or {}).items()}
    return dict(
        trade_management={k: tc.get(k) for k in ('partial_enabled', 'partial_percent', 'breakeven_enabled', 'breakeven_offset_points',
                                                 'trailing_enabled', 'trailing_start_r', 'trailing_distance_r', 'max_positions',
                                                 'risk_enabled', 'risk_percent')},
        pair_lots=tc.get('pair_lots'), strategy_lots=lots, trade_windows=tc.get('trade_windows'),
        strategy_settings=s['strategy_settings'], pairs_off=s['disabled_pairs'], bbma_tp_mode=s['bbma_tp_mode'],
        auto_early_exit=s['auto_early_exit'], news_filter_on=s['news_filter_on'],
        promoted_agents=[dict(agent=v.get('label'), symbol=v.get('symbol'), own_rules=(s['agent_management'] or {}).get(aid))
                         for aid, v in sorted(promoted.items(), key=lambda kv: (kv[1].get('symbol') or '', kv[1].get('label') or ''))])


# ----------------------------------------------------------------------------- markdown
def _fmt(v, sign=True, d=2):
    if v is None:
        return '—'
    return f'{v:+.{d}f}' if sign else f'{v:.{d}f}'


def render_md(p) -> str:
    money = p['money_shown']
    L = [f"# Grympha daily data pack · {p['generated_myt']}", '', f"_{p['read_me']}_", '']
    a = p['account']
    if money:
        L.append(f"**Account:** {a.get('type')} · equity {a.get('equity')} {a.get('currency')} · balance {a.get('balance')}")
    t = p['totals']
    L += ['', '## Totals (live account, bot trades)', '| Period | Trades | Win | Net R (trades with R) | Avg R |' + (' USD |' if money else ''),
          '|---|---|---|---|---|' + ('---|' if money else '')]
    for k, name in (('last_24h', 'Last 24 h'), ('last_7d', 'Last 7 days'), ('since_start', f"Since start ({t.get('first_trade') or '—'})")):
        b = t[k]
        L.append(f"| {name} | {b['trades']} | {_pct(b['win_rate'])} | {_fmt(b['net_r'])} ({b['r_trades']}) | {_fmt(b['avg_r'], d=3)} |"
                 + (f" {_fmt(b.get('usd'))} |" if money else ''))
    L += ['', '## Performance by strategy / promoted agent', '| Strategy | 24 h | 7 days | Since start |', '|---|---|---|---|']
    for r in p['performance']:
        cell = lambda b: f"{b['trades']}t {_fmt(b['net_r'])}R" + (f" {_fmt(b.get('usd'))}$" if money else '')
        L.append(f"| {r['strategy']} | {cell(r['last_24h'])} | {cell(r['last_7d'])} | {cell(r['since_start'])} |")
    L += ['', '## Trades closed in the last 24 h']
    if p['trades_last_24h']:
        L += ['| Closed | Strategy | Pair | Side | R | Exit | Loss label |' + (' USD |' if money else ''), '|---|---|---|---|---|---|---|' + ('---|' if money else '')]
        for x in p['trades_last_24h']:
            L.append(f"| {x['closed']} | {x['strategy']} | {x['symbol']} | {x['side']} | {_fmt(x['r'])} | {x['exit']} | "
                     f"{x['loss_label'] or ('' if x.get('usd', x.get('r') or 0) >= 0 else 'pending')} |" + (f" {_fmt(x['usd'])} |" if money else ''))
    else:
        L.append('None.')
    L += ['', f"## Open positions ({len(p['open_positions'])})"]
    for x in p['open_positions']:
        L.append(f"- {x['strategy']} {x['symbol']} {x['side']} · risk {_fmt(x['risk_pct'], False)}% · opened {x['opened']}")
    rk = p['risk']
    L += ['', '## Risk', f"Risk sizing: {'ON ' + str(rk['risk_percent']) + '%' if rk['risk_sizing_on'] else 'OFF (fixed lots)'} · "
          f"max positions {rk['max_positions']} · open now {rk['open_positions']}",
          f"Risk per trade, last 14 days (median % of equity; flag > {RISK_FLAG_PCT:g}%):"]
    for r in rk['per_strategy_pair']:
        L.append(f"- {'⚠ ' if r['flag'] else ''}{r['strategy']} {r['symbol']}: {r['median_risk_pct']}% (max {r['max_risk_pct']}%, {r['orders']} orders)")
    for c in rk['same_direction_clusters']:
        L.append(f"- ⚠ {c['positions']} open {c['side']} positions in related {c['group']}: {', '.join(c['symbols'])}")
    lo = p['losses']
    L += ['', '## Losses', f"Last 7 days by label: {lo['last_7d_by_label'] or '—'}"]
    for w in lo['last_7d_by_strategy']:
        L.append(f"- {w['strategy']}: {w['losses']} losses, most often {w['top_label']} ({int(w['top_share'] * 100)}%)")
    lt = p['live_test']
    L += ['', '## Live Test', lt['note'], '', '**Promoted agents (trading live):**']
    for r in lt['promoted_agents']:
        L.append(f"- {r['agent']} {r['symbol']}: {r['trades']} trades, net {_fmt(r['net_r'])}R, avg {_fmt(r['avg_r'], d=3)}, t {_fmt(r['t_score'])}"
                 + ('' if r['enough_data'] else ' · too early'))
    L += ['', f"**Agents with ≥ {MIN_TRADES} trades:**"]
    for r in lt['agents_with_enough_data']:
        L.append(f"- {r['agent']} {r['symbol']}: {r['trades']}t win {_pct(r['win_rate'])} net {_fmt(r['net_r'])}R avg {_fmt(r['avg_r'], d=3)} t {_fmt(r['t_score'])} · 7d {_fmt(r['last_7d_r'])}R")
    if lt['milestones']:
        L.append('Milestones in the last 24 h: ' + '; '.join(f"{m['agent']} {m['symbol']} reached {m['reached']} trades" for m in lt['milestones']))
    L += ['', '## Quant (latest backtests)']
    for q in p['quant']:
        L.append(f"- {q['agent']} {q['symbol']}: {q['verdict']} · {q['trades']}t net {_fmt(q['net_r'])}R avg {_fmt(q['avg_r'], d=3)} · {q['days']} d · run {q['run']}")
    L += ['', '## Experiments']
    for e in p['experiments']:
        L.append(f"- **{e.get('name')}** (since {e.get('start')}, {e.get('days_running', '?')} d{', REVIEW DUE' if e.get('review_due') else ''}): "
                 f"{e.get('change')} · success = {e.get('success')} · review {e.get('review')}")
    h = p['health']
    L += ['', '## Health', f"Bot heartbeat {h['bot_heartbeat_age_s']} s ago · " + ', '.join(f'{k} {v}' for k, v in h['components'].items())]
    return '\n'.join(L) + '\n'


def _pct(v):
    return '—' if v is None else f'{v * 100:.0f}%'


# ----------------------------------------------------------------------------- files
def write(store, cfg, now=None, folder=FOLDER):
    now = time.time() if now is None else now
    pack = build(store, cfg, now)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(now, MYT).strftime('%Y-%m-%d')
    text = json.dumps(pack, indent=1, default=str)
    md = render_md(pack)
    for name in (stamp, 'latest'):
        (folder / f'{name}.json').write_text(text, encoding='utf-8')
        (folder / f'{name}.md').write_text(md, encoding='utf-8')
    return folder / f'{stamp}.json', folder / f'{stamp}.md'


def due(now, folder=FOLDER, hour_myt=6) -> bool:
    """True once a Malaysia day after `hour_myt` when that day's pack is not written yet."""
    t = datetime.fromtimestamp(now, MYT)
    return t.hour >= hour_myt and not (folder / f"{t.strftime('%Y-%m-%d')}.json").exists()


def maybe_write(store, cfg, now=None, folder=FOLDER):
    now = time.time() if now is None else now
    hour = int((cfg.get('daily_pack') or {}).get('hour_myt', 6))
    if (cfg.get('daily_pack') or {}).get('enabled', True) and due(now, folder, hour):
        return write(store, cfg, now, folder)
    return None


if __name__ == '__main__':
    from dashboard_store import Store
    c = json.loads((ROOT / 'config.json').read_text(encoding='utf-8-sig'))
    print(*write(Store(ROOT / 'dashboard.sqlite3'), c), sep='\n')
