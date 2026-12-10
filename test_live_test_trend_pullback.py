"""Deterministic rule tests for the Trend Pullback M5 Live Test agent. Proves rules, not profit."""
from __future__ import annotations
import calendar
import unittest

from market_data import Bar, Quote
from live_test_trend_pullback import TrendPullbackM5, server_time, wilder_atr

POINT, DIGITS = 0.01, 2
T_IN = calendar.timegm((2026, 12, 2, 8, 0, 0))      # 08:00 UTC = 10:00 server (winter, GMT+2)
T_OUT = calendar.timegm((2026, 12, 2, 13, 0, 0))    # 13:00 UTC = 15:00 server -> out of session


def q(bid, ask, t):
    return Quote('XAUUSD', bid, ask, t, 0.0, POINT, DIGITS)


class FakeMarket:
    def __init__(self, tf_bars):
        self.tf_bars = tf_bars

    def candles(self, symbol, tf, count, now=None):
        return list(self.tf_bars.get(tf, []))[-count:]


def m5_series(last_time, d, n=100, step=0.5, wick=5.0):
    """Trend ramp; the last bar dips (BUY) / pokes (SELL) far through EMA8 and closes with the trend."""
    out = []
    for i in range(n):
        t = last_time - (n - 1 - i) * 300
        close = 2000.0 + d * i * step
        openp = close - d * step
        out.append(Bar(t, openp, max(openp, close) + 0.1, min(openp, close) - 0.1, close))
    b = out[-1]
    if d == 1:
        out[-1] = Bar(b.time, b.open, b.high, b.close - wick, b.close)
    else:
        out[-1] = Bar(b.time, b.open, b.close + wick, b.low, b.close)
    return out


def h4_series(last_m5_time, d, n=80):
    end = last_m5_time + 300 - 4 * 3600                 # last H4 bar closes at the M5 bar's close
    return [Bar(end - (n - 1 - i) * 14400, 1900 + d * i, 1900 + d * i + 2, 1900 + d * i - 2, 1900 + d * i + d)
            for i in range(n)]


