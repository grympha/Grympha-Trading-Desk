"""Dashboard access: a licensed User sees only licensed tabs' data and can change only lots / risk /
position cap / hours / Telegram; Admin keeps everything. Enforced by the server, not just the page.
Also the licence -> live-agent sync on the User PC."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import dashboard_access as da
from dashboard_server import build_server
from dashboard_store import Store

USER = dict(role='user', acct=12345678, name='Ali', tabs=['overview', 'positions', 'ledger', 'trades', 'review',
                                                           'scout', 'monitor', 'settings'],
            agents=['IFVG|XAUUSD|x'], agent_rules={}, expires=9e9, licence_id='abc')
OWN = dict(USER, desk={'follow_admin': False})   # Admin unticked Follow my settings
ADMIN = dict(role='admin', tabs=['overview'], agents=None, name='Admin')


class Rules(unittest.TestCase):
    def test_gets(self):
        self.assertTrue(da.get_allowed(USER, '/api/market-scout'))
        self.assertTrue(da.get_allowed(USER, '/api/status'))
        for path in ('/api/live-test', '/api/live-test-trades', '/api/quant-agent', '/home', '/api/home', '/api/settings-advice', '/api/users'):
            self.assertFalse(da.get_allowed(USER, path), path)
        self.assertTrue(all(da.get_allowed(ADMIN, p) for p in ('/api/live-test', '/api/users', '/home')))

    def test_posts(self):
        for path in ('/api/controls', '/api/telegram-prefs', '/api/strategy-lots', '/api/portfolio-controls',
                     '/api/strategy-settings', '/api/pair-controls'):          # the last two are merged per User
            self.assertTrue(da.post_allowed(USER, path), path)
        for path in ('/api/agent-execution', '/api/agent-management',
                     '/api/live-test-control', '/api/quant-run', '/api/early-exit', '/api/bbma-tp-mode', '/api/users-issue'):
            self.assertFalse(da.post_allowed(USER, path), path)
        self.assertFalse(da.post_allowed(dict(role='none'), '/api/controls'))

    def test_live_test_post_needs_the_live_test_tab(self):
        self.assertTrue(da.post_allowed(dict(USER, tabs=['overview', 'livetest']), '/api/live-test-control'))
        self.assertTrue(da.post_allowed(dict(USER, tabs=['overview', 'livetest']), '/api/agent-execution'))
        self.assertFalse(da.post_allowed(dict(USER, tabs=['overview', 'livetest']), '/api/agent-management'))

    def test_user_controls_keep_admin_management(self):
        cur = dict(partial_enabled=True, trailing_enabled=True, risk_enabled=False, max_positions=8, pair_lots={'XAUUSD': 0.04})
        out = da.user_controls(cur, dict(partial_enabled=False, trailing_enabled=False, max_positions=4,
                                         pair_lots={'XAUUSD': 0.01}))
        self.assertEqual((out['partial_enabled'], out['trailing_enabled']), (True, True))      # Admin's
        self.assertEqual((out['max_positions'], out['pair_lots']), (4, {'XAUUSD': 0.01}))      # User's

    def test_user_sets_own_daily_target_also_when_following_admin(self):
        for follow in (False, True):
            out = da.user_controls(dict(daily_target=0.0, max_positions=8), dict(daily_target=25.0, max_positions=2), follow)
            self.assertEqual(out['daily_target'], 25.0, follow)
        self.assertEqual(out['max_positions'], 8)                                             # follow: Admin's cap

    def test_public_view(self):
        self.assertNotIn('users', da.public_view(USER)['tabs'])
        self.assertIn('users', da.public_view(ADMIN)['tabs'])


class Server(unittest.TestCase):
    def serve(self, access):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'db.sqlite3')
        server = build_server(self.store, 0, access=access)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        return f'http://127.0.0.1:{server.server_port}'

    def post(self, url, path, body):
        req = urllib.request.Request(url + path, data=json.dumps(body).encode(),
                                     headers={'Origin': url, 'Content-Type': 'application/json', 'X-Dashboard-Request': 'controls'})
        return urllib.request.urlopen(req)

    def code(self, fn):
        try:
            with fn() as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_user_is_refused_admin_requests(self):
        url = self.serve(USER)
        self.assertEqual(self.code(lambda: urllib.request.urlopen(url + '/api/live-test')), 403)
        self.assertEqual(self.code(lambda: urllib.request.urlopen(url + '/home')), 403)
        self.assertEqual(self.code(lambda: self.post(url, '/api/bbma-tp-mode', {'mode': 'structural'})), 403)
        self.assertEqual(self.code(lambda: self.post(url, '/api/agent-execution', {'agent_id': 'x', 'on': True})), 403)
        with urllib.request.urlopen(url + '/api/status') as r:
            access = json.load(r)['meta']['access']
        self.assertEqual((access['role'], access['acct']), ('user', 12345678))

    def test_trading_switch_and_close_all_requests_reach_the_desk(self):
        import trading_switch as ts
        url = self.serve(OWN)
        self.assertEqual(self.code(lambda: self.post(url, '/api/trading-switch', {'off': True})), 200)
        self.assertTrue(ts.is_off(self.store))
        self.assertEqual(self.code(lambda: self.post(url, '/api/trading-switch', {'off': False})), 200)
        self.assertFalse(ts.is_off(self.store))
        self.assertEqual(self.code(lambda: self.post(url, '/api/close-all', {})), 200)
        self.assertIsNotNone(ts.pending(self.store))
        self.assertEqual(self.code(lambda: self.post(url, '/api/user-trading', {'acct': '1', 'off': True})), 403)   # Admin only

    def test_user_controls_save_only_their_keys(self):
        from trade_controls import DEFAULTS, controls
        url = self.serve(OWN)
        body = dict(DEFAULTS, trailing_enabled=True, partial_enabled=True, max_positions=3)
        self.assertEqual(self.code(lambda: self.post(url, '/api/controls', body)), 200)
        saved = controls(self.store, {'trade_controls': {}})
        self.assertEqual(saved['max_positions'], 3)
        self.assertFalse(saved['trailing_enabled'])            # the User could not switch trailing on

    def test_following_admin_user_keeps_only_lots(self):
        from trade_controls import DEFAULTS, controls
        url = self.serve(USER)                                  # follow_admin is the default
        body = dict(DEFAULTS, max_positions=3, pair_lots={'XAUUSD': 0.05},
                    trade_windows={'BBMA': {'enabled': True, 'start': '01:00', 'end': '02:00'}})
        self.assertEqual(self.code(lambda: self.post(url, '/api/controls', body)), 200)
        saved = controls(self.store, {'trade_controls': {}})
        self.assertEqual(saved['pair_lots'], {'XAUUSD': 0.05})
        self.assertEqual(saved['max_positions'], DEFAULTS['max_positions'])   # Admin's, not 3
        self.assertFalse((saved['trade_windows'].get('BBMA') or {}).get('enabled'))
        self.assertEqual(self.code(lambda: self.post(url, '/api/pair-controls', {'BBMA': [], 'CONFLUENCE': [], 'ORB': []})), 403)
        self.assertEqual(self.code(lambda: self.post(url, '/api/strategy-settings', {})), 403)
        self.assertTrue(da.public_view(USER)['follow_admin'])
        self.assertFalse(da.public_view(OWN)['follow_admin'])

    def test_user_sets_lots_only_for_their_strategies_and_agents(self):
        from trade_controls import load_strategy_lots
        url = self.serve(dict(USER, strategies=['CONFLUENCE']))
        with self.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('agent_execution',?)", (json.dumps(
                {'IFVG|XAUUSD|x': {'label': 'IFVG', 'symbol': 'XAUUSD', 'ledger': 'AGENT:aaaa1111'}}),))
        lots = lambda owner: self.code(lambda: self.post(url, '/api/strategy-lots', {'strategy': owner, 'lots': {'XAUUSD': 0.02}}))
        self.assertEqual(lots('AGENT:aaaa1111'), 200)                 # their licensed agent
        self.assertEqual(lots('CONFLUENCE'), 200)                     # their licensed strategy
        self.assertEqual(lots('AGENT:bbbb2222'), 403)                 # not theirs
        self.assertEqual(lots('BBMA'), 403)
        self.assertEqual(set(load_strategy_lots(self.store)), {'AGENT:aaaa1111', 'CONFLUENCE'})

    def test_user_starts_pauses_and_promotes_agents_but_not_admins(self):
        from live_test import LiveTestEngine, ensure_default_agents
        access = dict(USER, tabs=USER['tabs'] + ['livetest'])
        url = self.serve(access)
        engine = LiveTestEngine(self.store, None)
        ensure_default_agents(engine, {})
        paper, live, other = [i for i, la in engine.agents.items() if not la.agent.strategy_id.startswith('LIVE_')][:3]
        copy = next(i for i, la in engine.agents.items() if la.agent.strategy_id.startswith('LIVE_'))
        access['agents'] = [live]
        with self.store.connect() as db:
            db.execute("UPDATE live_test_agents SET status='PAUSED'")
            db.execute("UPDATE live_test_agents SET status='RUNNING' WHERE id=?", (live,))
            db.execute("INSERT OR REPLACE INTO meta VALUES ('agent_execution',?)", (json.dumps({live: {'symbol': 'XAUUSD'}}),))

        def status(agent):
            with self.store.connect() as db:
                return db.execute('SELECT status FROM live_test_agents WHERE id=?', (agent,)).fetchone()['status']
        send = lambda **body: self.code(lambda: self.post(url, '/api/live-test-control', body))
        self.assertEqual((send(action='start', agent_id=paper), status(paper)), (200, 'RUNNING'))
        self.assertEqual((send(action='pause', agent_id=paper), status(paper)), (200, 'PAUSED'))
        self.assertEqual((send(action='pause', agent_id=live), status(live)), (403, 'RUNNING'))        # real money: Admin's
        for body in (dict(action='start_all'), dict(action='pause_all'), dict(action='register', strategy_id='CMS_SR_FLIP'),
                     dict(action='variant', agent_id=paper, variant={'breakeven_r': 1})):
            self.assertEqual(send(**body), 403, body)
        self.assertEqual((status(paper), status(other)), ('PAUSED', 'PAUSED'))

        import agent_execution
        promote = lambda agent, on: self.code(lambda: self.post(url, '/api/agent-execution', {'agent_id': agent, 'on': on}))
        self.assertEqual(promote(paper, True), 200)
        self.assertEqual(set(agent_execution.load(self.store)), {live, paper})
        self.assertEqual((send(action='start', agent_id=paper), status(paper)), (200, 'RUNNING'))      # still theirs
        self.assertEqual((send(action='pause', agent_id=paper), status(paper)), (200, 'PAUSED'))
        self.assertEqual((promote(live, False), promote(live, True)), (403, 403))                      # Admin's agent
        self.assertNotEqual(promote(copy, True), 200)                                                  # already trades as its strategy
        self.assertEqual(set(agent_execution.load(self.store)), {live, paper})
        agent_execution.sync_licence(self.store, [live], own=True)                                     # restart / licence update
        self.assertEqual((set(agent_execution.load(self.store)), status(paper)), ({live, paper}, 'PAUSED'))
        self.assertEqual(promote(paper, False), 200)
        agent_execution.sync_licence(self.store, [live], own=True)
        self.assertEqual(set(agent_execution.load(self.store)), {live})

    def test_admin_has_everything(self):
        url = self.serve(ADMIN)
        self.assertEqual(self.code(lambda: urllib.request.urlopen(url + '/api/live-test')), 200)
        with urllib.request.urlopen(url + '/api/status') as r:
            self.assertIn('users', json.load(r)['meta']['access']['tabs'])


class UserStrategyChoices(unittest.TestCase):
    """A User sets pairs on/off and the Confluence score / own hours per pair; nothing else."""
    def serve(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'db.sqlite3')
        with self.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('strategies',?)",
                       (json.dumps({s: {'symbols': ['XAUUSD', 'BTCUSD']} for s in ('BBMA', 'CONFLUENCE', 'ORB')}),))
        server = build_server(self.store, 0, access=dict(OWN, strategies=['CONFLUENCE']))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        return f'http://127.0.0.1:{server.server_port}'

    def post(self, url, path, body):
        req = urllib.request.Request(url + path, data=json.dumps(body).encode(),
                                     headers={'Origin': url, 'Content-Type': 'application/json', 'X-Dashboard-Request': 'controls'})
        with urllib.request.urlopen(req) as r:
            return r.status

    def choices(self):
        with self.store.connect() as db:
            return json.loads(db.execute("SELECT value FROM meta WHERE key=?", (da.CHOICES_KEY,)).fetchone()[0])

    def test_score_and_hours_only(self):
        import strategy_settings as ss
        url = self.serve()
        body = ss.load(self.store, {})
        body['confluence'].update(min_score=3, skip_extended_r=0, pair_scores={'XAUUSD': 5},
                                  pair_hours={'BTCUSD': {'start': '10:00', 'end': '19:00'}})
        body['bbma']['mhv'] = True
        self.assertEqual(self.post(url, '/api/strategy-settings', body), 200)
        got = ss.load(self.store, {})
        self.assertEqual(got['confluence']['pair_scores'], {'XAUUSD': 5})
        self.assertEqual(got['confluence']['pair_hours'], {'BTCUSD': {'start': '10:00', 'end': '19:00'}})
        self.assertEqual((got['confluence']['min_score'], got['confluence']['skip_extended_r']), (4, 1.5))   # Admin's
        self.assertFalse(got['bbma']['mhv'])
        self.assertEqual(self.choices()['pair_scores'], {'XAUUSD': 5})

    def test_pairs_of_licensed_strategies_only(self):
        from pair_controls import disabled_pairs
        url = self.serve()
        self.assertEqual(self.post(url, '/api/pair-controls', {'BBMA': [], 'CONFLUENCE': ['BTCUSD'], 'ORB': []}), 200)
        self.assertEqual(disabled_pairs(self.store), {'BBMA': ['XAUUSD', 'BTCUSD'], 'CONFLUENCE': ['BTCUSD'],
                                                      'ORB': ['XAUUSD', 'BTCUSD']})   # BBMA / ORB not licensed: stay off
        self.assertEqual(self.choices()['disabled_pairs'], {'CONFLUENCE': ['BTCUSD']})


class LicenceAgentSync(unittest.TestCase):
    def test_exactly_the_licensed_agents_trade_live_with_admin_rules(self):
        import agent_execution
        from live_test import LiveTestEngine, build_agent
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'db.sqlite3')
        eng = LiveTestEngine(store)
        a = eng.register(build_agent('INVERSE_FVG_RETEST', {}), 'XAUUSD', 'PAUSED')
        b = eng.register(build_agent('SNR_ZONES', {}), 'BTCUSD', 'RUNNING')
        agent_execution.set_enabled(store, b.id, True)              # switched on before; not licensed
        out = agent_execution.sync_licence(store, [a.id, 'GONE|XAUUSD|1'], {a.id: {'stop_points': 200}})
        self.assertEqual((out['on'], out['missing']), ([a.id], ['GONE|XAUUSD|1']))
        self.assertEqual(list(agent_execution.load(store)), [a.id])
        with store.connect() as db:
            self.assertEqual(db.execute('SELECT status FROM live_test_agents WHERE id=?', (a.id,)).fetchone()[0], 'RUNNING')
            rules = json.loads(db.execute("SELECT value FROM meta WHERE key='agent_management'").fetchone()[0])
        self.assertEqual(rules, {a.id: {'stop_points': 200.0}})


    def test_user_agents_stop_when_admin_takes_the_live_test_tab_away(self):
        import agent_execution
        from live_test import LiveTestEngine, build_agent
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'db.sqlite3')
        a = LiveTestEngine(store).register(build_agent('SNR_ZONES', {}), 'BTCUSD', 'RUNNING')
        agent_execution.set_enabled(store, a.id, True, own=True)
        with store.connect() as db:                                 # another choice is kept
            row = json.loads(db.execute('SELECT value FROM meta WHERE key=?', (da.CHOICES_KEY,)).fetchone()[0])
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (da.CHOICES_KEY, json.dumps(dict(row, pair_scores={'XAUUSD': 5}))))
        out = agent_execution.sync_licence(store, ['GONE|XAUUSD|1'], own=True)
        self.assertEqual((out['on'], out['missing']), ([a.id], ['GONE|XAUUSD|1']))
        agent_execution.sync_licence(store, [])
        self.assertEqual(agent_execution.load(store), {})
        self.assertEqual(agent_execution.sync_licence(store, [], own=True)['on'], [])   # tab back: not live again by itself
        with store.connect() as db:
            self.assertEqual(json.loads(db.execute('SELECT value FROM meta WHERE key=?', (da.CHOICES_KEY,)).fetchone()[0])['pair_scores'], {'XAUUSD': 5})


class LicenceDeskSettings(unittest.TestCase):
    """BBMA / Confluence / ORB on a User PC follow the Admin's settings carried in the licence."""
    def store(self, symbols):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        st = Store(Path(tmp.name) / 'db.sqlite3')
        with st.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('strategies',?)",
                       (json.dumps({s: {'symbols': symbols} for s in ('BBMA', 'CONFLUENCE', 'ORB')}),))
        return st

    def test_snapshot_then_apply(self):
        import licence_apply as la
        import strategy_settings as ss
        from pair_controls import save as save_pairs
        from trade_controls import DEFAULTS, controls
        admin = self.store(['XAUUSD', 'EURUSD', 'BTCUSD'])
        cfg = {'trade_controls': {}}
        cur = ss.load(admin, cfg)
        cur['confluence']['pair_scores'] = {'XAUUSD': 3}
        cur['orb']['trade'] = True
        ss.save(admin, cur)
        save_pairs(admin, {'BBMA': ['EURUSD'], 'CONFLUENCE': ['EURUSD', 'BTCUSD'], 'ORB': []})
        with admin.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('trade_controls',?)",
                       (json.dumps(dict(DEFAULTS, trailing_enabled=True, partial_enabled=True, max_positions=8)),))
        desk = dict(la.snapshot(admin, cfg), follow_admin=False)

        user = self.store(['XAUUSD', 'EURUSD'])                     # the User's config lacks BTCUSD
        with user.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('trade_controls',?)", (json.dumps(dict(DEFAULTS, max_positions=3)),))
        out = la.apply(user, cfg, ['BBMA', 'CONFLUENCE'], desk)
        self.assertEqual(out['pairs_on'], {'BBMA': ['XAUUSD'], 'CONFLUENCE': ['XAUUSD'], 'ORB': []})
        got = ss.load(user, cfg)
        self.assertEqual(got['confluence']['pair_scores'], {'XAUUSD': 3})
        self.assertFalse(got['orb']['trade'])                       # ORB not licensed
        c = controls(user, cfg)
        self.assertTrue(c['trailing_enabled'] and c['partial_enabled'])   # Admin's management
        self.assertEqual(c['max_positions'], 3)                      # the User's own cap kept

    def test_user_choices_survive_a_licence_update(self):
        import licence_apply as la
        import strategy_settings as ss
        user = self.store(['XAUUSD', 'EURUSD'])
        cur = ss.load(user, {})
        cur['confluence']['pair_scores'] = {'XAUUSD': 4}
        desk = dict(strategy_settings=dict(cur, confluence=dict(cur['confluence'], min_score=3, pair_scores={'XAUUSD': 3})),
                    disabled_pairs={'CONFLUENCE': ['EURUSD']}, follow_admin=False)
        with user.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (da.CHOICES_KEY, json.dumps(
                {'pair_scores': {'XAUUSD': 5}, 'disabled_pairs': {'CONFLUENCE': ['XAUUSD']}})))
        out = la.apply(user, {}, ['CONFLUENCE'], desk)
        got = ss.load(user, {})
        self.assertEqual((got['confluence']['min_score'], got['confluence']['pair_scores']), (3, {'XAUUSD': 5}))
        self.assertEqual(out['pairs_on']['CONFLUENCE'], ['EURUSD'])     # the User's on/off, not Admin's

    def test_bbma_own_hours_are_a_user_choice_when_bbma_licensed(self):
        import licence_apply as la
        import strategy_settings as ss
        cur = ss.load(None, {})
        body = json.loads(json.dumps(cur)); body['bbma']['pair_hours'] = {'XAUUSD': {'start': '20:00', 'end': '11:00'}}
        merged, choices = da.user_strategy_settings(cur, body, ['BBMA'])
        self.assertEqual(merged['bbma']['pair_hours'], {'XAUUSD': {'start': '20:00', 'end': '11:00'}})
        self.assertEqual(choices, {'bbma_pair_hours': {'XAUUSD': {'start': '20:00', 'end': '11:00'}}})
        merged, choices = da.user_strategy_settings(cur, body, ['CONFLUENCE'])      # BBMA not licensed: ignored
        self.assertNotIn('pair_hours', merged['bbma']); self.assertNotIn('bbma_pair_hours', choices)
        user = self.store(['XAUUSD'])
        with user.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (da.CHOICES_KEY, json.dumps(
                {'bbma_pair_hours': {'XAUUSD': {'start': '20:00', 'end': '11:00'}}})))
        la.apply(user, {}, ['BBMA'], dict(strategy_settings=cur, follow_admin=False))
        self.assertEqual(ss.load(user, {})['bbma']['pair_hours'], {'XAUUSD': {'start': '20:00', 'end': '11:00'}})
        la.apply(user, {}, ['CONFLUENCE'], dict(strategy_settings=cur, follow_admin=False))           # licence drops BBMA
        self.assertNotIn('pair_hours', ss.load(user, {})['bbma'])

    def test_follow_admin_ignores_user_picks_and_takes_admin_hours(self):
        import licence_apply as la
        import strategy_settings as ss
        from trade_controls import DEFAULTS, controls
        admin = self.store(['XAUUSD', 'EURUSD'])
        win = {'CONFLUENCE': {'enabled': True, 'start': '03:00', 'end': '21:00'}}
        with admin.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('trade_controls',?)",
                       (json.dumps(dict(DEFAULTS, max_positions=8, trade_windows=win)),))
        desk = dict(la.snapshot(admin, {}), disabled_pairs={'CONFLUENCE': ['EURUSD']})   # no follow_admin key = follow
        user = self.store(['XAUUSD', 'EURUSD'])
        with user.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('trade_controls',?)",
                       (json.dumps(dict(DEFAULTS, max_positions=3, pair_lots={'XAUUSD': 0.07})),))
            db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (da.CHOICES_KEY, json.dumps(
                {'pair_scores': {'XAUUSD': 5}, 'disabled_pairs': {'CONFLUENCE': ['XAUUSD']}})))
        out = la.apply(user, {}, ['CONFLUENCE'], desk)
        self.assertEqual(out['pairs_on']['CONFLUENCE'], ['XAUUSD'])           # Admin's on/off
        self.assertNotEqual(ss.load(user, {})['confluence'].get('pair_scores'), {'XAUUSD': 5})
        c = controls(user, {})
        self.assertEqual((c['max_positions'], c['trade_windows']['CONFLUENCE']['start']), (8, '03:00'))
        self.assertEqual(c['pair_lots'], {'XAUUSD': 0.07})                     # the User's lot size kept

    def test_no_strategies_switches_every_pair_off(self):
        import licence_apply as la
        user = self.store(['XAUUSD'])
        out = la.apply(user, {}, [], {})
        self.assertEqual(out['pairs_on'], {'BBMA': [], 'CONFLUENCE': [], 'ORB': []})


if __name__ == '__main__':
    unittest.main()
