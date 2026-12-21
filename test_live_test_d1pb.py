"""XAU_D1PB_TRAIL (user SOP XAU_H4_D1PB_TRAIL_V1) paper agent: a real XAUUSD short setup as fixture, no MT5."""
import json
import unittest
from pathlib import Path

from market_data import Bar
from live_test_d1pb import D1PullbackTrail, setup
from lt_testkit import q

H4, D1 = 14400, 86400
FIX = json.loads(Path(__file__).with_name('test_d1pb_fixture.json').read_text())
SRV = 7200                                   # fixture = raw MT5 server times (Dec, UTC+2); the bot's candles are UTC
ALL_H4 = [Bar(b[0] - SRV, *b[1:]) for b in FIX['h4']]
D1_BARS = [Bar(b[0] - SRV, *b[1:]) for b in FIX['d1']]
SIG = 399                                    # index of the signal candle; 12 more candles follow it
OPEN = ALL_H4[SIG].time + H4                 # entry candle opens Wed 16 Dec 2026 20:00 server = 18:00 UTC


class Market:
    def candles(self, symbol, tf, n, now=None):
        src, sec = (ALL_H4, H4) if tf == 'H4' else (D1_BARS, D1)
        return [b for b in src if b.time + sec <= now][-n:]


def ev(agent, state, t, bid, spread=0.3):
    return agent.evaluate(t, q(bid, bid + spread, t), [], .01, state, market=Market(), symbol='XAUUSD')


def armed_signal(agent=None, spread=0.3):
    a, st = agent or D1PullbackTrail(), {}
    ev(a, st, OPEN - H4 + 5, 4300.0)          # saw the candle before (warm-up)
    return a, ev(a, st, OPEN + 5, 4300.0, spread)


class D1PullbackTrailTest(unittest.TestCase):
    def test_setup_is_a_short_on_the_real_candle(self):
        d, atr = setup(ALL_H4[:SIG + 1], [b for b in D1_BARS if b.time + D1 <= OPEN], D1PullbackTrail().config)
        self.assertEqual(d, -1)
        self.assertAlmostEqual(atr, 37.9568, places=3)

    def test_sell_at_bid_with_2_atr_stop_and_no_target(self):
        _, s = armed_signal()
        self.assertEqual((s['side'], s['initial_tp'], s['trigger_price']), ('SELL', None, 4300.0))
        self.assertAlmostEqual(s['initial_sl'], 4300.0 + 2 * 37.9568, places=1)
        self.assertEqual(s['extra']['entry_bar'], OPEN)

    def test_guards_spread_and_server_hour(self):
        self.assertIsNone(armed_signal(spread=8.0)[1])                          # 8 > 10% of 75.9
        self.assertIsNone(armed_signal(D1PullbackTrail({'skip_hours': [20]}))[1])      # 20:00 server, not UTC
        self.assertIsNotNone(armed_signal(D1PullbackTrail({'skip_hours': [18]}))[1])

    def test_chandelier_only_tightens(self):
        a, s = armed_signal()
        pos = dict(side='SELL', entry_price=4300.0, stop=s['initial_sl'], entry_bar=OPEN)
        stops = []
        for k in range(1, 13):
            a.manage_position(pos, Market(), 'XAUUSD', OPEN + k * H4 + 5)
            stops.append(pos['stop'])
        self.assertTrue(all(b <= x for x, b in zip(stops, stops[1:])))        # never widened
        self.assertLessEqual(stops[-1], s['initial_sl'])
        low = min(b.low for b in ALL_H4[SIG + 1:])
        self.assertGreaterEqual(stops[-1], min(4300.0, low))                   # trails above the trough

    def test_max_hold_closes_at_market(self):
        a = D1PullbackTrail({'max_hold_bars': 5})
        pos = dict(side='SELL', entry_price=4300.0, stop=4400.0, entry_bar=OPEN)
        a.manage_position(pos, Market(), 'XAUUSD', OPEN + 4 * H4 + 5)
        self.assertNotIn('entry_candle_end', pos)
        a.manage_position(pos, Market(), 'XAUUSD', OPEN + 5 * H4 + 5)
        self.assertEqual(pos['entry_candle_end'], OPEN + 5 * H4 + 5)

    def test_registered_paused_and_held_over_the_weekend(self):
        import tempfile
        import weekend_close
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        self.assertTrue(weekend_close.strategy_exempt('XAU_D1PB_TRAIL', {}))
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 't.sqlite3'))
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'XAU_D1PB_TRAIL']
            self.assertEqual([(la.symbol, la.status) for la in got], [('XAUUSD', 'PAUSED')])

    def test_engine_calls_the_trail_before_exit_checks(self):
        from live_test import LiveTestEngine
        calls = []

        class Agent:
            def manage_position(self, pos, market, symbol, now):
                calls.append(now)
                pos['stop'] = 4350.0

        class La:
            agent = Agent()
            open_positions = [dict(side='SELL', stop=4400.0)]

        eng = LiveTestEngine.__new__(LiveTestEngine)
        seen = []
        import live_test
        orig = live_test.Simulator.monitor
        live_test.Simulator.monitor = staticmethod(lambda pos, *a, **k: (seen.append(pos['stop']) or pos, True))
        eng._save_position = lambda pos: None
        try:
            eng._monitor_positions(La(), object(), 'XAUUSD', None, 123.0, 60)
        finally:
            live_test.Simulator.monitor = orig
        self.assertEqual((calls, seen), ([123.0], [4350.0]))


if __name__ == '__main__':
    unittest.main()
