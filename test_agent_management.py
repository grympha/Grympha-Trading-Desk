"""Promoted agents (Trade live ON) follow the dashboard's break-even / trailing in their SIMULATION, and the
live mirror copies the simulated stop, so simulation and live stay the same."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import agent_management as am
from dashboard_store import Store
from live_test import LiveTestEngine
from test_live_rules_parity import Market, Stub, signal

WED = datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc).timestamp()
OFF = {'weekend_close': {'enabled': False}}
DASH = dict(partial_enabled=True, partial_percent=50, breakeven_enabled=True, breakeven_offset_points=50,
            trailing_enabled=True, trailing_start_r=1.0, trailing_distance_r=1.0)


class PositionFields(unittest.TestCase):
    def test_single_target_agent_gets_the_trailing_only(self):
        pos = dict(side='BUY', entry_price=100.0, risk=5.0, partial_price=None)
        f = am.position_fields(DASH, pos)
        self.assertEqual((f['mgmt_trail_activation_r'], f['mgmt_trail_distance_r']), (1.0, 1.0))
        self.assertNotIn('mgmt_be_trigger_r', f)          # no TP1 -> no break-even, no dashboard partial
        self.assertNotIn('partial_price', f)

    def test_agent_with_its_own_tp1_also_gets_break_even_at_tp1(self):
        pos = dict(side='SELL', entry_price=100.0, risk=5.0, partial_price=90.0)
        f = am.position_fields(DASH, pos)
        self.assertEqual((f['mgmt_be_trigger_r'], f['mgmt_be_offset_points']), (2.0, 50.0))

    def test_nothing_when_the_dashboard_management_is_off(self):
        off = dict(DASH, breakeven_enabled=False, trailing_enabled=False)
        self.assertEqual(am.position_fields(off, dict(side='BUY', entry_price=1, risk=1, partial_price=2)), {})


class EngineFollowsDashboardForPromotedAgents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'db.sqlite3')
        with self.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('trade_controls',?)", (json.dumps(DASH),))

    def run_trade(self, promoted, own_trail=None):
        eng = LiveTestEngine(self.store, rules_cfg=OFF, management=am.planner(self.store, {}))
        la = eng.register(Stub(), 'XAUUSD', 'RUNNING')
        if promoted:
            with self.store.connect() as db:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('agent_execution',?)",
                           (json.dumps({la.id: dict(label='Stub', symbol='XAUUSD')}),))
        m = Market('XAUUSD')
        sig = signal(sl=95.0, tp=None)                      # ask 100.0 -> risk 5.0, no take-profit
        if own_trail:
            sig['extra'] = dict(trail_activation_r=own_trail[0], trail_distance_r=own_trail[1])
        m.set(99.9, 100.0, WED); la.state['next'] = sig
        eng._run_agent(la, m, WED)
        for i, bid in enumerate((106.0, 111.0, 104.0)):    # +1.2R, +2.2R, then back down
            m.set(bid, bid + 0.1, WED + 60 * (i + 1))
            eng._run_agent(la, m, WED + 60 * (i + 1))
        return eng, la

    def test_promoted_agent_trails_like_the_dashboard(self):
        eng, la = self.run_trade(promoted=True)
        t = eng.trades(la.id)[0]                           # trail 1R behind 111 = 106 -> hit at 104
        self.assertEqual((t['exit_reason'], t['exit_price'], round(t['pnl_r'], 2)), ('TRAIL_STOP', 106.0, 1.2))
        self.assertEqual(t['dashboard_management']['trailing'], [1.0, 1.0])

    def test_agent_not_trading_live_keeps_only_its_own_rules(self):
        eng, la = self.run_trade(promoted=False)
        self.assertEqual(eng.trades(la.id), [])
        self.assertEqual(len(la.open_positions), 1)
        self.assertNotIn('mgmt_trail_activation_r', la.open_positions[0])

    def test_tightest_of_agent_trail_and_dashboard_trail_wins(self):
        # agent's own trail starts at 2R, 0.5R behind: at 111 (2.2R) it gives 108.5, tighter than 106
        eng, la = self.run_trade(promoted=True, own_trail=(2.0, 0.5))
        self.assertEqual(eng.trades(la.id)[0]['exit_price'], 108.5)

    def test_agent_override_break_even_at_1r_and_no_trailing(self):
        eng = LiveTestEngine(self.store, rules_cfg=OFF, management=am.planner(self.store, {}))
        la = eng.register(Stub(), 'XAUUSD', 'RUNNING')
        with self.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('agent_execution',?)",
                       (json.dumps({la.id: dict(label='Stub', symbol='XAUUSD')}),))
        am.save_override(self.store, la.id, {'breakeven_r': 1.0, 'trailing': False})
        m = Market('XAUUSD')
        m.set(99.9, 100.0, WED); la.state['next'] = signal(sl=95.0, tp=None)
        eng._run_agent(la, m, WED)
        for i, bid in enumerate((106.0, 111.0, 104.0)):    # dashboard trail would exit at 106 here
            m.set(bid, bid + 0.1, WED + 60 * (i + 1))
            eng._run_agent(la, m, WED + 60 * (i + 1))
        self.assertEqual(eng.trades(la.id), [])            # no trailing: still open at 104
        pos = la.open_positions[0]
        self.assertNotIn('mgmt_trail_activation_r', pos)
        be = pos['stop']
        self.assertGreater(be, 100.0)                      # break-even (+ offset) after 1R
        self.assertLess(be, 101.0)
        m.set(99.0, 99.1, WED + 300); eng._run_agent(la, m, WED + 300)
        t = eng.trades(la.id)[0]
        self.assertEqual((t['exit_reason'], t['exit_price']), ('BREAK_EVEN', be))
        self.assertTrue(t['dashboard_management']['custom'])


class TradingHours(unittest.TestCase):
    """A promoted agent's own trading hours gate NEW simulated entries (so live entries too)."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'db.sqlite3')
        with self.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('trade_controls',?)", (json.dumps(DASH),))

    def entries(self, window, promoted=True, offset=0):
        eng = LiveTestEngine(self.store, rules_cfg=OFF,
                             management=am.planner(self.store, {'tick_timestamp_offset_hours': offset}))
        la = eng.register(Stub(), 'XAUUSD', 'RUNNING')
        if promoted:
            with self.store.connect() as db:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('agent_execution',?)",
                           (json.dumps({la.id: dict(label='Stub', symbol='XAUUSD')}),))
        if window:
            am.save_override(self.store, la.id, {'window': window})
        m = Market('XAUUSD')
        m.set(99.9, 100.0, WED); la.state['next'] = signal(sl=95.0, tp=None)   # WED = 10:00 UTC
        eng._run_agent(la, m, WED)
        return la

    def test_entry_inside_hours_opens(self):
        self.assertEqual(len(self.entries({'enabled': True, 'start': '08:00', 'end': '12:00'}).open_positions), 1)

    def test_entry_outside_hours_is_skipped(self):
        la = self.entries({'enabled': True, 'start': '13:00', 'end': '20:00'})
        self.assertEqual(la.open_positions, [])

    def test_hours_are_mt5_server_time(self):
        # broker UTC+2: 10:00 UTC = 12:00 server -> outside 08:00-12:00
        self.assertEqual(self.entries({'enabled': True, 'start': '08:00', 'end': '12:00'}, offset=2).open_positions, [])

    def test_hours_off_or_not_promoted_never_block(self):
        self.assertEqual(len(self.entries({'enabled': False, 'start': '13:00', 'end': '20:00'}).open_positions), 1)

    def test_agent_not_trading_live_ignores_hours(self):
        la = self.entries({'enabled': True, 'start': '13:00', 'end': '20:00'}, promoted=False)
        self.assertEqual(len(la.open_positions), 1)

    def test_window_alone_keeps_dashboard_exits(self):
        la = self.entries({'enabled': True, 'start': '08:00', 'end': '12:00'})
        self.assertEqual(la.open_positions[0]['mgmt_trail_activation_r'], 1.0)   # dashboard trailing still on
        self.assertNotIn('custom', la.open_positions[0]['dashboard_management'])


