import calendar
import json
import unittest

import live_test
import live_test_variant as lv


class Module(unittest.TestCase):
    def test_normalise_drops_own_and_validates(self):
        self.assertEqual(lv.normalise({'breakeven': 'own', 'trailing': {'start_r': 1, 'distance_r': 1}}),
                         {'trailing': {'start_r': 1.0, 'distance_r': 1.0}})
        for bad in ({}, {'breakeven': {'r': 0, 'offset_points': 0}}, {'stop_points': 0},
                    {'window': {'start': '10:00', 'end': '10:00'}}, {'partial': 1},
                    {'trailing': {'start_r': 11, 'distance_r': 1}}, {'breakeven': 'maybe'}):
            with self.assertRaises(ValueError, msg=bad):
                lv.normalise(bad)

    def test_make_config_replaces_old_variant(self):
        base = {'a': 1, 'variant': 'BASELINE', 'variant_rules': {'stop_points': 100.0}}
        cfg = lv.make_config(base, {'trailing': 'off'})
        self.assertEqual(cfg, {'a': 1, 'variant': 'BASELINE', 'variant_rules': {'trailing': 'off'}})
        self.assertEqual(base['variant_rules'], {'stop_points': 100.0})
        ids = {live_test.config_id(base), live_test.config_id(cfg), live_test.config_id({'a': 1})}
        self.assertEqual(len(ids), 3)

    def test_apply_exits_three_choices(self):
        start = {'be_trigger_r': 1, 'be_offset_points': 50, 'be_on_partial': True,
                 'trail_activation_r': 1, 'trail_distance_r': 1}
        pos = dict(start)
        lv.apply_exits(pos, {})
        self.assertEqual(pos, start)
        pos = dict(start)
        lv.apply_exits(pos, {'breakeven': 'off', 'trailing': 'off'})
        self.assertFalse(set(start) & set(pos))
        pos = dict(start)
        lv.apply_exits(pos, {'breakeven': {'r': 2.0, 'offset_points': 10.0},
                             'trailing': {'start_r': 1.5, 'distance_r': 0.5}})
        self.assertEqual(pos['be_trigger_r'], 2.0)
        self.assertEqual(pos['be_offset_points'], 10.0)
        self.assertIs(pos['be_on_partial'], False)
        self.assertEqual(pos['trail_activation_r'], 1.5)
        self.assertEqual(pos['trail_distance_r'], 0.5)

    def test_entry_block_window_crossing_midnight(self):
        v = {'window': {'start': '22:00', 'end': '03:00'}}
        late = calendar.timegm((2026, 12, 8, 23, 30, 0))
        noon = calendar.timegm((2026, 12, 8, 12, 0, 0))
        self.assertIsNone(lv.entry_block(v, late, 0))
        self.assertEqual(lv.entry_block(v, noon, 0)[0], 'OUTSIDE_TRADE_WINDOW')
        self.assertIsNone(lv.entry_block(v, noon, 11))  # 23:00 server time
        self.assertIsNone(lv.entry_block({}, noon, 0))

    def test_describe(self):
        v = {'breakeven': {'r': 1.0, 'offset_points': 0.0}, 'trailing': 'off', 'stop_points': 300.0,
             'window': {'start': '03:00', 'end': '21:00'}}
        self.assertEqual(lv.describe(v), 'BE 1R, no trail, stop 300 pt, 03:00–21:00')
        self.assertEqual(lv.describe({'breakeven': 'off', 'trailing': {'start_r': 1.0, 'distance_r': 1.0}}),
                         'no BE, trail 1R/1R')

    def test_is_variant(self):
        self.assertTrue(lv.is_variant({'variant_rules': {'trailing': 'off'}}))
        self.assertFalse(lv.is_variant({'variant': 'SWEEP_REQUIRED'}))  # IFVG's own setting
        self.assertFalse(lv.is_variant({}))
        self.assertFalse(lv.is_variant(None))


class FakeManagement:
    """Promoted-agent dashboard hooks: a variant must ignore all three."""

    def __call__(self, aid, pos):
        return {'mgmt_trail_activation_r': 9.0}

    def entry_block(self, aid, now):
        return ('OUTSIDE_TRADE_WINDOW', 'dashboard hours')

    def entry_signal(self, aid, signal, quote):
        return signal, None