class TrendPullbackRules(unittest.TestCase):
    def run_agent(self, t=T_IN, d=1, h4d=None, h4n=80, state=None, agent=None, quote=None):
        agent = agent or TrendPullbackM5()
        m5 = m5_series(t, d)
        mk = FakeMarket({'M5': m5, 'H4': h4_series(t, d if h4d is None else h4d, h4n)})
        state = {} if state is None else state
        last = m5[-1].close
        sig = agent.evaluate(t + 305, quote or q(last, last + 0.2, t + 305), None, POINT, state,
                             market=mk, symbol='XAUUSD')
        return sig, state, m5

    def test_buy_signal_with_sl_and_2r_tp(self):
        sig, state, m5 = self.run_agent()
        self.assertEqual(sig['side'], 'BUY')
        ask = m5[-1].close + 0.2
        dist = max(wilder_atr(m5, 14), 1.5)
        self.assertAlmostEqual(sig['initial_sl'], round(ask - dist, 2), places=2)
        self.assertAlmostEqual(sig['initial_tp'], round(ask + 2 * dist, 2), places=2)
        self.assertEqual(sig['extra']['config_variant'], 'H4 EMA50/200')
        self.assertNotIn('trail_activation_r', sig['extra'])

    def test_sell_signal_on_bear_bias(self):
        sig, _, m5 = self.run_agent(d=-1)
        self.assertEqual(sig['side'], 'SELL')
        self.assertGreater(sig['initial_sl'], sig['trigger_price'])
        self.assertLess(sig['initial_tp'], sig['trigger_price'])

    def test_no_signal_against_h4_bias(self):
        sig, _, _ = self.run_agent(d=1, h4d=-1)          # bull M5 pullback, bear H4 -> no SELL setup either
        self.assertIsNone(sig)

    def test_fallback_bias_when_few_h4_bars(self):
        sig, _, _ = self.run_agent(d=1, h4d=-1, h4n=30)  # H4 ignored, M5 EMA8>EMA20 says BUY
        self.assertEqual(sig['side'], 'BUY')
        self.assertEqual(sig['extra']['config_variant'], 'M5 EMA8/20 fallback')

    def test_same_bar_fires_once(self):
        agent, state = TrendPullbackM5(), {}
        first, _, _ = self.run_agent(agent=agent, state=state)
        again, _, _ = self.run_agent(agent=agent, state=state)
        self.assertIsNotNone(first)
        self.assertIsNone(again)

    def test_out_of_session_is_vetoed(self):
        sig, state, _ = self.run_agent(t=T_OUT)
        self.assertIsNone(sig)
        self.assertEqual(state['_emit'][-1]['reason'], 'OUT_OF_SESSION')

    def test_daily_cap_three(self):
        agent, state = TrendPullbackM5(), {}
        got = [self.run_agent(t=T_IN + k * 600, agent=agent, state=state)[0] for k in range(4)]
        self.assertEqual([g is not None for g in got], [True, True, True, False])
        self.assertEqual(state['_emit'][-1]['reason'], 'DAILY_CAP')
        nxt, _, _ = self.run_agent(t=T_IN + 86400, agent=agent, state=state)   # new server day
        self.assertIsNotNone(nxt)

    def test_min_stop_floor(self):
        agent = TrendPullbackM5({'min_sl': 50.0})
        sig, _, _ = self.run_agent(agent=agent)
        self.assertAlmostEqual(sig['trigger_price'] - sig['initial_sl'], 50.0, places=2)
        self.assertAlmostEqual(sig['initial_tp'] - sig['trigger_price'], 100.0, places=2)

    def test_server_clock_follows_us_dst(self):
        self.assertEqual(server_time(calendar.timegm((2026, 1, 9, 12, 0, 0))).hour, 14)   # GMT+2
        self.assertEqual(server_time(calendar.timegm((2026, 7, 10, 12, 0, 0))).hour, 15)  # GMT+3

    def test_no_market_no_signal(self):
        self.assertIsNone(TrendPullbackM5().evaluate(T_IN, q(1, 1.2, T_IN), None, POINT, {}))

    def test_h4_gap_filter_off_by_default_keeps_the_agent_id(self):
        self.assertNotIn('h4_min_gap_atr', TrendPullbackM5().config)
        self.assertEqual(TrendPullbackM5().config_id, TrendPullbackM5({}).config_id)

    def test_h4_gap_filter_lets_a_strong_trend_through(self):
        sig, _, _ = self.run_agent(agent=TrendPullbackM5({'h4_min_gap_atr': 0.5}))
        self.assertEqual(sig['side'], 'BUY')
        self.assertGreaterEqual(sig['extra']['h4_gap_atr'], 0.5)

    def test_h4_gap_filter_vetoes_a_weak_trend(self):
        sig, state, _ = self.run_agent(agent=TrendPullbackM5({'h4_min_gap_atr': 1000}))
        self.assertIsNone(sig)
        self.assertEqual(state['_emit'][-1]['reason'], 'WEAK_H4_TREND')

    def test_h4_gap_filter_needs_the_h4_bias(self):
        sig, state, _ = self.run_agent(d=1, h4d=-1, h4n=30, agent=TrendPullbackM5({'h4_min_gap_atr': 0.5}))
        self.assertIsNone(sig)                              # fallback bias has no H4 gap to check
        self.assertEqual(state['_emit'][-1]['reason'], 'WEAK_H4_TREND')

    def test_gap_label(self):
        self.assertEqual(TrendPullbackM5({'h4_min_gap_atr': 3.0}).label(), 'Trend Pullback M5 (H4 EMA50/200) · H4 gap 3 ATR')

if __name__ == '__main__':
    unittest.main()
