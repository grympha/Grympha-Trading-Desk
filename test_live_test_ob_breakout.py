"""Deterministic rule tests for the OB Breakout H4/M30 limit Live Test agent. Proves rules, not profit."""
from __future__ import annotations
import calendar
import unittest

from market_data import Bar, Quote
from live_test_ob_breakout import ObBreakoutM30, fractals, h4_bias
from live_test_trend_pullback import wilder_atr

POINT, DIGITS = 0.01, 2
BOS_OPEN = calendar.timegm((2026, 12, 2, 7, 30, 0))      # 09:30 server (GMT+2); closes 10:00 server
BOS_CLOSE = BOS_OPEN + 1800


def q(bid, ask, t):
    return Quote('XAUUSD', bid, ask, t, 0.0, POINT, DIGITS)


class FakeMarket:
    def __init__(self, tf_bars):
        self.tf_bars = tf_bars

    def candles(self, symbol, tf, count, now=None):
        dur = {'M5': 300, 'M30': 1800, 'H4': 14400}[tf]
        bars = [b for b in self.tf_bars.get(tf, []) if now is None or b.time + dur <= now]
        return bars[-count:]


def m30_buy(spike=None, ob_bullish=False):
    """60 rising bars, swing high 2010 at bar 60, pullback (bar 62 bearish, low 2003), BOS close 2011 at bar 65."""
    out = []
    for i in range(60):
        c = 2000 + 0.1 * i
        out.append([c - 0.1, c + 0.2, c - 0.3, c])
    out += [[2006, 2010, 2005.9, 2008], [2008, 2008.5, 2006, 2006.5],
            [2003.5, 2007, 2003, 2004] if ob_bullish else [2006.5, 2007, 2003, 2004],
            [2004, 2006.5, 2003.5, 2006], [2006, 2009, 2005.8, 2008.5], [2008.5, 2011.5, 2008.2, 2011]]
    if spike:
        out[10][1] = spike                                  # previous server day high
    n = len(out)
    return [Bar(BOS_OPEN - (n - 1 - i) * 1800, o, h, l, c) for i, (o, h, l, c) in enumerate(out)]


def h4_up(n=40):
    """Rising zigzag (+3 x5, -2 x3): HH + HL. All below 1960, closed before the M30 data."""
    out, p = [], 1900.0
    end = BOS_OPEN - 70 * 1800
    for i in range(n):
        step = 3 if i % 8 < 5 else -2
        o, c = p, p + step
        hi, lo = (c + 0.5, o - 0.2) if c > o else (o + 0.2, c - 0.5)   # strict fractal turns
        out.append(Bar(end - (n - i) * 14400, o, hi, lo, c))
        p = c
    return out


def mirror(bars, axis=4000.0):
    return [Bar(b.time, axis - b.open, axis - b.low, axis - b.high, axis - b.close) for b in bars]


class Helpers(unittest.TestCase):
    def test_fractal_2_2(self):
        b = [Bar(i, 0, h, 0, 0) for i, h in enumerate([1, 2, 5, 3, 2, 4, 1])]
        self.assertEqual(fractals(b)[0], [2])

    def test_h4_bias(self):
        self.assertEqual(h4_bias(h4_up()), 1)
        self.assertEqual(h4_bias(mirror(h4_up())), -1)
        self.assertIsNone(h4_bias(h4_up(6)))


class Setup(unittest.TestCase):
    def test_buy_limit_at_ob_high(self):
        m30 = m30_buy()
        s = ObBreakoutM30().setup(m30, h4_up())
        a = wilder_atr(m30, 14)
        risk = max(2007 - (2003 - 0.2 * a), 1.0)
        self.assertEqual((s['side'], s['price']), ('BUY', 2007))
        self.assertAlmostEqual(s['sl'], round(2007 - risk, 2), places=2)
        self.assertAlmostEqual(s['tp'], round(2007 + 2 * risk, 2), places=2)   # no level above -> 2R
        self.assertEqual(s['leg_base'], 2003)
        self.assertEqual(s['expires'], BOS_CLOSE + 6 * 3600)

    def test_sell_mirror(self):
        s = ObBreakoutM30().setup(mirror(m30_buy()), mirror(h4_up()))
        self.assertEqual((s['side'], s['price'], s['leg_base']), ('SELL', 1993, 1997))
        self.assertGreater(s['sl'], s['price'])

    def test_against_h4_is_skipped(self):
        s = ObBreakoutM30().setup(m30_buy(), mirror(h4_up()))
        self.assertEqual(s[:2], ('SKIP', 'AGAINST_H4'))

    def test_no_opposite_candle_no_fallback(self):
        s = ObBreakoutM30().setup(m30_buy(ob_bullish=True), h4_up())
        self.assertEqual(s[:2], ('SKIP', 'NO_ORDER_BLOCK'))

    def test_room_under_1_5r_skipped(self):
        s = ObBreakoutM30().setup(m30_buy(spike=2012), h4_up())
        self.assertEqual(s[:2], ('SKIP', 'ROOM_UNDER_1_5R'))

    def test_tp_capped_at_room(self):
        s = ObBreakoutM30().setup(m30_buy(spike=2014), h4_up())
        self.assertEqual(s['tp'], 2014)

    def test_no_bos_before_close_beyond(self):
        self.assertIsNone(ObBreakoutM30().setup(m30_buy()[:-1], h4_up()))

    def test_swing_broken_once(self):
        m30 = m30_buy()
        b = m30[-1]
        again = m30 + [Bar(b.time + 1800, 2011, 2012.5, 2010.5, 2012)]   # still beyond the same swing
        self.assertIsNone(ObBreakoutM30().setup(again, h4_up()))


