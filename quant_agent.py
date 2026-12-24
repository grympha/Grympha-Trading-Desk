"""Quant Agent — historical backtests of Live Test agents on MT5 history. READ-ONLY, simulated.

Runs any Live Test agent (the same agent code) through the SAME Live Test engine logic
(`LiveTestEngine._run_agent`: monitoring, freshness gate, position cap, Simulator fills/exits),
replacing only two things:
  * the market: `HistoricalMarket` replays MT5 history and serves ONLY candles already closed at
    the simulated moment (no lookahead). Each M1 candle becomes four quotes — open, the two
    extremes (low first on an up candle, high first on a down candle), close — so stops and
    targets are hit inside the minute like a live 15 s poll would see them;
  * persistence: trades and signal-log records are collected in memory, nothing is written to
    the dashboard database.
Results are therefore the same R-based records as Live Test, available in minutes instead of weeks.

Tick mode (default for agents entering on M1/M5, `--ticks` / `--no-ticks` to force): the quotes are
real MT5 ticks polled every 15 s like Live Test's cycle, because the four fixed quotes per minute
mis-order fills and stops that sit inside one-minute ranges (1 Dec 2026 parity check vs Live Test).

Limits (shown in every report): in M1 mode fills come from M1 candles, not ticks, and the spread is
the M1 candle's recorded spread (often the minimum of that minute); plus optional `extra_spread_points`;
history depth is whatever the terminal holds (Tools > Options > Charts > Max bars in chart).

Clock: a UTC+2/+3 broker (RoboForex: server = New York + 7 h) is read with the offset valid at each moment,
so the replay runs in true UTC all year; rules set in MT5 server hours move with the server, as live after its
summer offset update. Any other configured offset stays fixed. Around the autumn change one crypto hour repeats
in server time and may mix.

It never imports the executor and never calls an order API; a guard test enforces it.

Usage:
  python quant_agent.py --strategy LIVE_BBMA --setup MOMENTUM_REENTRY --symbol GBPAUD --days 30
  python quant_agent.py --live --days 30          # every live-strategy agent on every pair
  python quant_agent.py --all --days 14           # every Live Test agent
Reports go to reports/quant_<time>.csv and .html.
"""
from __future__ import annotations
import argparse
import bisect
import csv
import html
import json
import math
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from live_test import LiveAgent, LiveTestEngine, VALID, build_agent
from market_data import Bar, Quote

ROOT = Path(__file__).resolve().parent
DAY_SECONDS = 86400
TF_SECONDS = {'M1': 60, 'M5': 300, 'M15': 900, 'M30': 1800, 'H1': 3600, 'H4': 14400, 'D1': 86400}
SAMPLE_OFFSETS = (1, 20, 40, 59)          # seconds into each M1 candle: open, extreme, extreme, close
TICK_STEP_SECONDS = 15                    # tick mode: Live Test's poll interval
WARMUP_BARS = {'M1': 600, 'M5': 12000, 'M15': 600, 'M30': 400, 'H1': 600, 'H4': 600, 'D1': 200}   # M5: Asia break's 20-day median needs ~40 days


# --------------------------------------------------------------------------- broker clock
def _us_summer(year):
    """[start, end) of New York summer time as UTC epochs: 2nd Sunday of March, 1st Sunday of November, 02:00."""
    def sunday(month, nth, hour):
        first = datetime(year, month, 1, hour, tzinfo=timezone.utc)
        return int(first.timestamp()) + ((6 - first.weekday()) % 7 + 7 * (nth - 1)) * DAY_SECONDS
    return sunday(3, 2, 7), sunday(11, 1, 6)


def server_offset(epoch, base):
    """Broker server hours ahead of UTC at `epoch`. `base` = the configured offset (measured today): 2 or 3 is
    a New York + 7 h server (2 winter, 3 US summer); anything else is a fixed clock."""
    if base not in (2, 3):
        return base
    start, end = _us_summer(datetime.fromtimestamp(epoch, timezone.utc).year)
    return 3 if start <= epoch < end else 2


def clock_spans(start, end, base):
    """[(from, to, offset hours)] covering [start, end) with one constant server offset each."""
    cuts = [start]
    if base in (2, 3):
        for year in range(datetime.fromtimestamp(start, timezone.utc).year,
                          datetime.fromtimestamp(end, timezone.utc).year + 1):
            cuts += [t for t in _us_summer(year) if start < t < end]
    return [(a, b, server_offset(a, base)) for a, b in zip(cuts, cuts[1:] + [end])]


