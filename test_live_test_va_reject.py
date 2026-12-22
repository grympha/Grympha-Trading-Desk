"""FRVP Value Area Rejection (XAUUSD) test agent: deterministic fixtures, no MT5."""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from market_data import Bar
from live_test_va_reject import VaReject, value_area
from lt_testkit import q

LDN = ZoneInfo('Europe/London')
M5, M15 = 300, 900


def ldn(h, mi, s=0, d=14, mo=1):          # 14 Jan 2026 (winter: London = UTC)
    return datetime(2026, mo, d, h, mi, s, tzinfo=LDN).timestamp()


class Market:
    """Closed bars only, like ReadOnlyMarketData.candles; ticks every 5 s in the profile window."""
    def __init__(self, m5, m15, ticks):
        self.bars = {'M5': m5, 'M15': m15}
        self._ticks = ticks

    def candles(self, symbol, tf, n, now=None):
        dur = M5 if tf == 'M5' else M15
        return [b for b in self.bars[tf] if b.time + dur <= now][-n:]

    def ticks(self, symbol, start, end):
        return [t for t in self._ticks if start < t[0] <= end + 1]


def profile_ticks(d=14, mo=1):
    """360 ticks 08:00-08:30 on adjacent $0.25 rows: POC row 2000.00, VA 1999.75-2000.50."""
    t0 = ldn(8, 0, 0, d, mo)
    prices = [2000.1] * 150 + [2000.35] * 60 + [1999.85] * 60 + [2000.6] * 30 + [1999.6] * 30 + [2002.1] * 15 + [1998.1] * 15
    return [(t0 + 5 * i + 1, p, p + .2) for i, p in enumerate(prices)]


def build(after, d=14, mo=1, ticks=None):
    """40 quiet M5 bars (range 0.4 -> ATR ~0.4) to 08:30, then `after` = [(open, high, low, close), ...]."""
    start = ldn(8, 30, 0, d, mo)
    m5 = [Bar(int(start - (40 - i) * M5), 2000, 2000.2, 1999.8, 2000) for i in range(40)]
    m5 += [Bar(int(start + i * M5), o, h, l, c) for i, (o, h, l, c) in enumerate(after)]
    m15 = [Bar(int(start - (30 - i) * M15), 2000, 2003, 1997, 2000) for i in range(40)]
    return Market(m5, m15, profile_ticks(d, mo) if ticks is None else ticks)


def run(market, until, agent=None, bid=1999.85, d=14, mo=1):
    agent = agent or VaReject()
    state, t = {}, ldn(8, 30, 0, d, mo)
    while t <= until:
        sig = agent.evaluate(t, q(bid, bid + .1, t), market.candles('XAUUSD', 'M5', 80, now=t), .01, state,
                             market=market, symbol='XAUUSD')
        if sig:
            return sig, state
        t += 15
    return None, state


BUY = (1999.55, 2000.0, 1998.9, 2000.05)      # bullish, swept VAL, closed back inside below POC
QUIET = (2000, 2000.2, 1999.8, 2000)


def reasons(state):
    return [e['reason'] for e in state.get('_emit', [])]


class Profile(unittest.TestCase):
    def test_poc_and_value_area(self):
        poc, val, vah = value_area([t[1] for t in profile_ticks()], .01)
        self.assertAlmostEqual(poc, 2000.125)
        self.assertAlmostEqual(val, 1999.75)
        self.assertAlmostEqual(vah, 2000.5)

    def test_ties_go_to_the_lower_row(self):
        poc, val, vah = value_area([10.1, 10.1, 10.6, 10.6, 9.6, 9.6], .01)
        self.assertAlmostEqual(poc, 9.625)                 # three equal rows: lowest is POC
        self.assertAlmostEqual((val, vah), (9.5, 10.75))   # 70% of 6 needs all three


class Rules(unittest.TestCase):
    def test_buy_val_sweep_closes_back_inside(self):
        m = build([BUY])                                    # low < VAL 1999.75, closes 2000.05 < POC
        sig, _ = run(m, ldn(8, 40))
        self.assertEqual(sig['side'], 'BUY')
        self.assertEqual(sig['signal_time'], ldn(8, 30))
        self.assertTrue(1998.85 <= sig['initial_sl'] < 1998.9)            # low - 0.05 x ATR(~0.47)
        self.assertAlmostEqual(sig['initial_tp'], 2000.5)                  # TP2 = VAH
        self.assertAlmostEqual(sig['extra']['partial_price'], 2000.12, places=2)   # TP1 = POC, half
        self.assertEqual(sig['extra']['partial_fraction'], 0.5)
        self.assertEqual(sig['entry_candle_end'], ldn(8, 35) + 7200)

    def test_sell_vah_sweep_mirror(self):
        m = build([(2000.45, 2001.2, 2000.3, 2000.2)])     # high > VAH 2000.50, closes 2000.2 > POC
        sig, _ = run(m, ldn(8, 40), bid=2000.3)
        self.assertEqual(sig['side'], 'SELL')
        self.assertAlmostEqual(sig['initial_tp'], 1999.75)
        self.assertTrue(2001.2 < sig['initial_sl'] <= 2001.25)

    def test_wick_touching_val_exactly_is_not_a_sweep(self):
        m = build([(1999.8, 2000.0, 1999.75, 2000.05)] + [QUIET] * 18)
        sig, state = run(m, ldn(10, 5))
        self.assertIsNone(sig)
        self.assertIn('NO_SETUP', reasons(state))

    def test_bearish_candle_is_not_a_buy(self):
        m = build([(2000.1, 2000.12, 1998.9, 2000.05)] + [QUIET] * 18)
        self.assertIsNone(run(m, ldn(10, 5))[0])

    def test_failed_gate_consumes_the_day(self):
        m = build([BUY, BUY])
        sig, state = run(m, ldn(10, 5), VaReject({'max_risk_m15_atr': 0.01}))
        self.assertIsNone(sig)
        self.assertEqual(reasons(state), ['STOP_TOO_WIDE'])

    def test_quote_later_than_60s_after_open_is_no_fill(self):
        m = build([BUY])
        agent, state = VaReject(), {}
        for t in (ldn(8, 30), ldn(8, 36, 5)):               # bot misses 08:35:00-08:36:00
            agent.evaluate(t, q(1999.85, 1999.95, t), m.candles('XAUUSD', 'M5', 80, now=t), .01, state,
                           market=m, symbol='XAUUSD')
        self.assertEqual(reasons(state), ['LATE_QUOTE'])

    def test_too_few_ticks_is_data_unverified(self):
        m = build([BUY], ticks=profile_ticks()[:40])
        sig, state = run(m, ldn(8, 40))
        self.assertIsNone(sig)
        self.assertTrue(reasons(state)[0].startswith('DATA_UNVERIFIED'))

    def test_summer_time_follows_london(self):
        m = build([BUY], d=15, mo=7)
        sig, _ = run(m, ldn(8, 40, 0, 15, 7), d=15, mo=7)
        self.assertEqual(sig['side'], 'BUY')

    def test_registered_paused_on_xauusd(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 'x.sqlite3'), None)
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'FRVP_VA_REJECT']
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0].base_symbol, 'XAUUSD')
            self.assertEqual(got[0].status, 'PAUSED')


if __name__ == '__main__':
    unittest.main()
