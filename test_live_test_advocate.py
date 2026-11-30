"""Deterministic rule tests for the Advocate EMA-pullback (M15/M5) Live Test agent.
Proves the ported debate gate and entry, not profitability."""
from __future__ import annotations
import unittest

from market_data import Bar, Quote
from live_test import ema_last
from live_test_advocate import AdvocateEmaPullback

POINT, DIGITS = 0.01, 2
BASE = 1_700_000_000


def q(bid, ask, t):
    return Quote('XAUUSD', bid, ask, t, 0.0, POINT, DIGITS)


class FakeMarket:
    def __init__(self, tf_bars):
        self.tf_bars = tf_bars

    def candles(self, symbol, tf, count, now=None):
        return list(self.tf_bars.get(tf, []))[-count:]


def ramp(n, start, step, dur, last_high_wick=0.0):
    out = []
    for i in range(n):
        close = start + i * step
        openp = close - step
        hi = max(openp, close) + abs(step) * 0.5
        lo = min(openp, close) - abs(step) * 0.5
        out.append(Bar(BASE + i * dur, openp, hi, lo, close))
    if last_high_wick:                      # lift the final bar's high to seed a 20-bar extreme
        b = out[-1]
        out[-1] = Bar(b.time, b.open, b.high + last_high_wick, b.low, b.close)
    return out


def m5_pullback(series, d, step, close_offset):
    """Last M5 bar: pullback to prior EMA20, closing `close_offset` past the current EMA20."""
    prev_ema20 = ema_last([b.close for b in series[:-1]], 20)
    b = series[-1]
    if d == 1:
        openp = prev_ema20 - 0.02
        close = prev_ema20 + close_offset
        lo = prev_ema20 - 0.05
        hi = close + 0.02
    else:
        openp = prev_ema20 + 0.02
        close = prev_ema20 - close_offset
        hi = prev_ema20 + 0.05
        lo = close - 0.02
    return list(series[:-1]) + [Bar(b.time, openp, hi, lo, close)]


