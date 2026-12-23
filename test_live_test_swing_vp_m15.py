"""XAUUSD M15 version of the swing volume profile agent (paper): deterministic fixtures, no MT5."""
import tempfile
import unittest
from pathlib import Path

from dashboard_store import Store
from live_test import LiveTestEngine, build_agent, ensure_default_agents
from live_test_swing_vp import SwingVp, SwingVpM15
from lt_testkit import q
from market_data import Bar
from test_live_test_swing_vp import SHAPE, T0

M15, M1 = 900, 60
T1 = T0 + 86400                       # Tuesday 00:00 server; Monday traded flat at 2100
SETUP = [(2101, 2099, 2100, 2100)] * 96 + SHAPE
LEG = (T1 + 25 * M15, T1 + 30 * M15)
CLOSE = T1 + 34 * M15


class Market:
    """Monday far above, so the weekly VWAP is above price on Tuesday and the daily VWAP is not."""
    def __init__(self, today=2000.0):
        m1 = []
        for t in range(T0, T0 + len(SETUP) * M15, M1):
            if LEG[0] <= t < LEG[1]:
                lo, hi = (1990, 2030) if (t // M1) % 25 == 0 else (2007.9, 2008.1)
            else:
                mid = 2100.0 if t < T1 else today
                lo, hi = mid - 1, mid + 1
            m1.append(Bar(t, lo, hi, lo, hi))
        self.bars = {'M15': [Bar(T0 + i * M15, o, h, l, c) for i, (h, l, o, c) in enumerate(SETUP)], 'M1': m1}

    def candles(self, symbol, tf, n, now=None):
        d = M15 if tf == 'M15' else M1
        return [b for b in self.bars[tf] if b.time + d <= now][-n:]


def ev(market, now, agent=None, state=None):
    return (agent or SwingVpM15()).evaluate(now, q(2014.0, 2014.2, now), [], .01, {} if state is None else state,
                                            market=market, symbol='XAUUSD')


class M15Rules(unittest.TestCase):
    def test_buys_on_the_daily_vwap_side(self):
        sig = ev(Market(), CLOSE + 10)
        self.assertEqual((sig['side'], sig['timeframe']), ('BUY', 'M15'))
        self.assertTrue(2007 < sig['extra']['target_level'] < 2009)
        self.assertTrue(1987 < sig['initial_sl'] < 1990)
        self.assertAlmostEqual(sig['initial_tp'], 2014.2 + 2 * (2014.2 - sig['initial_sl']), delta=.02)

    def test_daily_vwap_above_blocks_the_buy(self):
        self.assertIsNone(ev(Market(today=2030.0), CLOSE + 10))

    def test_one_look_per_candle_and_not_late(self):
        m, agent, state = Market(), SwingVpM15(), {}
        self.assertIsNotNone(ev(m, CLOSE + 10, agent, state))
        self.assertIsNone(ev(m, CLOSE + 25, agent, state))
        self.assertIsNone(ev(m, CLOSE + 400))

    def test_the_running_h4_agent_keeps_its_identity(self):
        self.assertEqual(SwingVp().config_id, '295a7d110caa')
        self.assertEqual((SwingVp().timeframe, SwingVp().strategy_id), ('H4', 'XAU_SWING_VP_H4'))

    def test_registered_paused_on_xauusd(self):
        self.assertIsInstance(build_agent('XAU_SWING_VP_M15', {}), SwingVpM15)
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 'x.sqlite3'), None)
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'XAU_SWING_VP_M15']
            self.assertEqual([(la.base_symbol, la.status) for la in got], [('XAUUSD', 'PAUSED')])


if __name__ == '__main__':
    unittest.main()