class FixedStop(unittest.TestCase):
    """A promoted agent's fixed stop (points from the fill) replaces its own stop on NEW entries."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'db.sqlite3')
        with self.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('trade_controls',?)", (json.dumps(DASH),))

    def entry(self, sig, override={'stop_points': 150}, promoted=True):
        eng = LiveTestEngine(self.store, rules_cfg=OFF, management=am.planner(self.store, {}))
        la = eng.register(Stub(), 'XAUUSD', 'RUNNING')
        if promoted:
            with self.store.connect() as db:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('agent_execution',?)",
                           (json.dumps({la.id: dict(label='Stub', symbol='XAUUSD')}),))
        am.save_override(self.store, la.id, override)
        m = Market('XAUUSD')                                 # point 0.01: 150 points = 1.50
        m.set(99.9, 100.0, WED); la.state['next'] = sig
        eng._run_agent(la, m, WED)
        return la

    def test_buy_stop_150_points_below_the_ask(self):
        pos = self.entry(signal(sl=95.0, tp=120.0)).open_positions[0]
        self.assertEqual((pos['initial_sl'], pos['stop'], round(pos['risk'], 6)), (98.5, 98.5, 1.5))
        self.assertEqual((pos['agent_stop_loss'], pos['fixed_stop_points']), (95.0, 150.0))

    def test_sell_stop_150_points_above_the_bid(self):
        pos = self.entry(signal(side='SELL', sl=105.0, tp=80.0)).open_positions[0]
        self.assertEqual(pos['initial_sl'], 101.4)

    def test_target_under_1r_with_the_fixed_stop_is_skipped(self):
        la = self.entry(signal(sl=95.0, tp=101.0))          # 1.0 away < 1.5 stop
        self.assertEqual(la.open_positions, [])

    def test_break_even_is_measured_on_the_fixed_stop(self):
        pos = self.entry(signal(sl=95.0, tp=120.0), {'stop_points': 150, 'breakeven_r': 1.0, 'trailing': False}).open_positions[0]
        self.assertEqual((pos['initial_sl'], pos['mgmt_be_trigger_r']), (98.5, 1.0))

    def test_agent_not_trading_live_keeps_its_own_stop(self):
        pos = self.entry(signal(sl=95.0, tp=120.0), promoted=False).open_positions[0]
        self.assertEqual(pos['initial_sl'], 95.0)
        self.assertNotIn('fixed_stop_points', pos)


class Overrides(unittest.TestCase):
    def test_fields_and_validation(self):
        f = am.position_fields(DASH, dict(side='BUY', entry_price=100.0, risk=5.0), {'breakeven_r': 1.0, 'trailing': False})
        self.assertEqual((f['mgmt_be_trigger_r'], f['mgmt_be_offset_points']), (1.0, 50.0))
        self.assertNotIn('mgmt_trail_activation_r', f)
        f = am.position_fields(DASH, dict(side='BUY', entry_price=100.0, risk=5.0), {'breakeven_r': None, 'trailing': True})
        self.assertNotIn('mgmt_be_trigger_r', f)
        self.assertEqual(f['mgmt_trail_activation_r'], 1.0)
        for bad in ({'breakeven_r': 0, 'trailing': False}, {'breakeven_r': 25, 'trailing': False},
                    {'breakeven_r': 1, 'trailing': 'no'}, {'tp': 1}, 'x',
                    {'stop_points': 0}, {'stop_points': True}, {'stop_points': '150'}, {'stop_points': float('nan')}):
            with self.assertRaises(ValueError):
                am.validate_override(bad)

    def test_save_and_clear(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'db.sqlite3')
        aid = LiveTestEngine(store).register(Stub(), 'XAUUSD', 'RUNNING').id
        with self.assertRaises(ValueError):
            am.save_override(store, 'NOPE|XAUUSD|1', {'breakeven_r': 1.0, 'trailing': False})
        am.save_override(store, aid, {'breakeven_r': 1.0, 'trailing': False})
        self.assertEqual(am.load_overrides(store), {aid: {'breakeven_r': 1.0, 'trailing': False}})
        am.save_override(store, aid, {'breakeven_r': 1.0, 'trailing': False, 'stop_points': 150})
        self.assertEqual(am.load_overrides(store)[aid]['stop_points'], 150.0)
        am.save_override(store, aid, None)
        self.assertEqual(am.load_overrides(store), {})


if __name__ == '__main__':
    unittest.main()