# --------------------------------------------------------------------------- market
class HistoricalMarket:
    """Replays bars. Same read-only interface the Live Test engine and agents use
    (resolve_symbol / spec / quote / is_fresh / candles); nothing else exists here."""

    def __init__(self, symbol, bars: dict, point, digits, tick_size=None, extra_spread_points=0.0):
        self.symbol, self.point, self.digits = symbol, float(point), int(digits)
        self.tick_size = float(tick_size or point)
        self.extra = float(extra_spread_points) * self.point
        self.bars = {tf: sorted(b, key=lambda x: x[0]) for tf, b in bars.items()}   # tf -> [(t,o,h,l,c,spread_pts)]
        self.times = {tf: [b[0] for b in bs] for tf, bs in self.bars.items()}
        self._quote = None
        self._memo = {}
        self.tick_feed = False      # True in tick mode: exits then see every tick between polls
        self.recent = []            # those ticks, [(epoch, bid, ask)], kept by replay_ticks

    def ticks(self, symbol, start, end):
        return [x for x in self.recent if start < x[0] <= end]

    # -- the replay loop sets the current quote --
    def set_quote(self, bid, ask, t):
        self._quote = Quote(self.symbol, bid, ask, t, 0.0, self.point, self.digits)

    def resolve_symbol(self, base):
        return self.symbol if base == self.symbol else None

    def spec(self, symbol):
        return dict(point=self.point, digits=self.digits, tick_size=self.tick_size)

    def quote(self, symbol, now=None, max_age=None):
        if self._quote is None:
            raise ValueError('No quote yet')
        q = self._quote
        return q._replace(age=max(0.0, (now or q.time) - q.time))

    def is_fresh(self, q, max_age=None):
        return q.age <= 60

    def candles(self, symbol, timeframe, count, now=None):
        """The last `count` candles CLOSED at `now` (open time + length <= now)."""
        if timeframe not in self.bars:
            raise ValueError(f'No {timeframe} history for {symbol}')
        dur = TF_SECONDS[timeframe]
        end = bisect.bisect_right(self.times[timeframe], now - dur)
        key = (timeframe, count, end)              # unchanged until a new candle closes
        if key not in self._memo:
            if len(self._memo) > 64:
                self._memo.clear()
            rows = self.bars[timeframe][max(0, end - count):end]
            self._memo[key] = [Bar(int(r[0]), r[1], r[2], r[3], r[4]) for r in rows]
        return list(self._memo[key])


def m1_samples(bar, point, extra):
    """Four (time, bid, ask) quotes inside one M1 candle; ask = bid + recorded spread (+ extra)."""
    t, o, h, l, c, spread = bar
    s = max(float(spread), 0.0) * point + extra
    path = (o, l, h, c) if c >= o else (o, h, l, c)
    return [(t + off, round(p, 10), round(p + s, 10)) for off, p in zip(SAMPLE_OFFSETS, path)]


# --------------------------------------------------------------------------- engine
class ReplayEngine(LiveTestEngine):
    """LiveTestEngine without a database: the per-agent cycle logic is inherited unchanged."""

    def __init__(self, max_gap_default=120, rules_cfg=None, management=None):
        self.store = None
        self.max_gap_default = max_gap_default
        self.rules_cfg = rules_cfg          # weekend_close settings, exactly as the live engine
        self.management = management        # dashboard break-even / trailing for promoted agents
        self.agents = {}
        self._batch = None
        self.closed = []
        self.signal_log = []

    def _save_agent(self, la):
        pass

    def _save_position(self, pos):
        if pos.get('status') == 'CLOSED' and pos['trade_id'] not in self._closed_ids:
            self._closed_ids.add(pos['trade_id'])
            self.closed.append(dict(pos))
            self.closed_by_agent.setdefault(pos['agent_id'], []).append(dict(pos))

    def _drain_signal_log(self, la, symbol, now):
        for ev in la.state.pop('_emit', None) or []:
            self.signal_log.append(dict(ev, agent_id=la.id, epoch=ev.get('epoch', now)))

    def _set_clock(self, now):
        """Give every rule written in MT5 server hours the server offset valid at `now` (see the module notes)."""
        base = (self._cfg or {}).get('tick_timestamp_offset_hours') or 0
        offset = server_offset(now, base)
        if offset == self._offset:
            return
        self._offset, shift = offset, offset - base
        if self._cfg is not None:
            self.rules_cfg = dict(self._cfg, tick_timestamp_offset_hours=offset)
        if hasattr(self.management, 'offset_hours'):
            self.management.offset_hours = offset
        for la, config in self._configs:
            c = dict(config)
            if getattr(la.agent, 'server_hours', False) and c.get('entry_hours_utc'):
                c['entry_hours_utc'] = [(m - int(shift * 60)) % 1440 for m in c['entry_hours_utc']]
            if c.get('session_utc_offset_hours') is not None:
                c['session_utc_offset_hours'] += shift
            la.agent.config = c

    def _start_clock(self, las):
        self._cfg, self._offset = self.rules_cfg, None
        self._configs = [(la, la.agent.config) for la in las]
        self._management_offset = getattr(self.management, 'offset_hours', None)

    def _stop_clock(self):
        self.rules_cfg = self._cfg
        for la, config in self._configs:
            la.agent.config = config
        if self._management_offset is not None:
            self.management.offset_hours = self._management_offset

    def replay(self, agent, market: HistoricalMarket, start, end, progress=None):
        """Run one agent from `start` to `end` (epochs). Returns (closed trades, open positions)."""
        (trades, still_open), = self.replay_many([agent], market, start, end, progress).values()
        return trades, still_open

    def replay_many(self, agents, market: HistoricalMarket, start, end, progress=None):
        try:
            return self._replay_many(agents, market, start, end, progress)
        finally:
            self._stop_clock()

    def _replay_many(self, agents, market, start, end, progress):
        """Run several agents on ONE pair in lockstep, sample by sample, so they share every candle
        window and indicator calculation. Returns {agent_id: (closed trades, open positions)}."""
        self._closed_ids, self.closed_by_agent = set(), {}
        las = [LiveAgent(a, market.symbol, 'RUNNING') for a in agents]
        self.agents = {la.id: la for la in las}
        m1 = market.bars['M1']
        self._start_clock(las)
        i0 = bisect.bisect_left(market.times['M1'], start)
        i1 = bisect.bisect_left(market.times['M1'], end)
        last_report = time.time()
        for k in range(i0, i1):
            self._set_clock(m1[k][0])
            for t, bid, ask in m1_samples(m1[k], market.point, market.extra):
                market.set_quote(bid, ask, t)
                for la in las:
                    self._run_agent(la, market, t)
            if progress and time.time() - last_report > 5:
                progress((k - i0) / max(1, i1 - i0))
                last_report = time.time()
        return {la.id: (self.closed_by_agent.get(la.id, []), la.open_positions) for la in las}

    def replay_ticks(self, agents, market: HistoricalMarket, tick_parts, start, end, step=TICK_STEP_SECONDS,
                     progress=None):
        try:
            return self._replay_ticks(agents, market, tick_parts, start, end, step, progress)
        finally:
            self._stop_clock()

    def _replay_ticks(self, agents, market, tick_parts, start, end, step, progress):
        """Tick mode: poll real MT5 ticks every `step` seconds like Live Test's cycle (the quote is the last
        tick at or before the poll). `tick_parts` yields [(epoch, bid, ask)] chunks in time order (one day
        each, so a year of gold never sits in memory). No call while the last tick is over 60 s old
        (closed market), the same as the M1 mode has no candle then. Returns the same as replay_many."""
        self._closed_ids, self.closed_by_agent = set(), {}
        las = [LiveAgent(a, market.symbol, 'RUNNING') for a in agents]
        self.agents = {la.id: la for la in las}
        self._start_clock(las)
        parts, chunk, i, last = iter(tick_parts), [], 0, None
        market.tick_feed, market.recent = True, []
        lookback = max([getattr(a, 'tick_lookback_seconds', 0) for a in agents] or [0])
        t = start
        last_report = time.time()
        while t < end:
            while True:                                  # advance to the last tick <= t
                if i < len(chunk) and chunk[i][0] <= t:
                    last, i = chunk[i], i + 1
                    market.recent.append(last)
                    continue
                if i >= len(chunk):
                    nxt = next(parts, None)
                    if nxt is None:
                        break
                    chunk, i = nxt, 0
                    continue
                break
            if last is not None and t - last[0] <= 60:
                self._set_clock(t)
                market.set_quote(last[1], last[2], last[0])
                for la in las:
                    self._run_agent(la, market, t)
                # keep only the ticks an open position has not seen yet
                seen = [p.get('last_sample_epoch', t) for la in las for p in la.open_positions]
                keep = min(seen) if seen else t
                keep = min(keep, t - lookback)           # agents that read a past tick window (profiles)
                market.recent = [x for x in market.recent if x[0] > keep]
            t += step
            if progress and time.time() - last_report > 5:
                progress((t - start) / max(1.0, end - start))
                last_report = time.time()
        return {la.id: (self.closed_by_agent.get(la.id, []), la.open_positions) for la in las}


