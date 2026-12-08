"""Acceptance tests for the Inverse FVG Retest Live Test agent (deterministic replay)."""
import unittest

from market_data import Bar
from live_test_ifvg import InverseFvgRetest
from lt_testkit import POINT, q

M5_DUR, M15_DUR = 300, 900
BASE = 1_700_000_000


# M5: bearish FVG i1/i2/i3 (gap 1996-1998), flip candle i4 closes above the whole gap -> BUY iFVG.
M5 = [
    Bar(BASE + 0 * M5_DUR, 2000, 2001, 1999, 2000),
    Bar(BASE + 1 * M5_DUR, 2000, 2000, 1998, 1998.5),      # c1 (low 1998)
    Bar(BASE + 2 * M5_DUR, 1998, 1998, 1994, 1995),        # c2 displacement down
    Bar(BASE + 3 * M5_DUR, 1995, 1996, 1993, 1994),        # c3 (high 1996) -> bearish FVG [1996,1998]
    Bar(BASE + 4 * M5_DUR, 1995, 1999, 1994, 1998.5),      # flip: close 1998.5 > whole gap
    Bar(BASE + 5 * M5_DUR, 1997, 1997.5, 1995, 1995.5),    # (used for invalidation test)
]


def m15_fixture():
    """Confirmed un-touched M15 swing high 2010 (BUY target above the zone)."""
    spec = [(2004, 1998), (2006, 2000), (2010, 2003), (2008, 2004), (2007, 2003)]
    return [Bar(int(BASE - (5 - i) * M15_DUR), (h + l) / 2, h, l, (h + l) / 2)
            for i, (h, l) in enumerate(spec)]


class FakeM15:
    def __init__(self, m15):
        self._m15 = m15

    def candles(self, symbol, tf, count, now=None):
        assert tf == 'M15'
        return list(self._m15)

    def resolve_symbol(self, b):
        return b


