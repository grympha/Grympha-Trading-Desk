"""EMA_PULLBACK (EMA 9/34 buy-on-pullback, XAUUSD H4) paper agent: a real XAUUSD H4 setup as fixture, no MT5."""
import json
import unittest
from pathlib import Path

from market_data import Bar
from live_test_ema_pullback import EmaPullback, setup
from lt_testkit import q

H4 = 14400
BARS = [Bar(*b) for b in json.loads(Path(__file__).with_name('test_ema_pullback_fixture.json').read_text())]
CLOSE = BARS[-1].time + H4          # the signal candle (bullish engulfing) closes here


class Market:
    def __init__(self, bars):
        self.bars = bars

    def candles(self, symbol, tf, n, now=None):
        assert tf == 'H4'
        return [b for b in self.bars if b.time + H4 <= now][-n:]


def ev(agent, state, t, bid, bars=BARS):
    return agent.evaluate(t, q(bid, bid + 0.3, t), [], .01, state, market=Market(bars), symbol='XAUUSD')


def armed():
    """Agent that saw the candle before, then the signal candle close: buy stop resting."""
    a, st = EmaPullback(), {}
    ev(a, st, CLOSE - H4 + 5, 3790.0, BARS[:-1])
    ev(a, st, CLOSE + 5, 3790.0)
    return a, st


class EmaPullbackTest(unittest.TestCase):
    def test_setup_on_the_real_engulfing_candle(self):
        s = setup(BARS, EmaPullback().config)
        self.assertEqual((s['pattern'], s['trigger']), ('engulfing', 3797.77))
        self.assertAlmostEqual(s['sl'], 3625.584, places=2)
        self.assertIsNone(setup(BARS[:-1], EmaPullback().config))

    def test_buy_stop_fills_above_the_high_with_1_5R_target(self):
        a, st = armed()
        self.assertEqual(st['pending']['price'], 3797.78)
        self.assertIsNone(ev(a, st, CLOSE + 60, 3797.0))                  # ask 3797.3: not yet
        s = ev(a, st, CLOSE + 120, 3797.6)                                 # ask 3797.9 >= 3797.78
        self.assertEqual((s['side'], s['initial_sl']), ('BUY', 3625.58))
        self.assertAlmostEqual(s['initial_tp'], 3797.9 + 1.5 * (3797.9 - 3625.58), places=2)
        self.assertIsNone(st['pending'])

    def test_buy_stop_expires_after_three_candles(self):
        a, st = armed()
        self.assertIsNone(ev(a, st, CLOSE + 3 * H4 + 1, 3800.0))
        self.assertIsNone(st['pending'])

    def test_cancelled_when_stop_is_hit_before_the_fill(self):
        a, st = armed()
        self.assertIsNone(ev(a, st, CLOSE + 60, 3620.0))
        self.assertIsNone(st['pending'])

    def test_no_trade_on_first_look_or_a_late_candle(self):
        a, st = EmaPullback(), {}
        self.assertIsNone(ev(a, st, CLOSE + 5, 3790.0))                    # first look = warm-up
        self.assertNotIn('pending', st)
        a, st = EmaPullback(), {}
        ev(a, st, CLOSE - H4 + 5, 3790.0, BARS[:-1])
        ev(a, st, CLOSE + 3600, 3790.0)                                    # an hour late
        self.assertNotIn('pending', st)

    def test_registered_paused_on_xauusd(self):
        import tempfile
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 't.sqlite3'))
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'EMA_PULLBACK']
            self.assertEqual([(la.symbol, la.status) for la in got], [('XAUUSD', 'PAUSED')])
            self.assertEqual(got[0].agent.label(), 'EMA 9/34 pullback (H4 · buy · 1.5R)')


if __name__ == '__main__':
    unittest.main()