# --------------------------------------------------------------------------- stats
SESSIONS = (('Asia', 0, 7), ('London', 7, 13), ('New York', 13, 21), ('Late', 21, 24))


def session_of(epoch):
    h = datetime.fromtimestamp(epoch, timezone.utc).hour
    return next(name for name, a, b in SESSIONS if a <= h < b)


def summarise(trades, split=0.7):
    """Valid-trade statistics plus month / session breakdowns and an in- / out-of-sample split."""
    valid = sorted((t for t in trades if t.get('data_quality_status') == VALID), key=lambda t: t['entry_time'])

    def block(ts):
        rs = [t.get('pnl_r') or 0.0 for t in ts]
        wins = [r for r in rs if r > 0]
        losses = [r for r in rs if r <= 0]
        equity = peak = dd = 0.0
        for r in rs:
            equity += r
            peak = max(peak, equity)
            dd = min(dd, equity - peak)
        pf = (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else (math.inf if wins else None)
        return dict(trades=len(rs), win_rate=(len(wins) / len(rs)) if rs else None, net_r=round(sum(rs), 3),
                    avg_r=round(sum(rs) / len(rs), 4) if rs else None, profit_factor=pf, max_dd_r=round(dd, 3),
                    best_r=round(max(rs), 2) if rs else None)

    by_month, by_session = defaultdict(list), defaultdict(list)
    for t in valid:
        by_month[datetime.fromtimestamp(t['entry_time'], timezone.utc).strftime('%Y-%m')].append(t)
        by_session[session_of(t['entry_time'])].append(t)
    cut = int(len(valid) * split)
    out = block(valid)
    out.update(excluded=len(trades) - len(valid),
               in_sample=block(valid[:cut]), out_of_sample=block(valid[cut:]),
               months={k: block(v) for k, v in sorted(by_month.items())},
               sessions={k: block(by_session[k]) for k, _, _ in SESSIONS if by_session.get(k)})
    # one huge winner can carry a whole result (e.g. a tiny stop); show the result without it
    if len(valid) >= 5:
        rs = sorted(t.get('pnl_r') or 0.0 for t in valid)
        out['net_r_without_best'] = round(sum(rs[:-1]), 3)
    return out


def verdict(s, min_trades=30):
    """Plain-language label. Needs enough trades AND a positive out-of-sample part."""
    if s['trades'] < min_trades:
        return 'TOO FEW TRADES'
    oos = s['out_of_sample']
    robust = (s.get('net_r_without_best', s['net_r']) > 0 and (oos['net_r'] or 0) > 0)
    if s['avg_r'] and s['avg_r'] > 0.05 and robust:
        return 'EDGE (keep testing live)'
    if s['avg_r'] is not None and s['avg_r'] < -0.15:
        return 'LOSING (switch off)'
    return 'NO CLEAR EDGE'


# --------------------------------------------------------------------------- MT5 history
def load_history(mt5, symbol, start, end, timeframes, cfg):
    """Closed + forming bars from MT5 for [start - warm-up, end], converted to UTC with the bar
    offset valid at each moment (server_offset). Returns (bars per tf, point, digits, tick_size)."""
    if not mt5.symbol_select(symbol, True):
        raise ValueError(f'{symbol}: not available at the broker')
    info = mt5.symbol_info(symbol)
    base = float(cfg.get('bar_timestamp_offset_hours', 0) or 0)
    out = {}
    for tf in timeframes:
        dur = TF_SECONDS[tf]
        out[tf] = []
        spans = clock_spans(start - WARMUP_BARS.get(tf, 600) * dur, end, base)
        for a, b, hours in spans:
            off = int(hours * 3600)
            rows = mt5.copy_rates_range(symbol, getattr(mt5, 'TIMEFRAME_' + tf),
                                        datetime.fromtimestamp(a + off, timezone.utc), datetime.fromtimestamp(b + off, timezone.utc))
            out[tf] += [(int(r['time']) - off, float(r['open']), float(r['high']), float(r['low']),
                         float(r['close']), float(r['spread'])) for r in (rows if rows is not None else [])
                        if b == end or int(r['time']) - off < b]
        if not out[tf]:
            raise ValueError(f'{symbol}: no {tf} history for this period')
    return out, float(info.point), int(info.digits), float(getattr(info, 'trade_tick_size', 0) or info.point)


# --------------------------------------------------------------------------- runs
def registered_jobs(store, strategies=None, symbols=None, variant=None):
    """[(agent, symbol)] for the agents registered in Live Test right now (not removed), rebuilt from
    their saved config so each result lands on the same agent id the dashboard and Signal Agent use.
    variant: keep only agents with this label (one setup / mode / filter of a strategy).
    Live-strategy versions superseded by a settings change (paused, kept for their trades) are skipped:
    a run tests the CURRENT live settings only; their earlier results stay in the Quant tab."""
    from live_test import current_live_versions, is_superseded
    current = current_live_versions(store)
    with store.connect() as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        rows = db.execute('SELECT id, strategy_id, symbol, config, status FROM live_test_agents').fetchall()             if 'live_test_agents' in tables else []
    jobs = []
    for r in rows:
        if r['status'] == 'REMOVED' or (strategies and r['strategy_id'] not in strategies)                 or (symbols and r['symbol'] not in symbols) or is_superseded(r['strategy_id'], r['id'], current):
            continue
        try:
            agent = build_agent(r['strategy_id'], json.loads(r['config'] or '{}'))
        except Exception:
            agent = None
        if agent is not None and f"{agent.strategy_id}|{r['symbol']}|{agent.config_id}" == r['id'] \
                and (variant is None or agent.label() == variant):
            jobs.append((agent, r['symbol']))
    return jobs


def jobs_for(scope, cfg, store, strategy=None, setup=None, symbol=None):
    """[(agent, symbol)] to backtest. scope: 'one' | 'live' | 'all'."""
    from live_test import LiveTestEngine as _E, ensure_default_agents, live_strategy_agents
    if scope == 'live':
        return live_strategy_agents(cfg, store)
    if scope == 'all':
        tmp = _E.__new__(_E)
        tmp.store, tmp.agents, tmp._batch = store, {}, None
        tmp.register = lambda agent, base, status='PAUSED': tmp.agents.setdefault(f'{agent.strategy_id}|{base}|{agent.config_id}', LiveAgent(agent, base, status))
        tmp._sync = lambda: None
        tmp.set_status = lambda *a, **k: None
        ensure_default_agents(tmp, cfg)
        return [(la.agent, la.base_symbol) for la in tmp.agents.values()]
    for agent, base in live_strategy_agents(cfg, store) if strategy and strategy.startswith('LIVE_') else []:
        if agent.strategy_id == strategy and base == symbol and (setup is None or agent.config.get('setup') == setup):
            return [(agent, symbol)]
    config = {'setup': setup} if setup else {}
    agent = build_agent(strategy, config)
    if agent is None:
        raise SystemExit(f'Unknown strategy {strategy}')
    return [(agent, symbol)]


def load_ticks(mt5, symbol, start, end, cfg, extra=0.0, chunk=DAY_SECONDS):
    """MT5 tick history [(epoch, bid, ask)] for [start, end], fetched one day at a time (a month of
    gold is millions of ticks). ask gets `extra` added (spread stress test)."""
    base = float(cfg.get('tick_timestamp_offset_hours', 0) or 0)
    t = start
    while t < end:
        b = clock_spans(t, min(end, t + chunk), base)[0][1]      # a chunk never crosses a clock change
        off = server_offset(t, base) * 3600
        rows = mt5.copy_ticks_range(symbol, int(t + off), int(b + off), mt5.COPY_TICKS_INFO)
        part = []
        for r in rows if rows is not None else []:
            x, bid, ask = float(r['time_msc']) / 1000 - off, float(r['bid']), float(r['ask'])
            if t <= x < b and bid > 0 and ask >= bid:
                part.append((x, bid, ask + extra))
        yield part
        t = b


def run_tick_agents(agents, symbol, start, end, cfg, mt5, extra_spread_points=0.0):
    """Tick-mode agents (TrailFlip): replay MT5 ticks through the agent's own run_ticks, the code
    Live Test runs. Returns {agent: (trades, open position or None, first tick epoch)}."""
    bars, point, digits, _ = load_history(mt5, symbol, start, end, ('M1',), cfg)
    m1 = [Bar(int(r[0]), r[1], r[2], r[3], r[4]) for r in bars['M1']]
    runs = {a: dict(st={}, pos=None, trades=[]) for a in agents}
    first = None
    for part in load_ticks(mt5, symbol, start, end, cfg, extra_spread_points * point):
        if part and first is None:
            first = part[0][0]
        for a, r in runs.items():
            closed, r['pos'] = a.run_ticks(r['st'], r['pos'], part, m1, point, digits, symbol,
                                           f"{a.strategy_id}|{symbol}|{a.config_id}")
            r['trades'].extend(closed)
    if first is None:
        raise ValueError(f'{symbol}: no tick history for this period')
    return {a: (r['trades'], r['pos'], first) for a, r in runs.items()}


def run(jobs, start, end, cfg, mt5, extra_spread_points=0.0, log=print, management=None, ticks=None):
    """Backtest every (agent, symbol). History is loaded once per symbol and shared.
    Tick mode: quotes come from real MT5 ticks polled every 15 s (as Live Test) instead of four quotes
    per M1 candle. Needed for agents whose entries / stops sit inside one-minute ranges (M1/M5 scalps):
    the M1 mode's fixed open-low-high-close order mis-orders fills and stops there.
    ticks: None = auto (M1/M5 agents in tick mode, see uses_ticks), True / False = force for all."""
    by_symbol = defaultdict(list)
    for agent, symbol in jobs:
        by_symbol[symbol].append(agent)
    results, done, total = [], 0, len(jobs)
    log(f'PROGRESS 0/{total}')
    for symbol, all_agents in by_symbol.items():
        ticky = [a for a in all_agents if getattr(a, 'tick_mode', False)]
        agents = [a for a in all_agents if not getattr(a, 'tick_mode', False)]
        if ticky:
            done += len(ticky)
            t0 = time.time()
            try:
                outcome = run_tick_agents(ticky, symbol, start, end, cfg, mt5, extra_spread_points)
            except Exception as exc:
                log(f'{symbol}: tick replay skipped ({exc})')
                outcome = {}
            seconds = round((time.time() - t0) / max(1, len(ticky)), 1)
            for agent, (trades, still_open, first) in outcome.items():
                s = summarise(trades)
                results.append(dict(strategy_id=agent.strategy_id, label=agent.label(), symbol=symbol,
                                    config_id=agent.config_id, setup='', start=max(start, first), end=end,
                                    open_at_end=int(still_open is not None), stats=s, verdict=verdict(s),
                                    seconds=seconds, trades=trades))
                log(f"{symbol:11s} {agent.label()[:46]:46s} {s['trades']:4d} trades  "
                    f"net {s['net_r']:+7.2f}R  avg {s['avg_r'] if s['avg_r'] is not None else 0:+.3f}R  "
                    f"{verdict(s)}  ({seconds}s, MT5 ticks)")
            log(f'PROGRESS {done}/{total}')
        if not agents:
            continue
        done += len(agents)
        try:
            bars, point, digits, tick = load_history(mt5, symbol, start, end,
                                                     ('M1', 'M5', 'M15', 'M30', 'H1', 'H4', 'D1'), cfg)
        except Exception as exc:
            log(f'{symbol}: skipped ({exc})')
            log(f'PROGRESS {done}/{total}')
            continue
        first = bars['M1'][0][0] if bars['M1'] else end
        groups = ((True, [a for a in agents if uses_ticks(a, ticks)]),
                  (False, [a for a in agents if not uses_ticks(a, ticks)]))
        for by_tick, group in groups:
            if not group:
                continue
            t0 = time.time()
            market = HistoricalMarket(symbol, bars, point, digits, tick, extra_spread_points)
            engine = ReplayEngine(rules_cfg=cfg, management=management)
            try:
                if by_tick:
                    parts = load_ticks(mt5, symbol, max(start, first), end, cfg, extra_spread_points * point)
                    outcome = engine.replay_ticks(group, market, parts, max(start, first), end)
                else:
                    outcome = engine.replay_many(group, market, max(start, first), end)
            except Exception as exc:
                log(f'{symbol}: skipped ({exc})')
                continue
            seconds = round((time.time() - t0) / max(1, len(group)), 1)
            for agent in group:
                trades, still_open = outcome[f"{agent.strategy_id}|{symbol}|{agent.config_id}"]
                s = summarise(trades)
                row = dict(strategy_id=agent.strategy_id, label=agent.label(), symbol=symbol,
                           config_id=agent.config_id, setup=agent.config.get('setup', ''),
                           start=max(start, first), end=end, open_at_end=len(still_open), stats=s,
                           verdict=verdict(s), seconds=seconds, trades=trades, mode='ticks' if by_tick else 'm1')
                results.append(row)
                log(f"{symbol:11s} {agent.label()[:46]:46s} {s['trades']:4d} trades  "
                    f"net {s['net_r']:+7.2f}R  avg {s['avg_r'] if s['avg_r'] is not None else 0:+.3f}R  "
                    f"{row['verdict']}  ({row['seconds']}s{', MT5 ticks 15 s' if by_tick else ''})")
        log(f'PROGRESS {done}/{total}')
    return results


FAST_TIMEFRAMES = ('M1', 'M5')


def uses_ticks(agent, ticks=None) -> bool:
    """ticks True/False forces the mode; None (auto) = tick mode for agents entering on M1/M5, whose
    entries and stops sit inside one-minute ranges (the M1 mode mis-orders them: 1 Dec 2026 parity check
    vs Live Test: Momentum M1 mode -43R vs Live Test +23.5R, tick mode +20.9R)."""
    if ticks is not None:
        return bool(ticks)
    return getattr(agent, 'timeframe', None) in FAST_TIMEFRAMES


# --------------------------------------------------------------------------- results store
# The newest backtest per agent id, read by the Signal Agent to grade live setups. Compact stats
# only (no trade list). Agent ids match Live Test ids, so a result applies to the same config.
RESULTS_SCHEMA = '''CREATE TABLE IF NOT EXISTS quant_results(
 agent_id TEXT PRIMARY KEY, strategy_id TEXT, symbol TEXT, config_id TEXT, setup TEXT,
 start REAL, end REAL, created REAL, verdict TEXT, stats TEXT)'''


def compact(stats):
    keep = ('trades', 'win_rate', 'net_r', 'avg_r', 'max_dd_r', 'net_r_without_best', 'excluded')
    out = {k: stats.get(k) for k in keep}
    pf = stats.get('profit_factor')
    out['profit_factor'] = None if pf is None or math.isinf(pf) else pf
    oos = stats.get('out_of_sample') or {}
    out['oos_trades'], out['oos_net_r'] = oos.get('trades'), oos.get('net_r')
    return out


# Every agent's newest result PER HISTORY LENGTH (7/30/90... days), for the dashboard's Period filter.
# quant_results above stays "newest of any length" (what the Signal Agent grades with).
HISTORY_SCHEMA = '''CREATE TABLE IF NOT EXISTS quant_history(
 agent_id TEXT, days INTEGER, strategy_id TEXT, symbol TEXT, config_id TEXT, setup TEXT,
 start REAL, end REAL, created REAL, verdict TEXT, stats TEXT, PRIMARY KEY (agent_id, days))'''


STANDARD_DAYS = (7, 14, 30, 60, 90, 180, 365)


def _days(r):
    """History length of a result in whole days: the requested --days when known; otherwise end - start,
    snapped to the nearest standard length within 10 % (history can start a little after the request)."""
    if r.get('days'):
        return max(1, int(round(float(r['days']))))
    d = (r['end'] - r['start']) / DAY_SECONDS
    near = min(STANDARD_DAYS, key=lambda s: abs(s - d))
    return near if abs(near - d) <= 0.1 * near else max(1, int(round(d)))


def _backfill_history(db):
    """Results saved before quant_history existed: file them under their (snapped) length."""
    db.execute(HISTORY_SCHEMA)
    have = {r[0] for r in db.execute('SELECT DISTINCT agent_id FROM quant_history')}
    for r in db.execute('SELECT * FROM quant_results').fetchall():
        if r['agent_id'] not in have:
            db.execute('INSERT OR IGNORE INTO quant_history VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                       (r['agent_id'], _days(dict(start=r['start'], end=r['end'])), r['strategy_id'], r['symbol'],
                        r['config_id'], r['setup'], r['start'], r['end'], r['created'], r['verdict'], r['stats']))


