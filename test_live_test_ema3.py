"""XAUUSD H1 3EMA pullback (paper agent): deterministic fixtures, no MT5."""
import tempfile
import unittest
from pathlib import Path

from live_test_ema3 import Ema3Pullback, bullish_pattern
from lt_testkit import q
from market_data import Bar

H1 = 3600
T0 = 1768168800
N = 400
CLOSE = T0 + N * H1


def h1_bars(sign=1, last=None):
    """A steady trend, a two-candle pullback through EMA8, then an engulfing candle."""
    rows, p = [], 2000.0
    for _ in range(N - 3):
        rows.append((p, p + 1.5, p - .5, p + 1))
        p += 1
    rows += [(p, p + .5, p - 3, p - 2), (p - 2, p - 1.5, p - 5, p - 4), last or (p - 4, p + .5, p - 4.5, p)]
    if sign < 0:
        rows = [(4000 - o, 4000 - l, 4000 - h, 4000 - c) for o, h, l, c in rows]
    return [Bar(T0 + i * H1, *r) for i, r in enumerate(rows)], (p if sign > 0 else 4000 - p)


class Market:
    def __init__(self, h1, m1_from=CLOSE):
        self.h1, self.m1_from = h1, m1_from

    def candles(self, symbol, tf, n, now=None):
        if tf == 'H1':
            return [b for b in self.h1 if b.time + H1 <= now][-n:]
        return [Bar(t, 1, 1, 1, 1) for t in range(self.m1_from, int(now) - 59, 60)][-n:]


def ev(h1, price, now=CLOSE + 30, state=None, m1_from=CLOSE, spread=.2):
    state = {} if state is None else state
    return Ema3Pullback().evaluate(now, q(price, price + spread, now), [], .01, state,
                                   market=Market(h1, m1_from), symbol='XAUUSD'), state


class Rules(unittest.TestCase):
    def test_buy_stop_below_ten_candle_low_and_2r_target(self):
        h1, p = h1_bars()
        sig, _ = ev(h1, p)
        self.assertEqual(sig['side'], 'BUY')
        low = min(b.low for b in h1[-10:])
        self.assertTrue(low - 1 < sig['initial_sl'] < low)
        entry = p + .2
        self.assertAlmostEqual(sig['initial_tp'], entry + 2 * (entry - sig['initial_sl']), delta=.03)

    def test_sell_mirrors(self):
        h1, p = h1_bars(-1)
        sig, _ = ev(h1, p)
        self.assertEqual(sig['side'], 'SELL')
        high = max(b.high for b in h1[-10:])
        self.assertTrue(high < sig['initial_sl'] < high + 1)
        self.assertAlmostEqual(sig['initial_tp'], p - 2 * (sig['initial_sl'] - p), delta=.03)

    def test_no_confirmation_candle_no_trade(self):
        _, p = h1_bars()
        h1, _ = h1_bars(last=(p - 4, p - 1, p - 5, p - 3.8))
        self.assertIsNone(ev(h1, p)[0])

    def test_no_pullback_no_trade(self):
        h1, p = h1_bars()
        self.assertIsNone(ev(h1[:-3], p, now=CLOSE - 3 * H1 + 30, m1_from=CLOSE - 3 * H1)[0])

    def test_one_look_per_candle(self):
        h1, p = h1_bars()
        sig, state = ev(h1, p)
        self.assertIsNotNone(sig)
        self.assertIsNone(ev(h1, p, CLOSE + 60, state)[0])

    def test_late_start_skips_but_daily_break_does_not(self):
        h1, p = h1_bars()
        self.assertIsNone(ev(h1, p, CLOSE + 1800)[0])                                    # traded for 30 minutes
        self.assertIsNotNone(ev(h1, p, CLOSE + H1 + 30, m1_from=CLOSE + H1)[0])          # market was shut
        self.assertIsNone(ev(h1, p, CLOSE + 49 * H1, m1_from=CLOSE + 49 * H1)[0])        # weekend: too old

    def test_wide_spread_is_logged_as_no_fill(self):
        h1, p = h1_bars()
        sig, state = ev(h1, p, spread=10)
        self.assertIsNone(sig)
        self.assertEqual(state['_emit'][0]['reason'], 'RISK_TOO_SMALL')

    def test_patterns(self):
        flat = (10, 11, 9, 10)
        for name, bars in {
            'PIN': [flat, flat, (10, 10.3, 8, 10.2)],
            'ENGULF': [flat, (10, 10.2, 8.8, 9), (8.9, 10.6, 8.8, 10.5)],
            'STAR': [(12, 12.2, 8.9, 9), (9, 9.4, 8.6, 9.2), (9.2, 11.5, 9.1, 11.3)],
            'PIERCE': [flat, (10, 10.1, 7.9, 8), (8, 9.6, 7.8, 9.5)],
            'INSIDE': [flat, (9.8, 10.5, 9.5, 10), (10, 11.8, 9.9, 11.6)],
            'SOLDIERS': [(9, 10.1, 8.9, 10), (10, 11.1, 9.9, 11), (11, 12.1, 10.9, 12)],
        }.items():
            self.assertEqual(bullish_pattern(bars), name)
        self.assertIsNone(bullish_pattern([flat, flat, flat]))

    def test_quiet_minutes_are_not_missing_data(self):
        self.assertEqual(Ema3Pullback().config['max_gap_seconds'], 1800)      # trades last days, like B6

    def test_registered_paused_on_xauusd(self):
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 'x.sqlite3'), None)
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'XAU_EMA3_H1']
            self.assertEqual([(la.base_symbol, la.status) for la in got], [('XAUUSD', 'PAUSED')])


if __name__ == '__main__':
    unittest.main()