class EngineVariant(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from test_live_test import FakeMT5, h1_bars, in_session_now
        from market_data import ReadOnlyMarketData
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'db.sqlite3')
        self.now, hour = in_session_now()
        self.mt5 = FakeMT5(h1_bars(self.now, 2000.0, 1998.0))
        self.md = ReadOnlyMarketData(self.mt5, {'max_tick_age_seconds': 60})
        self.base = {'session_open_hour': hour, 'tp_points': 600, 'sl_buffer_points': 50, 'max_sl_points': 800}
        self.sid = live_test.PrevCandleBreakoutH1.strategy_id

    def _breakout(self, eng):
        self.mt5.set_quote(1999.0, 1999.2, self.now); eng.run(self.md, self.now)
        self.mt5.set_quote(2000.5, 2000.7, self.now + 1); eng.run(self.md, self.now + 1)

    def test_label_suffix(self):
        agent = live_test.build_agent('B6_GUIDE', lv.make_config({}, {'trailing': 'off'}))
        self.assertTrue(agent.label().endswith(' · variant: no trail'), agent.label())
        plain = live_test.build_agent('B6_GUIDE', {})
        self.assertNotIn('variant:', plain.label())

    def test_variant_ignores_dashboard_management(self):
        eng = live_test.LiveTestEngine(self.store, management=FakeManagement())
        var = eng.register(live_test.build_agent(self.sid, lv.make_config(
            self.base, {'trailing': {'start_r': 1.5, 'distance_r': 0.5}})), 'XAUUSD', 'RUNNING')
        plain = eng.register(live_test.build_agent(self.sid, self.base), 'XAUUSD', 'RUNNING')
        self._breakout(eng)
        self.assertEqual(len(var.open_positions), 1)
        pos = var.open_positions[0]
        self.assertNotIn('mgmt_trail_activation_r', pos)
        self.assertEqual(pos['trail_activation_r'], 1.5)
        self.assertEqual(plain.open_positions, [])          # the dashboard hours block the promoted twin

    def test_variant_hours_block_entries(self):
        import datetime
        h = datetime.datetime.utcfromtimestamp(self.now).hour
        win = {'start': f'{(h + 2) % 24:02d}:00', 'end': f'{(h + 4) % 24:02d}:00'}
        eng = live_test.LiveTestEngine(self.store)
        var = eng.register(live_test.build_agent(self.sid, lv.make_config(self.base, {'window': win})),
                           'XAUUSD', 'RUNNING')
        self._breakout(eng)
        self.assertEqual(var.open_positions, [])
        with self.store.connect() as db:
            reasons = [json.loads(r[0]).get('reason') for r in
                       db.execute('SELECT payload FROM live_test_signals WHERE agent_id=?', (var.id,))]
        self.assertIn('OUTSIDE_TRADE_WINDOW', reasons)

    def test_sync_picks_up_new_variant_row(self):
        eng = live_test.LiveTestEngine(self.store)
        eng.register(live_test.build_agent(self.sid, self.base), 'XAUUSD', 'RUNNING')
        other = live_test.LiveTestEngine(self.store)        # the dashboard server's own engine
        var = other.register(live_test.build_agent(self.sid, lv.make_config(self.base, {'trailing': 'off'})),
                             'XAUUSD', 'RUNNING')
        eng._sync()
        self.assertIn(var.id, eng.agents)
        self.assertEqual(len(eng.agents), 2)

    def test_replace_versions_keeps_variants(self):
        eng = live_test.LiveTestEngine(self.store)
        base = live_test.build_agent('B6_GUIDE', {})
        var = eng.register(live_test.build_agent('B6_GUIDE', lv.make_config(base.config, {'trailing': 'off'})),
                           'XAUUSD', 'RUNNING')
        live_test.replace_versions(eng, 'B6_GUIDE', [(base, 'XAUUSD')])
        with self.store.connect() as db:
            status = db.execute('SELECT status FROM live_test_agents WHERE id=?', (var.id,)).fetchone()[0]
        self.assertEqual(status, 'RUNNING')
        self.assertIn(var.id, eng.agents)

    def test_quant_replay_applies_variant(self):
        import quant_agent
        eng = quant_agent.ReplayEngine(management=FakeManagement())
        agent = live_test.build_agent(self.sid, lv.make_config(self.base, {'breakeven': 'off',
                                                                         'trailing': {'start_r': 2.0, 'distance_r': 1.0}}))
        la = live_test.LiveAgent(agent, 'XAUUSD', 'RUNNING')
        eng.agents[la.id] = la
        self.mt5.set_quote(1999.0, 1999.2, self.now); eng._run_agent(la, self.md, self.now)
        self.mt5.set_quote(2000.5, 2000.7, self.now + 1); eng._run_agent(la, self.md, self.now + 1)
        self.assertEqual(len(la.open_positions), 1)
        self.assertEqual(la.open_positions[0]['trail_activation_r'], 2.0)
        self.assertNotIn('mgmt_trail_activation_r', la.open_positions[0])