class Pending(unittest.TestCase):
    def setUp(self):
        self.m30 = m30_buy()
        self.m5 = []
        self.mk = FakeMarket({'M30': self.m30, 'H4': h4_up(), 'M5': self.m5})
        self.agent, self.state = ObBreakoutM30(), {}

    def ev(self, t, bid, spread=0.2):
        return self.agent.evaluate(t, q(bid, bid + spread, t), None, POINT, self.state, market=self.mk, symbol='XAUUSD')

    def m5bar(self, t, close):
        self.m5.append(Bar(t, close, close + 0.1, close - 0.1, close))

    def test_places_then_fills_at_limit(self):
        self.assertIsNone(self.ev(BOS_CLOSE + 5, 2011))
        self.assertEqual(self.state['pending']['price'], 2007)
        self.assertIsNone(self.ev(BOS_CLOSE + 600, 2008))           # ask 2008.2 above the limit
        sig = self.ev(BOS_CLOSE + 900, 2006.5)                        # ask 2006.7 <= 2007
        self.assertEqual((sig['side'], sig['entry_price'], sig['trigger_price']), ('BUY', 2006.7, 2007))
        self.assertIsNone(self.state['pending'])

    def test_old_bar_not_acted_on(self):
        self.assertIsNone(self.ev(BOS_CLOSE + 900, 2011))
        self.assertNotIn('pending', self.state)

    def test_no_fill_outside_session(self):
        self.ev(BOS_CLOSE + 5, 2011)
        self.state['pending']['expires'] = BOS_CLOSE + 86400
        late = calendar.timegm((2026, 12, 2, 20, 30, 0))                # 22:30 server
        self.assertIsNone(self.ev(late, 2005))
        self.assertIsNotNone(self.state['pending'])

    def test_cancel_on_m5_close_below_leg_base(self):
        self.ev(BOS_CLOSE + 5, 2011)
        self.m5bar(BOS_CLOSE + 300, 2002.9)                             # closes below leg low 2003
        self.assertIsNone(self.ev(BOS_CLOSE + 601, 2006.0))
        self.assertIsNone(self.state['pending'])
        self.assertEqual(self.state['_emit'][-1]['reason'], 'M5_CLOSE_BEYOND_LEG_BASE')

    def test_continuation_does_not_cancel(self):
        self.ev(BOS_CLOSE + 5, 2011)
        self.m5bar(BOS_CLOSE + 300, 2020)                               # runs on past the leg high
        self.assertIsNone(self.ev(BOS_CLOSE + 601, 2020))
        self.assertIsNotNone(self.state['pending'])

    def test_gap_through_stop_cancels(self):
        self.ev(BOS_CLOSE + 5, 2011)
        sl = self.state['pending']['sl']
        self.assertIsNone(self.ev(BOS_CLOSE + 900, sl - 1))
        self.assertIsNone(self.state['pending'])
        self.assertEqual(self.state['_emit'][-1]['reason'], 'STOP_BEFORE_FILL')

    def test_expires_after_6h(self):
        self.ev(BOS_CLOSE + 5, 2011)
        self.assertIsNone(self.ev(BOS_CLOSE + 6 * 3600, 2010))
        self.assertIsNone(self.state['pending'])
        self.assertEqual(self.state['_emit'][-1]['reason'], 'LIMIT_EXPIRED_6H')

    def test_max_three_fills_per_day(self):
        self.ev(BOS_CLOSE + 5, 2011)
        self.state['fills'] = {'2026-12-02': 3}
        self.assertIsNone(self.ev(BOS_CLOSE + 900, 2006.5))
        self.assertIsNotNone(self.state['pending'])


if __name__ == '__main__':
    unittest.main()
