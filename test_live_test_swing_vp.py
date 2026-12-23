"""XAUUSD H4 VWAP + swing-leg volume profile, pullback to POC (paper agent): deterministic fixtures, no MT5."""
import unittest

from market_data import Bar
from live_test_swing_vp import SwingVp
from lt_testkit import q

H4, M1 = 14400, 60
T0 = 1768168800        # Mon 12 Jan 2026 00:00 server (UTC+2) as a bot epoch (server - 2 h)
# (high, low, open, close) per H4 bar: flat, swing low at 25, leg up to the swing high at 29, pullback to POC at 33.
SHAPE = [(2002, 1998, 2000, 2000)] * 25 + [
    (2000, 1990, 1999, 1995), (2005, 1995, 1995, 2004), (2010, 2000, 2004, 2009), (2015, 2005, 2009, 2014),
    (2030, 2012, 2014, 2028), (2025, 2015, 2027, 2018), (2022, 2012, 2018, 2015), (2020, 2010, 2015, 2012),
    (2015, 2006, 2009, 2014)]
LEG = (T0 + 25 * H4, T0 + 30 * H4)


def m1_bars(outside=2000.0):
    bars = []
    for t in range(T0, T0 + len(SHAPE) * H4, M1):
        if LEG[0] <= t < LEG[1]:
            lo, hi = (1990, 2030) if (t // M1) % 50 == 0 else (2007.9, 2008.1)
        else:
            lo, hi = outside - 1, outside + 1
        bars.append(Bar(t, lo, hi, lo, hi))
    return bars


class Market:
    def __init__(self, m1):
        self.bars = {'H4': [Bar(T0 + i * H4, o, h, l, c) for i, (h, l, o, c) in enumerate(SHAPE)], 'M1': m1}

    def candles(self, symbol, tf, n, now=None):
        d = H4 if tf == 'H4' else M1
        return [b for b in self.bars[tf] if b.time + d <= now][-n:]


def ev(market, now, agent=None, state=None):
    agent = agent or SwingVp()
    state = {} if state is None else state
    return agent.evaluate(now, q(2014.0, 2014.2, now), market.candles('XAUUSD', 'H4', 50, now=now), .01, state,
                          market=market, symbol='XAUUSD'), state


class Rules(unittest.TestCase):
    CLOSE = T0 + 34 * H4      # bar 33 has just closed

    def test_buy_at_poc_reaction_above_vwap(self):
        sig, _ = ev(Market(m1_bars()), self.CLOSE + 30)
        self.assertEqual(sig['side'], 'BUY')
        self.assertTrue(2007 < sig['extra']['target_level'] < 2009)          # the POC
        self.assertTrue(1987 < sig['initial_sl'] < 1990)                       # swing low - 0.1 ATR
        risk = 2014.2 - sig['initial_sl']
        self.assertAlmostEqual(sig['initial_tp'], 2014.2 + 2 * risk, delta=0.02)

    def test_vwap_above_blocks_the_buy(self):
        sig, _ = ev(Market(m1_bars(outside=2030.0)), self.CLOSE + 30)
        self.assertIsNone(sig)

    def test_one_look_per_closed_candle_and_not_late(self):
        m, agent = Market(m1_bars()), SwingVp()
        sig, state = ev(m, self.CLOSE + 30, agent)
        self.assertIsNotNone(sig)
        self.assertIsNone(ev(m, self.CLOSE + 60, agent, state)[0])
        self.assertIsNone(ev(m, self.CLOSE + 3600, SwingVp())[0])             # bot started an hour late

    def test_no_signal_before_the_pullback(self):
        self.assertIsNone(ev(Market(m1_bars()), T0 + 33 * H4 + 30)[0])

    def test_registered_paused_on_xauusd(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 'x.sqlite3'), None)
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'XAU_SWING_VP_H4']
            self.assertEqual([(la.base_symbol, la.status) for la in got], [('XAUUSD', 'PAUSED')])


if __name__ == '__main__':
    unittest.main()


class Weekend(unittest.TestCase):
    def test_holds_over_the_weekend_like_b6(self):
        import weekend_close as wc
        fri_late = 1768521600 + 21 * 3600            # Fri 16 Jan 2026 21:00 server wall time
        self.assertFalse(wc.closing_time('XAUUSD', fri_late, {'weekend_close': {'enabled': True}}, 'XAU_SWING_VP_H4'))
        self.assertTrue(wc.closing_time('XAUUSD', fri_late, {'weekend_close': {'enabled': True}}, 'LIVE_ORB'))
