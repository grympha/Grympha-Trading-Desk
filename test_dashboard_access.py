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
ADMIN = dict(role='admin', tabs=['overview'], agents=None, name='Admin')


class Rules(unittest.TestCase):
    def test_gets(self):
        self.assertTrue(da.get_allowed(USER, '/api/market-scout'))
        self.assertTrue(da.get_allowed(USER, '/api/status'))
        for path in ('/api/live-test', '/api/quant-agent', '/api/replay', '/home', '/api/home', '/api/settings-advice', '/api/users'):
            self.assertFalse(da.get_allowed(USER, path), path)
        self.assertTrue(all(da.get_allowed(ADMIN, p) for p in ('/api/live-test', '/api/users', '/home')))

    def test_posts(self):
        for path in ('/api/controls', '/api/telegram-prefs', '/api/strategy-lots', '/api/portfolio-controls'):
            self.assertTrue(da.post_allowed(USER, path), path)
        for path in ('/api/strategy-settings', '/api/pair-controls', '/api/agent-execution', '/api/agent-management',
                     '/api/live-test-control', '/api/quant-run', '/api/early-exit', '/api/bbma-tp-mode', '/api/users-issue'):
            self.assertFalse(da.post_allowed(USER, path), path)
        self.assertFalse(da.post_allowed(dict(role='none'), '/api/controls'))

    def test_user_controls_keep_admin_management(self):
        cur = dict(partial_enabled=True, trailing_enabled=True, risk_enabled=False, max_positions=8, pair_lots={'XAUUSD': 0.04})
        out = da.user_controls(cur, dict(partial_enabled=False, trailing_enabled=False, max_positions=4,
                                         pair_lots={'XAUUSD': 0.01}))
        self.assertEqual((out['partial_enabled'], out['trailing_enabled']), (True, True))      # Admin's
        self.assertEqual((out['max_positions'], out['pair_lots']), (4, {'XAUUSD': 0.01}))      # User's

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
        self.assertEqual(self.code(lambda: self.post(url, '/api/strategy-settings', {})), 403)
        self.assertEqual(self.code(lambda: self.post(url, '/api/agent-execution', {'agent_id': 'x', 'on': True})), 403)
        with urllib.request.urlopen(url + '/api/status') as r:
            access = json.load(r)['meta']['access']
        self.assertEqual((access['role'], access['acct']), ('user', 12345678))

    def test_user_controls_save_only_their_keys(self):
        from trade_controls import DEFAULTS, controls
        url = self.serve(USER)
        body = dict(DEFAULTS, trailing_enabled=True, partial_enabled=True, max_positions=3)
        self.assertEqual(self.code(lambda: self.post(url, '/api/controls', body)), 200)
        saved = controls(self.store, {'trade_controls': {}})
        self.assertEqual(saved['max_positions'], 3)
        self.assertFalse(saved['trailing_enabled'])            # the User could not switch trailing on

    def test_admin_has_everything(self):
        url = self.serve(ADMIN)
        self.assertEqual(self.code(lambda: urllib.request.urlopen(url + '/api/live-test')), 200)
        with urllib.request.urlopen(url + '/api/status') as r:
            self.assertIn('users', json.load(r)['meta']['access']['tabs'])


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
        desk = la.snapshot(admin, cfg)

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

    def test_no_strategies_switches_every_pair_off(self):
        import licence_apply as la
        user = self.store(['XAUUSD'])
        out = la.apply(user, {}, [], {})
        self.assertEqual(out['pairs_on'], {'BBMA': [], 'CONFLUENCE': [], 'ORB': []})


if __name__ == '__main__':
    unittest.main()
