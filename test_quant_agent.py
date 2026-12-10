"""Quant Agent: no-lookahead replay, identical results to the Live Test engine, statistics."""
import json
import math
import tempfile
import unittest
from pathlib import Path

import quant_agent as qa
from dashboard_store import Store
from live_test import LiveTestEngine, VALID, config_id

T0 = 1_795_000_020 - (1_795_000_020 % 3600)        # an hour boundary on a weekday


def m1_bars(n, start=T0, base=100.0, step=0.01, spread=2):
    out, p = [], base
    for i in range(n):
        o = p
        c = p + (step if (i // 30) % 2 == 0 else -step)      # 30 min up, 30 min down
        out.append((start + i * 60, o, max(o, c) + 0.005, min(o, c) - 0.005, c, spread))
        p = c
    return out


def aggregate(m1, seconds):
    out, bucket = [], None
    for t, o, h, l, c, s in m1:
        k = t - t % seconds
        if bucket and bucket[0] == k:
            bucket = (k, bucket[1], max(bucket[2], h), min(bucket[3], l), c, s)
            out[-1] = bucket
        else:
            bucket = (k, o, h, l, c, s)
            out.append(bucket)
    return out


def market(n=600):
    m1 = m1_bars(n)
    bars = {'M1': m1, 'M5': aggregate(m1, 300), 'M15': aggregate(m1, 900), 'H1': aggregate(m1, 3600)}
    return qa.HistoricalMarket('TESTPAIR', bars, point=0.001, digits=3)


class EveryTenMinutes:
    """Minimal deterministic agent: BUY on each new closed M5 candle whose minute is a multiple of
    10, SL 0.05 below, TP 0.05 above. Uses the same contract as the real agents."""
    strategy_id, version, needs_market, timeframe = 'TEST_AGENT', 'test@1', False, 'M5'

    def __init__(self):
        self.config = dict(max_gap_seconds=120, max_positions=1)
        self.config_id = config_id(self.config)

    def label(self):
        return 'Test agent'

    def evaluate(self, now, quote, candles, point, state):
        if not candles or state.get('last') == candles[-1].time:
            return None
        state['last'] = candles[-1].time
        if (candles[-1].time // 60) % 10:
            return None
        return dict(side='BUY', signal_reason='test', signal_time=now, trigger_price=quote.ask,
                    initial_sl=round(quote.ask - 0.05, 3), initial_tp=round(quote.ask + 0.05, 3),
                    session='t', timeframe='M5', entry_candle_end=None, config_snapshot={})


class NoLookahead(unittest.TestCase):
    def test_only_closed_candles_are_served(self):
        m = market()
        now = T0 + 7 * 60 + 30                                  # inside the 7th minute
        m5 = m.candles('TESTPAIR', 'M5', 10, now=now)
        self.assertEqual(m5[-1].time, T0)                      # 00:05 candle is still open
        m1 = m.candles('TESTPAIR', 'M1', 3, now=now)
        self.assertEqual(m1[-1].time, T0 + 6 * 60)             # the 07 candle has not closed

    def test_candle_lists_are_copies(self):
        m = market()
        a = m.candles('TESTPAIR', 'M1', 5, now=T0 + 600)
        a.clear()
        self.assertEqual(len(m.candles('TESTPAIR', 'M1', 5, now=T0 + 600)), 5)


class Samples(unittest.TestCase):
    def test_up_candle_visits_low_before_high_and_adds_spread(self):
        s = qa.m1_samples((T0, 1.0, 1.5, 0.5, 1.2, 3), point=0.01, extra=0.0)
        self.assertEqual([round(b, 3) for _, b, _ in s], [1.0, 0.5, 1.5, 1.2])
        self.assertAlmostEqual(s[0][2] - s[0][1], 0.03)
        self.assertTrue(all(T0 < t < T0 + 60 for t, _, _ in s))

    def test_down_candle_visits_high_first(self):
        s = qa.m1_samples((T0, 1.2, 1.5, 0.5, 1.0, 0), point=0.01, extra=0.02)
        self.assertEqual([round(b, 3) for _, b, _ in s], [1.2, 1.5, 0.5, 1.0])
        self.assertAlmostEqual(s[0][2] - s[0][1], 0.02)


class SameAsLiveTestEngine(unittest.TestCase):
    def test_replay_gives_identical_trades_to_the_live_engine(self):
        start, end = T0 + 600, T0 + 330 * 60
        replay_trades, _ = qa.ReplayEngine().replay(EveryTenMinutes(), market(), start, end)

        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        eng = LiveTestEngine(Store(Path(tmp.name) / 'db.sqlite3'))
        eng.register(EveryTenMinutes(), 'TESTPAIR', 'RUNNING')
        m = market()
        import bisect
        i0, i1 = bisect.bisect_left(m.times['M1'], start), bisect.bisect_left(m.times['M1'], end)
        for k in range(i0, i1):
            for t, bid, ask in qa.m1_samples(m.bars['M1'][k], m.point, m.extra):
                m.set_quote(bid, ask, t)
                eng.run(m, now=t)
        live_trades = sorted(eng.trades(), key=lambda t: t['entry_time'])

        key = lambda t: (t['entry_time'], t['entry_price'], t['exit_time'], t['exit_price'], t['exit_reason'],
                         round(t['pnl_r'], 9), t['data_quality_status'])
        self.assertGreater(len(replay_trades), 10)
        self.assertEqual([key(t) for t in replay_trades], [key(t) for t in live_trades])


def ticks_from(m1, every=5, spread=0.002):
    """Synthetic ticks: every `every` s, straight from each M1 candle's open to its close."""
    out = []
    for t, o, h, l, c, _ in m1:
        for k in range(0, 60, every):
            p = round(o + (c - o) * k / 60, 6)
            out.append((t + k + 0.5, p, round(p + spread, 6)))
    return out


class OnceAt:
    """BUY once at the first poll at/after `at`, with the given stop / target distance."""
    strategy_id, version, needs_market, timeframe = 'TEST_ONCE', 'once@1', False, 'M1'

    def __init__(self, at, sl, tp):
        self.at, self.sl, self.tp = at, sl, tp
        self.config = dict(max_gap_seconds=120, max_positions=1, at=at, sl=sl, tp=tp)
        self.config_id = config_id(self.config)
        self.calls = []

    def label(self):
        return 'Once'

    def evaluate(self, now, quote, candles, point, state):
        self.calls.append(now)
        if now < self.at or state.get('done'):
            return None
        state['done'] = True
        return dict(side='BUY', signal_reason='t', signal_time=now, trigger_price=quote.ask,
                    initial_sl=round(quote.ask - self.sl, 3), initial_tp=round(quote.ask + self.tp, 3),
                    session='t', timeframe='M1', entry_candle_end=None, config_snapshot={})


class TickMode(unittest.TestCase):
    """Quant tick mode: real ticks polled every 15 s, the Live Test cycle."""
    def test_same_trades_as_the_live_engine_polling_the_same_ticks(self):
        m1 = m1_bars(400)
        ticks = ticks_from(m1)
        start, end = T0 + 600, T0 + 330 * 60
        parts = [ticks[i:i + 700] for i in range(0, len(ticks), 700)]         # chunk borders anywhere
        out = qa.ReplayEngine().replay_ticks([EveryTenMinutes()], market(), iter(parts), start, end)
        (replay_trades, _), = out.values()

        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        eng = LiveTestEngine(Store(Path(tmp.name) / 'db.sqlite3'))
        eng.register(EveryTenMinutes(), 'TESTPAIR', 'RUNNING')
        m = market()
        m.tick_feed, m.recent = True, ticks          # the live feed also serves every tick between cycles
        times = [x[0] for x in ticks]
        import bisect
        t = start
        while t < end:
            _, bid, ask = ticks[bisect.bisect_right(times, t) - 1]
            m.set_quote(bid, ask, ticks[bisect.bisect_right(times, t) - 1][0])
            eng.run(m, now=t)
            t += 15
        live = sorted(eng.trades(), key=lambda t: t['entry_time'])
        key = lambda t: (t['entry_time'], t['entry_price'], t['exit_time'], t['exit_price'], t['exit_reason'])
        self.assertGreater(len(replay_trades), 10)
        self.assertEqual([key(t) for t in replay_trades], [key(t) for t in live])

    def test_ticks_decide_which_of_stop_and_target_comes_first(self):
        # one UP M1 candle 100.00 -> 100.05 whose real path goes UP first (target) and only then
        # dips to the low (stop). The M1 mode assumes low-first on an up candle and stops out.
        t1 = T0 + 1200
        m1 = [b for b in m1_bars(30) if b[0] < t1] + [(t1, 100.0, 100.1, 99.9, 100.05, 0)]
        m1 += [(t1 + 60 * (i + 1), 100.05, 100.06, 100.04, 100.05, 0) for i in range(5)]
        bars = {'M1': m1}
        mk = lambda: qa.HistoricalMarket('TESTPAIR', bars, point=0.001, digits=3)
        ticks = [(t1 + 1, 100.0, 100.0), (t1 + 20, 100.1, 100.1), (t1 + 40, 99.9, 99.9),
                 (t1 + 59, 100.05, 100.05)] + [(t1 + 60 * (i + 1) + 1, 100.05, 100.05) for i in range(5)]
        agent = lambda: OnceAt(t1, sl=0.05, tp=0.05)
        (tick_trades, _), = qa.ReplayEngine().replay_ticks([agent()], mk(), [ticks], t1, t1 + 300, step=5).values()
        (m1_trades, _), = qa.ReplayEngine().replay_many([agent()], mk(), t1, t1 + 300).values()
        self.assertEqual(tick_trades[0]['exit_reason'], 'TP')
        self.assertEqual(m1_trades[0]['exit_reason'], 'SL')

    def flat_then(self, t1, extra, upto=600):
        base = [(t1 + k, 100.0, 100.0) for k in range(0, upto, 3)]
        return sorted([x for x in base if all(abs(x[0] - e[0]) > 1 for e in extra)] + extra)

    def flat_market(self, t1):
        m1 = [b for b in m1_bars(30) if b[0] < t1] + [(t1 + 60 * i, 100.0, 100.0, 100.0, 100.0, 0) for i in range(12)]
        return qa.HistoricalMarket('TESTPAIR', {'M1': m1}, point=0.001, digits=3)

    def test_tick_replay_closes_on_stop_between_polls(self):
        t1 = T0 + 1200
        ticks = self.flat_then(t1, [(t1 + 20, 99.94, 99.94)])
        (trades, _), = qa.ReplayEngine().replay_ticks([OnceAt(t1, sl=0.05, tp=1)], self.flat_market(t1),
                                                      [ticks], t1, t1 + 120).values()
        self.assertEqual((trades[0]['exit_reason'], trades[0]['exit_time'], trades[0]['exit_price']),
                         ('SL', t1 + 20, 99.95))
        self.assertEqual(trades[0]['exit_check'], 'tick')

    def test_poll_phase_results_agree(self):
        t1 = T0 + 1200
        ticks = self.flat_then(t1, [(t1 + 52, 99.94, 99.94)])
        exits = set()
        for phase in (0, 5, 10):
            (trades, _), = qa.ReplayEngine().replay_ticks([OnceAt(t1, sl=0.05, tp=1)], self.flat_market(t1),
                                                          [ticks], t1 + phase, t1 + 200).values()
            exits.add((trades[0]['exit_time'], trades[0]['exit_price']))
        self.assertEqual(exits, {(t1 + 52, 99.95)})

    def test_ticks_accumulate_across_skipped_polls(self):
        t1 = T0 + 1200
        ticks = [x for x in self.flat_then(t1, [(t1 + 110, 99.94, 99.94)]) if not (t1 + 20 < x[0] < t1 + 110)]
        (trades, _), = qa.ReplayEngine().replay_ticks([OnceAt(t1, sl=0.05, tp=1)], self.flat_market(t1),
                                                      [ticks], t1, t1 + 200).values()
        self.assertEqual((trades[0]['exit_time'], trades[0]['exit_price']), (t1 + 110, 99.95))

    def test_m1_replay_trades_untagged(self):
        (trades, _), = qa.ReplayEngine().replay_many([EveryTenMinutes()], market(), T0 + 600, T0 + 330 * 60).values()
        self.assertTrue(trades)
        self.assertFalse([t for t in trades if 'exit_check' in t])

    def test_no_poll_while_the_last_tick_is_over_60_seconds_old(self):
        m1 = m1_bars(200)
        ticks = [x for x in ticks_from(m1) if not (T0 + 3600 <= x[0] < T0 + 7200)]   # an hour without ticks
        a = OnceAt(10 ** 12, 1, 1)
        qa.ReplayEngine().replay_ticks([a], market(), [ticks], T0 + 600, T0 + 3 * 3600)
        self.assertFalse([t for t in a.calls if T0 + 3660 < t < T0 + 7200])
        self.assertTrue([t for t in a.calls if t >= T0 + 7200])
        self.assertTrue(all((t - T0) % 15 == 0 for t in a.calls))

    def test_auto_mode_uses_ticks_for_m1_m5_agents_only(self):
        fast, slow = EveryTenMinutes(), EveryTenMinutes()
        slow.timeframe = 'M15'
        self.assertTrue(qa.uses_ticks(fast))                      # M5 entry
        self.assertFalse(qa.uses_ticks(slow))
        self.assertTrue(qa.uses_ticks(slow, True))
        self.assertFalse(qa.uses_ticks(fast, False))

    def test_report_says_which_data_each_row_used(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        s = qa.summarise([])
        row = lambda mode: dict(strategy_id='X', setup='', symbol='XAUUSD', label='X', config_id='c', stats=s,
                                verdict='TOO FEW TRADES', trades=[], mode=mode)
        text = qa.write_reports([row('ticks'), row('m1')], Path(tmp.name), T0, T0 + 86400, 0.0)[1].read_text(encoding='utf-8')
        self.assertIn('real MT5 ticks polled every 15 s', text)
        self.assertIn('<td>Ticks</td>', text)
        self.assertIn('<td>M1</td>', text)


class Statistics(unittest.TestCase):
    def trades(self, rs):
        return [dict(entry_time=T0 + i * 3600, pnl_r=r, data_quality_status=VALID) for i, r in enumerate(rs)]

    def test_summary(self):
        s = qa.summarise(self.trades([1, -1, 2, -1, -1, 3]) + [dict(entry_time=T0, pnl_r=5, data_quality_status='DATA_GAP')])
        self.assertEqual((s['trades'], s['net_r'], s['excluded']), (6, 3, 1))
        self.assertAlmostEqual(s['win_rate'], 0.5)
        self.assertAlmostEqual(s['profit_factor'], 6 / 3)
        self.assertEqual(s['max_dd_r'], -2)                     # +2 peak after trade 3, then -1 -1
        self.assertEqual(s['net_r_without_best'], 0)
        self.assertEqual((s['in_sample']['trades'], s['out_of_sample']['trades']), (4, 2))

    def test_verdicts(self):
        self.assertEqual(qa.verdict(qa.summarise(self.trades([1] * 5))), 'TOO FEW TRADES')
        self.assertTrue(qa.verdict(qa.summarise(self.trades([1, -0.5] * 20))).startswith('EDGE'))
        self.assertTrue(qa.verdict(qa.summarise(self.trades([-1, 0.3] * 20))).startswith('LOSING'))
        # one giant winner carrying an otherwise losing record is not an edge
        self.assertEqual(qa.verdict(qa.summarise(self.trades([-1] * 39 + [80]))), 'NO CLEAR EDGE')

    def test_no_losses_gives_infinite_profit_factor(self):
        self.assertTrue(math.isinf(qa.summarise(self.trades([1, 2]))['profit_factor']))


class Reports(unittest.TestCase):
    def test_reports_are_written(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        trades, _ = qa.ReplayEngine().replay(EveryTenMinutes(), market(), T0 + 600, T0 + 500 * 60)
        s = qa.summarise(trades)
        row = dict(strategy_id='TEST_AGENT', label='Test <agent>', symbol='TESTPAIR', config_id='x', setup='',
                   start=T0, end=T0 + 1, open_at_end=0, stats=s, verdict=qa.verdict(s), seconds=0.1, trades=trades)
        csv_path, html_path, trades_path = qa.write_reports([row], Path(tmp.name), T0, T0 + 86400, 0)
        self.assertIn('TEST_AGENT', csv_path.read_text(encoding='utf-8'))
        self.assertIn('Test &lt;agent&gt;', html_path.read_text(encoding='utf-8'))    # escaped
        self.assertGreater(len(trades_path.read_text(encoding='utf-8').splitlines()), 10)


class DashboardView(unittest.TestCase):
    def test_backtests_sit_beside_the_live_test_record(self):
        import json
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'db.sqlite3')
        LiveTestEngine(store)                                   # creates the Live Test tables
        self.assertEqual(qa.report_view(store)['status'], 'WAITING')
        stats = lambda rs: qa.summarise([dict(entry_time=T0 + i, pnl_r=r, data_quality_status=VALID) for i, r in enumerate(rs)])
        win, lose = stats([1.0, 1.0, 1.0, 1.0, -1.0] * 10), stats([-1.0] * 40)
        qa.save_results(store, [dict(strategy_id='TEST_AGENT', symbol='EURUSD', config_id='a', start=T0, end=T0 + 9,
                                     stats=win, verdict=qa.verdict(win)),
                                dict(strategy_id='TEST_AGENT', symbol='GONE', config_id='b', start=T0 - 5, end=T0 + 9,
                                     stats=lose, verdict=qa.verdict(lose))], now=T0 + 100)
        with store.connect() as db:
            db.execute('INSERT INTO live_test_agents VALUES (?,?,?,?,?,?,?,?)',
                       ('TEST_AGENT|EURUSD|a', 'TEST_AGENT', 'EURUSD', 'a', '{}', 'RUNNING', '{}', T0))
            for i, r in enumerate((2.0, -1.0, -1.0)):
                db.execute('INSERT INTO live_test_trades VALUES (?,?,?,?)', (f't{i}', 'TEST_AGENT|EURUSD|a', T0 + i,
                           json.dumps(dict(entry_time=T0 + i, pnl_r=r, data_quality_status=VALID))))
        v = qa.report_view(store)
        json.dumps(v, allow_nan=False)                           # what the dashboard serves
        self.assertEqual([r['symbol'] for r in v['rows']], ['EURUSD', 'GONE'])     # best net R first
        live, gone = v['rows']
        self.assertEqual((live['agent_status'], live['forward']['trades'], live['forward']['net_r']), ('RUNNING', 3, 0.0))
        self.assertEqual((gone['agent_status'], gone['forward']), ('REMOVED', None))
        self.assertEqual(v['verdicts'], {'EDGE (keep testing live)': 1, 'LOSING (switch off)': 1})
        self.assertEqual((v['window_start'], v['last_run_epoch']), (T0 - 5, T0 + 100))

    def test_each_history_length_is_kept_for_the_period_filter(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'db.sqlite3')
        LiveTestEngine(store)
        stats = lambda rs: qa.summarise([dict(entry_time=T0 + i, pnl_r=r, data_quality_status=VALID) for i, r in enumerate(rs)])
        win, lose = stats([1.0, -1.0, 1.0] * 15), stats([-1.0] * 40)
        row = lambda st, days, start: dict(strategy_id='TEST_AGENT', symbol='EURUSD', config_id='a', start=start,
                                           end=T0, stats=st, verdict=qa.verdict(st), days=days)
        qa.save_results(store, [row(win, 90, T0 - 90 * 86400)], now=T0 + 1)
        qa.save_results(store, [row(lose, 30, T0 - 30 * 86400)], now=T0 + 2)        # a 30-day run later
        v = qa.report_view(store)
        by_days = {r['days']: r for r in v['rows']}
        self.assertEqual(v['periods'], [30, 90])
        self.assertEqual((by_days[90]['backtest']['net_r'], by_days[30]['backtest']['net_r']), (win['net_r'], lose['net_r']))
        self.assertEqual((by_days[30]['latest'], by_days[90]['latest']), (True, False))   # newest = what grades use
        self.assertEqual(qa.load_results(store)['TEST_AGENT|EURUSD|a']['net_r'], lose['net_r'])
        qa.save_results(store, [row(win, 30, T0 - 30 * 86400)], now=T0 + 3)         # a new 30-day run replaces it
        self.assertEqual(len(qa.report_view(store)['rows']), 2)

    def test_results_saved_before_periods_existed_are_filed_by_length(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'db.sqlite3')
        LiveTestEngine(store)
        st = qa.summarise([dict(entry_time=T0, pnl_r=1.0, data_quality_status=VALID)])
        with store.connect() as db:
            db.execute(qa.RESULTS_SCHEMA)
            db.execute('INSERT INTO quant_results VALUES (?,?,?,?,?,?,?,?,?,?)',
                       ('TEST_AGENT|EURUSD|a', 'TEST_AGENT', 'EURUSD', 'a', '', T0 - 14 * 86400 + 600, T0, T0, 'TOO FEW TRADES',
                        json.dumps(qa.compact(st))))
        [r] = qa.report_view(store)['rows']
        self.assertEqual((r['days'], r['latest']), (14, True))


if __name__ == '__main__':
    unittest.main()
