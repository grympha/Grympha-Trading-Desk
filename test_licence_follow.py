"""Follow-my-list licences: Admin's desk (live strategies, Trade live agents, exit rules, settings) is
copied into every 'follows your settings' licence automatically, keeping password and end date."""
import json
import tempfile
import unittest
from pathlib import Path

import licence as L
import licence_follow as F

NOW = 1_800_000_000


class Follow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        L.init_admin(self.root)
        self.pushed = []

    def publish(self, root, lic):
        self.pushed.append(lic)
        return dict(ok=True, message='pushed')

    def issue(self, acct=11112222, follow=True, days=30):
        return L.issue(acct, 'Ali', 'Temp1234', agents=['OLD|XAUUSD|x'], strategies=['BBMA'],
                       desk=dict(strategy_settings={'a': 1}, follow_admin=follow), days=days, now=NOW, root=self.root)

    def want(self, **kw):
        return dict(dict(strategies=['BBMA', 'CONFLUENCE', 'ORB'], agents=['NEW|AUDJPY|y'],
                         agent_rules={'NEW|AUDJPY|y': {'breakeven_r': 1.0}},
                         desk=dict(strategy_settings={'a': 2}, follow_admin=True)), **kw)

    def test_follow_licence_takes_admin_list_and_keeps_password_and_end_date(self):
        old = self.issue()
        done = F.refresh(self.want(), root=self.root, publish=self.publish, now=NOW + 60)
        self.assertEqual(done, ['11112222'])
        new = L.current(11112222, self.root)
        self.assertEqual(new['agents'], ['NEW|AUDJPY|y'])
        self.assertEqual(new['strategies'], ['BBMA', 'CONFLUENCE', 'ORB'])
        self.assertEqual(new['agent_rules'], {'NEW|AUDJPY|y': {'breakeven_r': 1.0}})
        self.assertEqual(new['desk']['strategy_settings'], {'a': 2})
        for k in ('licence_id', 'pw', 'expires', 'sync', 'tabs', 'name', 'must_change'):
            self.assertEqual(new[k], old[k], k)
        self.assertGreater(new['issued'], old['issued'])
        self.assertEqual(len(self.pushed), 1)
        self.assertTrue(L.issued(self.root)['11112222']['published'])

    def test_nothing_changed_nothing_published(self):
        self.issue()
        F.refresh(self.want(), root=self.root, publish=self.publish, now=NOW + 60)
        self.assertEqual(F.refresh(self.want(), root=self.root, publish=self.publish, now=NOW + 120), [])
        self.assertEqual(len(self.pushed), 1)

    def test_own_settings_licence_is_left_alone(self):
        self.issue(follow=False)
        self.assertEqual(F.refresh(self.want(), root=self.root, publish=self.publish, now=NOW + 60), [])
        self.assertEqual(L.current(11112222, self.root)['agents'], ['OLD|XAUUSD|x'])

    def test_expired_licence_is_skipped(self):
        self.issue(days=1)
        self.assertEqual(F.refresh(self.want(), root=self.root, publish=self.publish, now=NOW + 2 * 86400), [])

    def test_report_target_reaches_follow_and_own_settings_licences(self):
        self.issue(acct=11112222, follow=True)
        self.issue(acct=33334444, follow=False)
        F.refresh(self.want(), root=self.root, publish=self.publish, now=NOW + 60)
        (self.root / 'admin' / 'report.json').write_text(json.dumps(dict(repo='me/reports', token='t0k')), encoding='utf-8')
        done = F.refresh(self.want(), root=self.root, publish=self.publish, now=NOW + 120)
        self.assertEqual(sorted(done), ['11112222', '33334444'])
        own = L.current(33334444, self.root)
        self.assertEqual(own['report'], dict(repo='me/reports', token='t0k'))
        self.assertEqual(own['agents'], ['OLD|XAUUSD|x'])                 # own list kept
        self.assertIs(L.issued(self.root)['33334444']['follow_admin'], False)
        self.assertEqual(L.current(11112222, self.root)['report'], dict(repo='me/reports', token='t0k'))
        self.assertEqual(F.refresh(self.want(), root=self.root, publish=self.publish, now=NOW + 180), [])

    def test_desired_reads_the_trade_live_agents_and_their_rules(self):
        from dashboard_store import Store
        import agent_execution, agent_management
        store = Store(self.root / 'db.sqlite3')
        with store.connect() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',
                       (agent_execution.KEY, json.dumps({'A|XAUUSD|1': {}, 'B|AUDJPY|2': {}})))
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)',
                       (agent_management.KEY, json.dumps({'A|XAUUSD|1': {'breakeven_r': 1.0}, 'C|X|3': {'breakeven_r': 2.0}})))
        want = F.desired(store, {})
        self.assertEqual(want['agents'], ['A|XAUUSD|1', 'B|AUDJPY|2'])
        self.assertEqual(set(want['agent_rules']), {'A|XAUUSD|1'})
        self.assertEqual(want['strategies'], ['BBMA', 'CONFLUENCE', 'ORB'])
        self.assertIs(want['desk']['follow_admin'], True)


if __name__ == '__main__':
    unittest.main()