class AdvocateRules(unittest.TestCase):
    def _mk(self, d=1, close_offset=0.03, m15_wick=6.0):
        step = 0.10 * d
        m15 = ramp(80, 2000.0, step, 900, last_high_wick=(m15_wick if d == 1 else 0.0))
        if d == -1:                         # for SELL, seed a low extreme below price
            b = m15[-1]
            m15[-1] = Bar(b.time, b.open, b.high, b.low - m15_wick, b.close)
        m5 = m5_pullback(ramp(80, 2000.0, step, 300), d, abs(step), close_offset)
        return FakeMarket({'M5': m5, 'M15': m15}), m5[-1]

    def test_buy_debate_passes_and_enters_no_tp(self):
        ag = AdvocateEmaPullback()
        fm, b = self._mk(d=1, close_offset=0.03)
        state = {}
        sig = ag.evaluate(BASE + 80 * 300, q(b.close - 0.01, b.close, BASE + 80 * 300),
                          [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertIsNotNone(sig)
        self.assertEqual(sig['side'], 'BUY')
        self.assertIsNone(sig['initial_tp'])
        self.assertLess(sig['initial_sl'], b.close)
        self.assertEqual(sig['extra']['trail_activation_r'], 2.0)

    def test_sell_debate_passes_and_enters(self):
        ag = AdvocateEmaPullback()
        fm, b = self._mk(d=-1, close_offset=0.03)
        state = {}
        sig = ag.evaluate(BASE + 80 * 300, q(b.close, b.close + 0.01, BASE + 80 * 300),
                          [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertIsNotNone(sig)
        self.assertEqual(sig['side'], 'SELL')
        self.assertGreater(sig['initial_sl'], b.close)

    def test_extension_too_far_vetoes(self):
        ag = AdvocateEmaPullback()
        # a far-displaced close -> extension > debate_max_extension_atr -> UNREBUTTED
        fm, b = self._mk(d=1, close_offset=5.0)
        state = {}
        sig = ag.evaluate(BASE + 80 * 300, q(b.close - 0.01, b.close, BASE + 80 * 300),
                          [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertIsNone(sig)
        self.assertTrue(any(e['event'] == 'VETO' and e['reason'] == 'UNREBUTTED_OBJECTION'
                            for e in state.get('_emit', [])))

    def test_zero_spread_gives_fewer_than_three_objections(self):
        ag = AdvocateEmaPullback()
        fm, b = self._mk(d=1, close_offset=0.03)
        state = {}
        # bid == ask -> cost objection does not exist -> fewer than three evidenced objections
        sig = ag.evaluate(BASE + 80 * 300, q(b.close, b.close, BASE + 80 * 300),
                          [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertIsNone(sig)
        self.assertTrue(any(e['event'] == 'VETO' and e['reason'] == 'FEWER_THAN_THREE_OBJECTIONS'
                            for e in state.get('_emit', [])))


class NoLateNoFridayVariant(unittest.TestCase):
    """Same setup as the baseline; only the clock decides. BASE + 80*300 = Wed 2023-11-15 04:53 UTC."""
    SETUP_AT = BASE + 80 * 300

    def _eval(self, agent, shift=0):
        fm, b = AdvocateRules._mk(AdvocateRules(), d=1, close_offset=0.03)
        now = self.SETUP_AT + shift
        state = {}
        sig = agent.evaluate(now, q(b.close - 0.01, b.close, now), [], POINT, state, market=fm, symbol='XAUUSD')
        return sig, [e['reason'] for e in state.get('_emit', [])]

    def variant(self):
        return AdvocateEmaPullback(dict(AdvocateEmaPullback.NO_LATE_NO_FRIDAY))

    def test_baseline_keeps_its_config_and_id(self):
        base = AdvocateEmaPullback()
        self.assertNotIn('skip_friday', base.config)
        self.assertEqual(base.label(), 'Advocate EMA pullback (M15/M5)')
        self.assertNotEqual(self.variant().config_id, base.config_id)
        self.assertEqual(self.variant().label(), 'Advocate EMA pullback (M15/M5) · no late/Fri')

    def test_late_session_entry_is_vetoed_but_baseline_enters(self):
        self.assertIsNotNone(self._eval(AdvocateEmaPullback(), shift=12 * 3600)[0])   # Wed 16:53 UTC
        sig, reasons = self._eval(self.variant(), shift=12 * 3600)
        self.assertIsNone(sig)
        self.assertEqual(reasons, ['LATE_SESSION'])

    def test_friday_entry_is_vetoed(self):
        sig, reasons = self._eval(self.variant(), shift=2 * 86400)               # Fri 04:53 UTC
        self.assertIsNone(sig)
        self.assertEqual(reasons, ['FRIDAY'])

    def test_daytime_weekday_entry_goes_through(self):
        sig, _ = self._eval(self.variant(), shift=0)                             # Wed 04:53 UTC
        self.assertIsNotNone(sig)
        self.assertIn('no late/Fri', sig['extra']['config_variant'])


class VariantRegistration(unittest.TestCase):
    def test_variant_registered_beside_a_running_baseline_and_starts_running(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        eng = LiveTestEngine(Store(Path(tmp.name) / 'db.sqlite3'))
        base = AdvocateEmaPullback()
        eng.register(base, 'XAUUSD', 'RUNNING')
        ensure_default_agents(eng, {'symbols': ['XAUUSD']})
        adv = {la.agent.label(): la.status for la in eng.agents.values()
               if la.agent.strategy_id == 'ADVOCATE_EMA_PULLBACK'}
        self.assertEqual(adv, {'Advocate EMA pullback (M15/M5)': 'RUNNING',
                               'Advocate EMA pullback (M15/M5) · no late/Fri': 'RUNNING'})


if __name__ == '__main__':
    unittest.main()
