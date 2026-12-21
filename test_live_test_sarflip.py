"""XAU_SARFLIP (user SOP XAU_M15_SARFLIP_V1) paper agent: a real XAUUSD M15 long setup as fixture, no MT5."""
import json
import unittest
from pathlib import Path

from market_data import Bar
from live_test_sarflip import SarFlip, psar, setup
from lt_testkit import q

M15 = 900
ALL = [Bar(*b) for b in json.loads(Path(__file__).with_name('test_sarflip_fixture.json').read_text())]
SIG = 1499                                   # signal candle; 20 more candles follow it
OPEN = ALL[SIG].time + M15


class Market:
    def candles(self, symbol, tf, n, now=None):
        return [b for b in ALL if b.time + M15 <= now][-n:]


def armed_signal(agent=None):
    a, st = agent or SarFlip(), {}
    a.evaluate(OPEN - M15 + 5, q(3660.0, 3660.3, OPEN - M15 + 5), [], .01, st, market=Market(), symbol='XAUUSD')
    t = OPEN + 5
    return a, a.evaluate(t, q(3660.0, 3660.3, t), [], .01, st, market=Market(), symbol='XAUUSD')


class SarFlipTest(unittest.TestCase):
    def test_setup_is_a_long_on_the_real_candle(self):
        d, sl, dot = setup(ALL[:SIG + 1], SarFlip().config)
        self.assertEqual(d, 1)
        self.assertAlmostEqual(sl, 3658.012, places=2)
        self.assertAlmostEqual(dot, 3652.69, places=2)

    def test_buy_at_ask_stop_below_sma20_no_target(self):
        _, s = armed_signal()
        self.assertEqual((s['side'], s['initial_tp'], s['trigger_price']), ('BUY', None, 3660.3))
        self.assertAlmostEqual(s['initial_sl'], 3658.01, places=2)

    def test_no_entry_without_positive_risk(self):
        a, st = SarFlip(), {}
        a.evaluate(OPEN - M15 + 5, q(3650.0, 3650.3, OPEN - M15 + 5), [], .01, st, market=Market(), symbol='XAUUSD')
        self.assertIsNone(a.evaluate(OPEN + 5, q(3650.0, 3650.3, OPEN + 5), [], .01, st, market=Market(),
                                     symbol='XAUUSD'))

    def test_trail_follows_sar_and_closes_on_opposite_flip(self):
        a, s = armed_signal()
        pos = dict(side='BUY', entry_price=3660.3, stop=s['initial_sl'], entry_bar=OPEN,
                   sar_dot=s['extra']['sar_dot'])
        tr, nxt = psar(ALL)
        flip = next(k for k in range(SIG + 1, len(ALL)) if tr[k] != 1)
        stops = []
        for k in range(SIG + 1, flip):
            a.manage_position(pos, Market(), 'XAUUSD', ALL[k].time + M15 + 5)
            stops.append(pos['stop'])
            self.assertNotIn('entry_candle_end', pos)
        self.assertTrue(all(b >= x for x, b in zip(stops, stops[1:])))        # never widened
        self.assertAlmostEqual(stops[-1], max(s['initial_sl'], max(nxt[SIG:flip])), places=2)
        t = ALL[flip].time + M15 + 5
        a.manage_position(pos, Market(), 'XAUUSD', t)
        self.assertEqual(pos['entry_candle_end'], t)                           # closes at market

    def test_registered_paused(self):
        import tempfile
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 't.sqlite3'))
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'XAU_SARFLIP']
            self.assertEqual([(la.symbol, la.status) for la in got], [('XAUUSD', 'PAUSED')])


if __name__ == '__main__':
    unittest.main()
