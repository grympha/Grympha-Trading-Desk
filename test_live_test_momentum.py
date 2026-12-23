"""Deterministic rule tests for the Momentum M5/M1 Live Test agent and the Simulator's
break-even / trailing / no-take-profit exit management. Proves the ported rules, not profit."""
from __future__ import annotations
import unittest
from types import SimpleNamespace as N

from market_data import Bar, Quote
from live_test import Simulator, ema_last, atr
from live_test_momentum import MomentumM5M1

POINT, DIGITS = 0.01, 2
BASE = 1_700_000_000


def q(bid, ask, t):
    return Quote('XAUUSD', bid, ask, t, 0.0, POINT, DIGITS)


class FakeMarket:
    """Returns scripted closed bars per timeframe; no closed-bar filtering (rules under test)."""
    def __init__(self, tf_bars):
        self.tf_bars = tf_bars

    def candles(self, symbol, tf, count, now=None):
        return list(self.tf_bars.get(tf, []))[-count:]


def ramp(n, start, step, dur):
    """n bars whose closes march by `step` (up if >0); each bar brackets its move."""
    out = []
    for i in range(n):
        close = start + i * step
        openp = close - step
        hi = max(openp, close) + abs(step) * 0.5
        lo = min(openp, close) - abs(step) * 0.5
        out.append(Bar(BASE + i * dur, openp, hi, lo, close))
    return out


def with_pullback(series, d, step, dur):
    """Replace the last bar with a pullback-to-EMA20 confirmation candle in direction d."""
    prev_ema20 = ema_last([b.close for b in series[:-1]], 20)
    i = len(series) - 1
    t = BASE + i * dur
    if d == 1:
        openp = prev_ema20 + 0.01
        close = prev_ema20 + 3 * step
        lo = prev_ema20 - 0.02
        hi = close + 0.02
    else:
        openp = prev_ema20 - 0.01
        close = prev_ema20 - 3 * step
        hi = prev_ema20 + 0.02
        lo = close - 0.02
    series = list(series[:-1]) + [Bar(t, openp, hi, lo, close)]
    return series