def save_results(store, results, now=None):
    now = time.time() if now is None else now
    with store.connect() as db:
        db.execute(RESULTS_SCHEMA)
        _backfill_history(db)
        for r in results:
            row = (f"{r['strategy_id']}|{r['symbol']}|{r['config_id']}", r['strategy_id'], r['symbol'],
                   r['config_id'], r.get('setup') or '', r['start'], r['end'], now, r['verdict'],
                   json.dumps(compact(r['stats']), allow_nan=False))
            db.execute('INSERT OR REPLACE INTO quant_results VALUES (?,?,?,?,?,?,?,?,?,?)', row)
            db.execute('INSERT OR REPLACE INTO quant_history VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                       (row[0], _days(r)) + row[1:])


def load_results(store):
    """{agent_id: dict(verdict, start, end, created, **compact stats)}; empty before the first run."""
    with store.connect() as db:
        db.execute(RESULTS_SCHEMA)
        rows = db.execute('SELECT * FROM quant_results').fetchall()
    return {r['agent_id']: dict(json.loads(r['stats']), verdict=r['verdict'], start=r['start'], end=r['end'],
                                created=r['created']) for r in rows}


def report_view(store):
    """Dashboard view: every saved backtest (one per agent and history length) beside the same agent's
    Live Test record and status. `latest` marks each agent's newest result of any length."""
    results = load_results(store)
    if not results:
        return dict(status='WAITING', rows=[], note='No Quant Agent backtest yet. Run it from the project folder, '
                    'e.g. "python quant_agent.py --live --days 30" (needs MT5 open; takes a few minutes).')
    with store.connect() as db:
        _backfill_history(db)
        history = db.execute('SELECT * FROM quant_history').fetchall()
        agents = {r['id']: r for r in db.execute('SELECT id, strategy_id, config, status FROM live_test_agents')}
        trades = defaultdict(list)
        for r in db.execute('SELECT agent_id, payload FROM live_test_trades'):
            if r['agent_id'] in results:
                trades[r['agent_id']].append(json.loads(r['payload']))
    labels, forward = {}, {}
    rows = []
    for h in history:
        aid = h['agent_id']
        strategy_id, symbol = aid.split('|')[:2]
        a = agents.get(aid)
        if aid not in labels:
            labels[aid] = strategy_id
            if a is not None:
                try:
                    labels[aid] = build_agent(a['strategy_id'], json.loads(a['config'])).label()
                except Exception:
                    pass
            fwd = summarise(trades[aid]) if trades.get(aid) else None
            forward[aid] = None if fwd is None else dict(trades=fwd['trades'], win_rate=fwd['win_rate'],
                                                         net_r=fwd['net_r'], avg_r=fwd['avg_r'])
        b = dict(json.loads(h['stats']), verdict=h['verdict'], start=h['start'], end=h['end'], created=h['created'])
        newest = results.get(aid)
        rows.append(dict(agent_id=aid, strategy_id=strategy_id, symbol=symbol, label=labels[aid], days=h['days'],
                         latest=bool(newest and abs(newest['created'] - h['created']) < 1e-6
                                     and abs(newest['start'] - h['start']) < 1e-6),
                         agent_status=a['status'] if a is not None else 'REMOVED', backtest=b, forward=forward[aid]))
    rows.sort(key=lambda r: (-(r['backtest'].get('net_r') or 0), r['symbol']))
    created = [b['created'] for b in results.values()]
    counts = defaultdict(int)
    for b in results.values():
        counts[b['verdict']] += 1
    return dict(status='OK', rows=rows, verdicts=dict(counts), last_run_epoch=max(created),
                periods=sorted({r['days'] for r in rows}),
                window_start=min(b['start'] for b in results.values()), window_end=max(b['end'] for b in results.values()))


# --------------------------------------------------------------------------- reports
def write_reports(results, folder: Path, start, end, extra_spread_points):
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    csv_path, html_path, trades_path = (folder / f'quant_{stamp}.csv', folder / f'quant_{stamp}.html',
                                        folder / f'quant_{stamp}_trades.csv')
    cols = ['strategy_id', 'setup', 'symbol', 'label', 'trades', 'win_rate', 'net_r', 'avg_r', 'profit_factor',
            'max_dd_r', 'best_r', 'net_r_without_best', 'oos_trades', 'oos_net_r', 'excluded', 'verdict', 'config_id']
    with open(csv_path, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in results:
            s = r['stats']
            w.writerow([r['strategy_id'], r['setup'], r['symbol'], r['label'], s['trades'], s['win_rate'], s['net_r'],
                        s['avg_r'], s['profit_factor'], s['max_dd_r'], s['best_r'], s.get('net_r_without_best'),
                        s['out_of_sample']['trades'], s['out_of_sample']['net_r'], s['excluded'], r['verdict'],
                        r['config_id']])
    tcols = ['strategy_id', 'symbol', 'setup', 'side', 'entry_time', 'entry_price', 'initial_sl', 'initial_tp',
             'exit_time', 'exit_price', 'exit_reason', 'pnl_r', 'data_quality_status', 'signal_reason']
    with open(trades_path, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(tcols)
        for r in results:
            for t in r['trades']:
                w.writerow([r['strategy_id'], r['symbol'], r['setup']] + [
                    datetime.fromtimestamp(t[c], timezone.utc).isoformat() if c in ('entry_time', 'exit_time') and t.get(c)
                    else t.get(c) for c in tcols[3:]])
    html_path.write_text(render_html(results, start, end, extra_spread_points), encoding='utf-8')
    return csv_path, html_path, trades_path


def render_html(results, start, end, extra_spread_points):
    modes = {r.get('mode', 'm1') for r in results}
    tick_text = 'real MT5 ticks polled every 15 s (as Live Test), recorded bid/ask'
    m1_text = 'MT5 M1 history (four quotes per minute), recorded M1 spread'
    source = (tick_text if modes == {'ticks'} else m1_text if modes <= {'m1'} else
              f'{tick_text} for M1/M5 agents ("Ticks" in the Data column), else {m1_text}')
    day = lambda e: datetime.fromtimestamp(e, timezone.utc).strftime('%d %b %Y')
    def f(v, d=2, pct=False):
        if v is None:
            return '—'
        if isinstance(v, float) and math.isinf(v):
            return '∞'
        return f'{v * 100:.0f}%' if pct else f'{v:+.{d}f}' if d else str(v)
    rows = []
    for r in sorted(results, key=lambda r: -(r['stats']['avg_r'] or -9)):
        s = r['stats']
        cls = 'good' if r['verdict'].startswith('EDGE') else 'bad' if r['verdict'].startswith('LOSING') else 'muted'
        rows.append(f"<tr><td>{html.escape(r['label'])}</td><td>{html.escape(r['symbol'])}</td><td>{s['trades']}</td>"
                    f"<td>{f(s['win_rate'], pct=True)}</td><td>{f(s['net_r'])}</td><td>{f(s['avg_r'], 3)}</td>"
                    f"<td>{f(s['profit_factor'])}</td><td>{f(s['max_dd_r'])}</td><td>{f(s.get('net_r_without_best'))}</td>"
                    f"<td>{f(s['out_of_sample']['net_r'])}</td><td class='{cls}'>{html.escape(r['verdict'])}</td>"
                    f"<td>{'Ticks' if r.get('mode') == 'ticks' else 'M1'}</td></tr>")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Quant Agent report</title><style>
:root{{color-scheme:dark;--bg:#0b1b17;--panel:#112822;--line:#24423b;--text:#e8f5f2;--muted:#89ada4;--gold:#ccae76;--good:#5ee0be;--bad:#f28c99}}
body{{margin:0;padding:24px 16px;background:var(--bg);color:var(--text);font:14px/1.5 ui-sans-serif,"Segoe UI",sans-serif}}
h1{{font-size:20px;font-weight:500;color:var(--gold);margin:0 0 4px}}p{{color:var(--muted);margin:4px 0 16px;max-width:900px}}
.wrap{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;min-width:900px;background:var(--panel)}}
th,td{{padding:7px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}}th{{color:var(--muted);font-weight:500}}
td:first-child,th:first-child,td:nth-child(2),th:nth-child(2),td:last-child,th:last-child{{text-align:left}}
.good{{color:var(--good)}}.bad{{color:var(--bad)}}.muted{{color:var(--muted)}}</style></head><body>
<h1>Quant Agent backtest</h1>
<p>{day(start)} – {day(end)} · {len(results)} agent × pair runs · simulated with the Live Test engine on {source}{f' + {extra_spread_points:g} points' if extra_spread_points else ''}. Valid trades only. "Without best" removes the single biggest win;
"Out-of-sample" is the last 30% of trades. Backtests are optimistic versus live — confirm in Live Test before switching anything on.</p>
<div class="wrap"><table><thead><tr><th>Agent</th><th>Pair</th><th>Trades</th><th>Win</th><th>Net R</th><th>Avg R</th><th>PF</th>
<th>Max DD R</th><th>Without best</th><th>Out-of-sample R</th><th>Verdict</th><th>Data</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
</body></html>"""


# --------------------------------------------------------------------------- CLI
def main(argv=None):
    p = argparse.ArgumentParser(description='Quant Agent: backtest Live Test agents on MT5 history (simulated).')
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--strategy', help='strategy_id, e.g. LIVE_BBMA, LIVE_CONFLUENCE, CMS_SSR')
    g.add_argument('--live', action='store_true', help='every live-strategy agent (BBMA, Confluence, ORB) on its pairs')
    g.add_argument('--all', action='store_true', help='every default Live Test agent')
    g.add_argument('--registered', action='store_true',
                   help='the agents registered in Live Test now (their saved settings); filter with --strategies/--symbols')
    p.add_argument('--strategies', help='comma-separated strategy_id filter for --registered')
    p.add_argument('--variant', help='with --registered: only agents with this exact label, e.g. "S&R Zones · Bounce"')
    p.add_argument('--setup', help='BBMA setup: CSA_REENTRY, MOMENTUM_REENTRY or MHV_REVERSAL')
    p.add_argument('--symbol', default='XAUUSD')
    p.add_argument('--symbols', help='comma-separated filter for --live/--all')
    p.add_argument('--days', type=float, default=30)
    p.add_argument('--extra-spread-points', type=float, default=0.0, help='added to every quote (stress test)')
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--ticks', dest='ticks', action='store_const', const=True, default=None,
                      help='every agent on real MT5 ticks polled every 15 s (as Live Test). '
                           'Default: automatic, tick mode only for agents entering on M1/M5')
    mode.add_argument('--no-ticks', dest='ticks', action='store_const', const=False,
                      help='every agent on four quotes per M1 candle (the older, faster mode)')
    a = p.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors='replace')
    except Exception:
        pass
    cfg = json.loads((ROOT / 'config.json').read_text(encoding='utf-8-sig'))
    from dashboard_store import Store
    store = Store(ROOT / 'dashboard.sqlite3')
    if a.registered:
        jobs = registered_jobs(store, {s.strip() for s in a.strategies.split(',')} if a.strategies else None,
                               variant=a.variant)
    else:
        scope = 'live' if a.live else 'all' if a.all else 'one'
        jobs = jobs_for(scope, cfg, store, a.strategy, a.setup, a.symbol)
    if a.symbols:
        keep = {s.strip() for s in a.symbols.split(',')}
        jobs = [j for j in jobs if j[1] in keep]
    if not jobs:
        raise SystemExit('Nothing to backtest: no matching agent.')
    end = time.time()
    start = end - a.days * 86400
    import MetaTrader5 as mt5
    if not mt5.initialize(**({'path': cfg['terminal_path']} if cfg.get('terminal_path') else {})):
        raise SystemExit('Cannot connect to MT5.')
    try:
        how = {True: 'all on MT5 ticks every 15 s', False: 'all on M1 candles',
               None: 'M1/M5 agents on MT5 ticks every 15 s, the rest on M1 candles'}[a.ticks]
        print(f'Quant Agent: {len(jobs)} runs, {a.days:g} days ({how}). '
              'Read-only; no order is sent.', flush=True)
        from agent_management import planner      # promoted agents: dashboard break-even / trailing, as live
        results = run(jobs, start, end, cfg, mt5, a.extra_spread_points, log=lambda m: print(m, flush=True),
                      management=planner(store, cfg), ticks=a.ticks)
    finally:
        mt5.shutdown()
    for r in results:
        r['days'] = a.days                     # the requested history length (for the Period filter)
    paths = write_reports(results, ROOT / 'reports', start, end, a.extra_spread_points)
    if not a.extra_spread_points:          # stress tests are reports only; they never replace the grades
        save_results(store, results)
        print(f'Saved {len(results)} results for the Signal Agent.')
    print('Reports:', *[str(x) for x in paths], sep='\n  ')


if __name__ == '__main__':
    main()