class ServerVariant(unittest.TestCase):
    def serve(self, access=None):
        import tempfile
        import threading
        from pathlib import Path
        from dashboard_server import build_server
        from dashboard_store import Store
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'db.sqlite3')
        server = build_server(self.store, 0, access=access)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        self.url = f'http://127.0.0.1:{server.server_port}'
        eng = live_test.LiveTestEngine(self.store)
        self.base = eng.register(live_test.build_agent('B6_GUIDE', {}), 'XAUUSD', 'PAUSED')

    def post(self, path, body):
        import urllib.error
        import urllib.request
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode(),
                                     headers={'Origin': self.url, 'Content-Type': 'application/json',
                                              'X-Dashboard-Request': 'controls'})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def variant(self, rules, agent_id=None):
        return self.post('/api/live-test-control', {'action': 'variant', 'agent_id': agent_id or self.base.id,
                                                    'variant': rules})

    def test_create_and_duplicate(self):
        self.serve()
        code, text = self.variant({'trailing': 'off'})
        self.assertEqual(code, 200, text)
        out = json.loads(text)
        self.assertTrue(out['label'].endswith(' · variant: no trail'))
        with self.store.connect() as db:
            row = db.execute('SELECT status, config FROM live_test_agents WHERE id=?', (out['agent_id'],)).fetchone()
        self.assertEqual(row['status'], 'RUNNING')
        self.assertEqual(json.loads(row['config'])['variant_rules'], {'trailing': 'off'})
        self.assertEqual(self.variant({'trailing': 'off'})[0], 409)
        self.assertEqual(self.variant({'stop_points': 300}, out['agent_id'])[0], 200)   # variant of a variant

    def test_live_strategy_refused(self):
        self.serve()
        agent = live_test.build_agent('LIVE_ORB', {})
        if agent is None:
            self.skipTest('LIVE_ORB agent unavailable')
        la = live_test.LiveTestEngine(self.store).register(agent, 'XAUUSD', 'PAUSED')
        self.assertEqual(self.variant({'trailing': 'off'}, la.id)[0], 400)

    def test_bad_range_refused(self):
        self.serve()
        code, text = self.variant({'stop_points': 0})
        self.assertEqual(code, 400)
        self.assertIn('Fixed stop', text)
        self.assertEqual(self.variant({'trailing': 'off'}, 'nope|XAUUSD|x')[0], 400)

    def test_limit(self):
        self.serve()
        with self.store.connect() as db:
            db.executemany("INSERT INTO live_test_agents(id,strategy_id,symbol,config_id,config,status,state,updated) "
                           "VALUES (?,?,?,?,?,?,?,?)",
                           [(f'B6_GUIDE|XAUUSD|v{i}', 'B6_GUIDE', 'XAUUSD', f'v{i}',
                             json.dumps({'variant_rules': {'stop_points': i + 1}}), 'PAUSED', '{}', '')
                            for i in range(100)])
        self.assertEqual(self.variant({'trailing': 'off'})[0], 409)

    def test_user_gets_403(self):
        from test_dashboard_access import USER
        self.serve(USER)
        self.assertEqual(self.variant({'trailing': 'off'})[0], 403)

    def test_users_licence_list_leaves_out_variants(self):
        # a variant exists only in the Admin's database, so a User licence can't carry it
        import urllib.request
        import agent_execution
        self.serve()
        out = json.loads(self.variant({'trailing': 'off'})[1])
        agent_execution.set_enabled(self.store, out['agent_id'], True)
        agent_execution.set_enabled(self.store, self.base.id, True)
        with urllib.request.urlopen(self.url + '/api/users') as r:
            ids = [a['id'] for a in json.load(r)['agents']]
        self.assertIn(self.base.id, ids)
        self.assertNotIn(out['agent_id'], ids)

    def test_agent_management_refuses_variant(self):
        self.serve()
        out = json.loads(self.variant({'trailing': 'off'})[1])
        code, text = self.post('/api/agent-management', {'agent_id': out['agent_id'], 'management': {}})
        self.assertEqual(code, 400)
        self.assertIn('fixed', text)


if __name__ == '__main__':
    unittest.main()