class MomentumRules(unittest.TestCase):
    def _agent(self):
        return MomentumM5M1()

    def _market(self, d):
        step = 0.10 * d
        m5 = ramp(80, 2000.0, step, 300)
        m1 = with_pullback(ramp(80, 2000.0, step, 60), d, abs(step), 60)
        return FakeMarket({'M5': m5, 'M1': m1}), m1[-1]

    def test_buy_arms_then_fills_no_tp_with_trail_fields(self):
        ag = self._agent()
        fm, sig_bar = self._market(1)
        state = {}
        # scan: a quote below the trigger arms a pending (not already broken out)
        r1 = ag.evaluate(BASE + 80 * 60, q(sig_bar.close - 0.02, sig_bar.close, BASE + 80 * 60),
                         [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertIsNone(r1)
        self.assertIsNotNone(state.get('pending'))
        trig = state['pending']['trigger']
        self.assertEqual(state['pending']['side'], 'BUY')
        # fill: a quote that reaches the trigger
        sig = ag.evaluate(BASE + 80 * 60 + 1, q(trig, trig + 0.01, BASE + 80 * 60 + 1),
                          [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertIsNotNone(sig)
        self.assertEqual(sig['side'], 'BUY')
        self.assertIsNone(sig['initial_tp'])                 # Momentum has no take-profit
        self.assertLess(sig['initial_sl'], trig)             # SL below entry
        self.assertEqual(sig['extra']['be_trigger_r'], 1.0)
        self.assertEqual(sig['extra']['trail_activation_r'], 1.0)
        self.assertEqual(sig['extra']['trail_distance_r'], 0.5)
        self.assertIsNone(state.get('pending'))              # consumed

    def test_sell_arms_then_fills(self):
        ag = self._agent()
        fm, sig_bar = self._market(-1)
        state = {}
        ag.evaluate(BASE + 80 * 60, q(sig_bar.close, sig_bar.close + 0.02, BASE + 80 * 60),
                    [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertIsNotNone(state.get('pending'))
        trig = state['pending']['trigger']
        self.assertEqual(state['pending']['side'], 'SELL')
        sig = ag.evaluate(BASE + 80 * 60 + 1, q(trig - 0.01, trig, BASE + 80 * 60 + 1),
                          [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertIsNotNone(sig)
        self.assertEqual(sig['side'], 'SELL')
        self.assertGreater(sig['initial_sl'], trig)

    def test_pending_expires(self):
        ag = self._agent()
        fm, sig_bar = self._market(1)
        state = {}
        ag.evaluate(BASE, q(sig_bar.close - 0.02, sig_bar.close, BASE), [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertIsNotNone(state.get('pending'))
        # a much later tick (past pending_expiry_seconds) cancels with EXPIRED, no fill
        trig = state['pending']['trigger']
        sig = ag.evaluate(BASE + 10_000, q(trig, trig + 0.01, BASE + 10_000),
                          [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertIsNone(sig)
        self.assertIsNone(state.get('pending'))
        self.assertTrue(any(e['event'] == 'CANCELLED' and e['reason'] == 'EXPIRED'
                            for e in state.get('_emit', [])))


class NyOnlyVariant(unittest.TestCase):
    """Fills only 13:00-21:00 UTC. BASE is 22:13 UTC; BASE + 16 h is 14:13 UTC."""
    IN_NY = BASE + 16 * 3600

    def _armed(self, ag, now):
        step = 0.10
        m1 = with_pullback(ramp(80, 2000.0, step, 60), 1, step, 60)
        fm = FakeMarket({'M5': ramp(80, 2000.0, step, 300), 'M1': m1})
        state = {}
        ag.evaluate(now, q(m1[-1].close - 0.02, m1[-1].close, now), [], POINT, state, market=fm, symbol='XAUUSD')
        return fm, state, state['pending']['trigger']

    def test_fill_outside_new_york_hours_is_skipped(self):
        ag = MomentumM5M1(MomentumM5M1.NY_ONLY)
        fm, state, trig = self._armed(ag, BASE)
        sig = ag.evaluate(BASE + 1, q(trig, trig + 0.01, BASE + 1), [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertIsNone(sig)
        self.assertIsNone(state.get('pending'))
        self.assertTrue(any(e['event'] == 'SKIP' and e['reason'] == 'OUTSIDE_ENTRY_HOURS' for e in state['_emit']))

    def test_fill_inside_new_york_hours_opens(self):
        ag = MomentumM5M1(MomentumM5M1.NY_ONLY)
        fm, state, trig = self._armed(ag, self.IN_NY)
        sig = ag.evaluate(self.IN_NY + 1, q(trig, trig + 0.01, self.IN_NY + 1), [], POINT, state, market=fm, symbol='XAUUSD')
        self.assertEqual(sig['side'], 'BUY')

    def test_baseline_is_unchanged(self):
        base = MomentumM5M1()
        self.assertNotIn('entry_hours_utc', base.config)          # same config id as before the variant
        self.assertEqual(base.label(), 'Momentum M5/M1 EMA pullback')
        var = MomentumM5M1(MomentumM5M1.NY_ONLY)
        self.assertEqual(var.label(), 'Momentum M5/M1 EMA pullback · NY 13-21 UTC')
        self.assertNotEqual(var.config_id, base.config_id)

    def test_variant_follows_a_running_baseline_once_and_stays_removed(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'db.sqlite3')
        eng = LiveTestEngine(store)
        eng.register(MomentumM5M1(), 'XAUUSD', 'RUNNING')              # the baseline is running
        ensure_default_agents(eng, {'symbols': ['XAUUSD']})
        var = [la for la in eng.agents.values() if la.agent.strategy_id == 'MOMENTUM_M5_M1' and la.agent.config.get('entry_hours_utc')]
        self.assertEqual([(la.base_symbol, la.status) for la in var], [('XAUUSD', 'RUNNING')])
        with store.connect() as db:
            db.execute("UPDATE live_test_agents SET status='REMOVED' WHERE id=?", (var[0].id,))
        eng2 = LiveTestEngine(store)
        ensure_default_agents(eng2, {'symbols': ['XAUUSD']})
        self.assertNotIn(var[0].id, eng2.agents)


class TrailChange(unittest.TestCase):
    """6 Dec 2026: trail 1.5R/0.75R -> 1R/0.5R. Old versions retire (trades kept), new ones keep running."""

    def _store(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        return Store(Path(tmp.name) / 'db.sqlite3')

    def test_old_versions_retire_and_new_ones_keep_running(self):
        from live_test import LiveTestEngine, ensure_default_agents
        store = self._store()
        old = {**MomentumM5M1.DEFAULTS, 'trail_activation_r': 1.5, 'trail_distance_r': 0.75}
        eng = LiveTestEngine(store)
        a = eng.register(MomentumM5M1(old), 'XAUUSD', 'RUNNING')
        b = eng.register(MomentumM5M1({**old, **MomentumM5M1.NY_ONLY}), 'XAUUSD', 'RUNNING')
        ensure_default_agents(eng, {'symbols': ['XAUUSD']})
        with store.connect() as db:
            st = dict(db.execute("SELECT id, status FROM live_test_agents WHERE strategy_id='MOMENTUM_M5_M1'").fetchall())
        self.assertEqual((st[a.id], st[b.id]), ('REMOVED', 'REMOVED'))
        new = [la for la in eng.agents.values() if la.agent.strategy_id == 'MOMENTUM_M5_M1']
        self.assertEqual(sorted((bool(la.agent.config.get('entry_hours_utc')), la.status) for la in new),
                         [(False, 'RUNNING'), (True, 'RUNNING')])
        self.assertTrue(all(la.agent.config['trail_activation_r'] == 1.0
                            and la.agent.config['trail_distance_r'] == 0.5 for la in new))

    def test_removed_ny_variant_stays_removed(self):
        from live_test import LiveTestEngine, ensure_default_agents
        store = self._store()
        eng = LiveTestEngine(store)
        eng.register(MomentumM5M1(), 'XAUUSD', 'RUNNING')
        ensure_default_agents(eng, {'symbols': ['XAUUSD']})
        var = [la for la in eng.agents.values() if la.agent.strategy_id == 'MOMENTUM_M5_M1' and la.agent.config.get('entry_hours_utc')][0]
        with store.connect() as db:
            db.execute("UPDATE live_test_agents SET status='REMOVED' WHERE id=?", (var.id,))
        eng2 = LiveTestEngine(store)
        ensure_default_agents(eng2, {'symbols': ['XAUUSD']})
        self.assertNotIn(var.id, eng2.agents)
        self.assertIn(f"MOMENTUM_M5_M1|XAUUSD|{MomentumM5M1().config_id}", eng2.agents)


class SimulatorExitManagement(unittest.TestCase):
    """break-even -> trailing -> stop-out, with no take-profit, scored in R off the initial SL."""
    def _pos(self, extra):
        la = N(id='MOMENTUM_M5_M1|XAUUSD|c', symbol='XAUUSD',
                agent=N(strategy_id='MOMENTUM_M5_M1', version='v', config_id='c'))
        sig = dict(side='BUY', signal_reason='r', signal_time=BASE, trigger_price=100.0,
                   initial_sl=99.0, initial_tp=None, timeframe='M1', session=None,
                   entry_candle_end=None, config_snapshot={}, extra=extra)
        return Simulator.open(la, sig, q(100.0, 100.0, BASE), BASE)

    def test_break_even_then_trail_then_stop(self):
        pos = self._pos(dict(be_trigger_r=1.0, be_offset_points=0.0,
                             trail_activation_r=1.5, trail_distance_r=0.75))
        self.assertEqual(pos['risk'], 1.0)
        # +0.5R: nothing moves yet
        pos, closed = Simulator.monitor(pos, q(100.5, 100.5, BASE + 1), BASE + 1, 120)
        self.assertFalse(closed)
        self.assertEqual(pos['stop'], 99.0)
        # +1.0R: break-even locks the stop at entry
        pos, closed = Simulator.monitor(pos, q(101.0, 101.0, BASE + 2), BASE + 2, 120)
        self.assertEqual(pos['stop'], 100.0)
        # +1.5R: trailing tightens to price - 0.75R
        pos, closed = Simulator.monitor(pos, q(101.5, 101.5, BASE + 3), BASE + 3, 120)
        self.assertEqual(pos['stop'], 100.75)
        # pull back through the trailed stop -> TRAIL_STOP exit at 100.75, +0.75R (no TP ever hit)
        pos, closed = Simulator.monitor(pos, q(100.70, 100.70, BASE + 4), BASE + 4, 120)
        self.assertTrue(closed)
        self.assertEqual(pos['exit_reason'], 'TRAIL_STOP')
        self.assertEqual(pos['exit_price'], 100.75)
        self.assertAlmostEqual(pos['pnl_r'], 0.75, places=4)

    def test_break_even_exit_is_labelled(self):
        pos = self._pos(dict(be_trigger_r=1.0, be_offset_points=0.0,
                             trail_activation_r=1.5, trail_distance_r=0.75))
        pos, _ = Simulator.monitor(pos, q(101.2, 101.2, BASE + 1), BASE + 1, 120)    # +1.2R: stop to entry
        pos, closed = Simulator.monitor(pos, q(99.9, 99.9, BASE + 2), BASE + 2, 120)
        self.assertTrue(closed)
        self.assertEqual((pos['exit_reason'], pos['exit_price'], pos['pnl_r']), ('BREAK_EVEN', 100.0, 0.0))

    def test_original_stop_stays_sl(self):
        pos = self._pos(dict(be_trigger_r=1.0, be_offset_points=0.0,
                             trail_activation_r=1.5, trail_distance_r=0.75))
        pos, _ = Simulator.monitor(pos, q(100.8, 100.8, BASE + 1), BASE + 1, 120)    # +0.8R: nothing moves
        pos, closed = Simulator.monitor(pos, q(98.9, 98.9, BASE + 2), BASE + 2, 120)
        self.assertTrue(closed)
        self.assertEqual((pos['exit_reason'], pos['pnl_r']), ('SL', -1.0))

    def test_label_is_inferred_for_positions_saved_before_labels(self):
        from live_test import stop_exit_label
        base = dict(initial_sl=99.0, trail_activation_r=1.5)
        self.assertEqual(stop_exit_label(dict(base, stop=99.0, mfe_r=2.0)), 'SL')
        self.assertEqual(stop_exit_label(dict(base, stop=100.0, mfe_r=1.2)), 'BREAK_EVEN')
        self.assertEqual(stop_exit_label(dict(base, stop=100.75, mfe_r=1.6)), 'TRAIL_STOP')
        self.assertEqual(stop_exit_label(dict(initial_sl=99.0, stop=100.0, mfe_r=3.0)), 'BREAK_EVEN')  # no trailing
        self.assertEqual(stop_exit_label(dict(base, stop=100.0, mfe_r=3.0, stop_moved_by='BREAK_EVEN')), 'BREAK_EVEN')

    def test_no_tp_field_never_closes_on_tp(self):
        pos = self._pos(dict(trail_activation_r=2.0, trail_distance_r=1.0))
        # a big favorable move with no TP set must NOT close the position
        pos, closed = Simulator.monitor(pos, q(120.0, 120.0, BASE + 1), BASE + 1, 120)
        self.assertFalse(closed)


if __name__ == '__main__':
    unittest.main()