class DirectAgent(unittest.TestCase):
    def _a(self, cfg=None):
        return InverseFvgRetest({'sl_buffer_points': 1, **(cfg or {})})

    def _arm(self, a, st, mkt):
        a.evaluate(BASE + 100, q(1998.5, 1998.7, BASE + 100), M5[:4], POINT, st, market=mkt, symbol='XAUUSD')
        a.evaluate(BASE + 101, q(1998.5, 1998.7, BASE + 101), M5[:5], POINT, st, market=mkt, symbol='XAUUSD')

    def test_flip_then_retest_fills(self):
        a = self._a()
        mkt = FakeM15(m15_fixture())
        st = {}
        self._arm(a, st, mkt)
        self.assertIsNotNone(st.get('pending'))
        self.assertEqual(st['pending']['side'], 'BUY')
        self.assertAlmostEqual(st['pending']['upper'], 1998.0)
        self.assertAlmostEqual(st['pending']['lower'], 1996.0)
        self.assertAlmostEqual(st['pending']['target_level'], 2010.0)
        # retest: Ask re-enters the zone through the upper edge -> fill on Ask
        sig = a.evaluate(BASE + 102, q(1997.8, 1998.0, BASE + 102), M5[:5], POINT, st, market=mkt, symbol='XAUUSD')
        self.assertIsNotNone(sig)
        self.assertEqual(sig['side'], 'BUY')
        self.assertAlmostEqual(sig['extra']['fill_price'], 1998.0)
        self.assertAlmostEqual(sig['initial_tp'], 2010.0)
        self.assertAlmostEqual(sig['initial_sl'], 1995.99)

    def test_trail_variant_puts_trail_on_the_trade(self):
        a = self._a(InverseFvgRetest.TRAIL_1R)
        mkt = FakeM15(m15_fixture())
        st = {}
        self._arm(a, st, mkt)
        sig = a.evaluate(BASE + 102, q(1997.8, 1998.0, BASE + 102), M5[:5], POINT, st, market=mkt, symbol='XAUUSD')
        self.assertEqual(sig['extra']['trail_activation_r'], 1.0)
        self.assertEqual(sig['extra']['trail_distance_r'], 1.0)
        self.assertAlmostEqual(sig['initial_tp'], 2010.0)           # TP kept

    def test_baseline_has_no_trail_and_keeps_its_id(self):
        base = InverseFvgRetest()
        self.assertNotIn('trail_activation_r', base.config)        # same config id as before the variant
        self.assertEqual(base.label(), 'Inverse FVG Retest (M5 · BASELINE)')
        var = InverseFvgRetest(InverseFvgRetest.TRAIL_1R)
        self.assertEqual(var.label(), 'Inverse FVG Retest (M5 · BASELINE · trail 1R/1R)')
        self.assertNotEqual(var.config_id, base.config_id)
        mkt = FakeM15(m15_fixture())
        st = {}
        self._arm(self._a(), st, mkt)
        sig = self._a().evaluate(BASE + 102, q(1997.8, 1998.0, BASE + 102), M5[:5], POINT, st, market=mkt,
                                 symbol='XAUUSD')
        self.assertNotIn('trail_activation_r', sig['extra'])

    def test_trail_variant_registers_on_xauusd_only_in_baseline_state(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'db.sqlite3')
        eng = LiveTestEngine(store)
        eng.register(InverseFvgRetest(), 'XAUUSD', 'RUNNING')
        ensure_default_agents(eng, {'symbols': ['XAUUSD', 'EURUSD']})
        var = [la for la in eng.agents.values()
               if la.agent.strategy_id == 'INVERSE_FVG_RETEST' and la.agent.config.get('trail_activation_r')
               and not la.agent.config.get('skip_failed_zones')]
        self.assertEqual([(la.base_symbol, la.status) for la in var], [('XAUUSD', 'RUNNING')])
        with store.connect() as db:                                  # removed by the user: stays removed
            db.execute("UPDATE live_test_agents SET status='REMOVED' WHERE id=?", (var[0].id,))
        eng2 = LiveTestEngine(store)
        ensure_default_agents(eng2, {'symbols': ['XAUUSD']})
        self.assertNotIn(var[0].id, eng2.agents)

    def test_jumped_past_zone_no_fill(self):
        a = self._a()
        mkt = FakeM15(m15_fixture())
        st = {}
        self._arm(a, st, mkt)
        sig = a.evaluate(BASE + 102, q(1994.0, 1994.2, BASE + 102), M5[:5], POINT, st, market=mkt, symbol='XAUUSD')
        self.assertIsNone(sig)
        self.assertTrue(any(e['reason'] == 'JUMPED_PAST_ZONE' for e in st.get('_emit', [])))

    def test_flip_invalidated_by_close_back_through(self):
        a = self._a()
        mkt = FakeM15(m15_fixture())
        st = {}
        self._arm(a, st, mkt)
        # a new M5 closes clean back below the whole zone -> flip invalidated
        inval = M5[:5] + [Bar(BASE + 6 * M5_DUR, 1996, 1997, 1993, 1994)]
        sig = a.evaluate(BASE + 103, q(1994.0, 1994.2, BASE + 103), inval, POINT, st, market=mkt, symbol='XAUUSD')
        self.assertIsNone(sig)
        self.assertTrue(any(e['reason'] in ('FLIP_INVALIDATED', 'JUMPED_PAST_ZONE') for e in st.get('_emit', [])))

    def test_cancelled_zone_is_never_armed_again(self):
        # 8 Dec 2026 XAUUSD: a zone cancelled as JUMPED_PAST_ZONE was found again on the next candle and filled.
        a = self._a(InverseFvgRetest.NO_REARM)
        mkt = FakeM15(m15_fixture())
        st = {}
        self._arm(a, st, mkt)
        a.evaluate(BASE + 102, q(1994.0, 1994.2, BASE + 102), M5[:5], POINT, st, market=mkt, symbol='XAUUSD')
        self.assertIsNone(st.get('pending'))
        back = M5[:5] + [Bar(BASE + 5 * M5_DUR, 1995, 1997.8, 1994.5, 1997.5)]   # wick below, close back inside
        a.evaluate(BASE + 400, q(1997.5, 1997.7, BASE + 400), back, POINT, st, market=mkt, symbol='XAUUSD')
        self.assertIsNone(st.get('pending'))
        sig = a.evaluate(BASE + 401, q(1997.7, 1997.9, BASE + 401), back, POINT, st, market=mkt, symbol='XAUUSD')
        self.assertIsNone(sig)

    def test_zone_closed_through_since_the_flip_is_skipped_after_a_restart(self):
        a = self._a(InverseFvgRetest.NO_REARM)
        mkt = FakeM15(m15_fixture())
        st = {}                                       # fresh state: no memory of the earlier cancel
        failed = M5[:6] + [Bar(BASE + 6 * M5_DUR, 1995.5, 1997.8, 1995.2, 1997.5)]   # M5[5] closed below the zone
        a.evaluate(BASE + 500, q(1997.5, 1997.7, BASE + 500), failed, POINT, st, market=mkt, symbol='XAUUSD')
        self.assertIsNone(st.get('pending'))
        self.assertTrue(any(e.get('reason') == 'ZONE_ALREADY_FAILED' for e in st.get('_emit', [])))
        n = len(st['_emit'])
        a.evaluate(BASE + 800, q(1997.5, 1997.7, BASE + 800), failed + [Bar(BASE + 7 * M5_DUR, 1997.5, 1997.9, 1997, 1997.6)],
                   POINT, st, market=mkt, symbol='XAUUSD')
        self.assertEqual(len(st['_emit']), n)          # logged once, not on every candle

    def test_without_the_option_a_failed_zone_is_armed_again_as_before(self):
        a = self._a()
        mkt = FakeM15(m15_fixture())
        st = {}
        failed = M5[:6] + [Bar(BASE + 6 * M5_DUR, 1995.5, 1997.8, 1995.2, 1997.5)]
        a.evaluate(BASE + 500, q(1997.5, 1997.7, BASE + 500), failed, POINT, st, market=mkt, symbol='XAUUSD')
        self.assertIsNotNone(st.get('pending'))
        self.assertNotIn('failed_zones', st)

    def test_no_rearm_agent_label_and_registration(self):
        base, var = InverseFvgRetest(), InverseFvgRetest({**InverseFvgRetest.TRAIL_1R, **InverseFvgRetest.NO_REARM})
        self.assertNotIn('skip_failed_zones', base.config)                  # existing agents keep their ids
        self.assertEqual(var.label(), 'Inverse FVG Retest (M5 · BASELINE · trail 1R/1R · no re-arm)')
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        eng = LiveTestEngine(Store(Path(tmp.name) / 'db.sqlite3'))
        eng.register(InverseFvgRetest(), 'XAUUSD', 'RUNNING')
        ensure_default_agents(eng, {'symbols': ['XAUUSD', 'EURUSD']})
        got = [(la.base_symbol, la.status, la.agent.label()) for la in eng.agents.values()
               if la.agent.config.get('skip_failed_zones')]
        self.assertEqual(got, [('XAUUSD', 'RUNNING', var.label())])
        self.assertIn(f"INVERSE_FVG_RETEST|XAUUSD|{var.config_id}", eng.agents)

    def test_sweep_required_variant_skips_without_prior_sweep(self):
        a = self._a({'variant': 'SWEEP_REQUIRED'})
        mkt = FakeM15(m15_fixture())
        st = {}
        self._arm(a, st, mkt)
        self.assertIsNone(st.get('pending'))
        self.assertTrue(any(e['reason'] == 'NO_PRIOR_SWEEP' for e in st.get('_emit', [])))

    def test_min_width_rejects_thin_gap(self):
        a = self._a({'min_width_ticks': 1000})      # require an impossibly wide gap
        mkt = FakeM15(m15_fixture())
        st = {}
        self._arm(a, st, mkt)
        self.assertIsNone(st.get('pending'))


if __name__ == '__main__':
    unittest.main()
