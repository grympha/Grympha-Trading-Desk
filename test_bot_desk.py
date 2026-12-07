import json
import tempfile
import unittest
from pathlib import Path

import bot_desk
from dashboard_store import Store


class BotDeskTest(unittest.TestCase):
    def setUp(self):
        bot_desk._cache.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'd.sqlite3')
        with self.store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS demo_orders (key TEXT PRIMARY KEY, account_hash TEXT, setup_key TEXT, '
                       'strategy TEXT, symbol TEXT, created REAL, updated REAL, status TEXT, payload TEXT)')

    def tearDown(self):
        self.tmp.cleanup()

    def _order(self, key, status, payload, updated):
        with self.store.connect() as db:
            db.execute('INSERT INTO demo_orders VALUES (?,?,?,?,?,?,?,?,?)',
                       (key, 'a', key, 'CONFLUENCE', 'XAUUSD', updated, updated, status, json.dumps(payload)))

    def test_empty_desk_still_builds(self):
        d = bot_desk.build(self.store, now=1000.0)
        self.assertEqual(d['log'], [])
        self.assertEqual(d['orders']['open'], 0)
        self.assertIn('risk', d)

    def test_orders_become_trader_risk_and_gate_steps(self):
        self._order('o1', 'CLOSED', dict(tag='Conf #1', side='BUY', volume=0.01, submitted_epoch=100,
                                         exit_epoch=200, realised=-3.5), 200)
        self._order('o2', 'BLOCKED_NEWS', dict(tag='Conf #2', created=300), 300)
        self._order('o3', 'BLOCKED', dict(tag='Conf #3', created=400), 400)
        self._order('o4', 'OPEN', dict(tag='Conf #4', side='SELL', volume=0.02, submitted_epoch=500), 500)
        d = bot_desk.build(self.store, now=1000.0)
        self.assertEqual(d['orders']['open'], 1)
        self.assertEqual([e['who'] for e in d['log']], ['trader', 'gate', 'risk', 'trader', 'trader'])
        self.assertIn('news pause', d['log'][2]['text'])
        self.assertIn('-3.50 USD', d['log'][3]['text'])
        self.assertIn('USD · Conf', d['log'][3]['text'])          # whose trade closed, without the #id
        self.assertEqual(d['last_action']['trader'], 500)

    def test_close_time_moves_from_mt5_clock_to_real_time(self):
        self._order('o1', 'CLOSED', dict(side='BUY', volume=0.01, submitted_epoch=10000,
                                         exit_epoch=17200, realised=1.0), 100)
        d = bot_desk.build(self.store, now=20000.0, mt5_offset=2)
        self.assertEqual([e['t'] for e in d['log']], [10000, 10000])  # closed at once, MT5 wall time 2 h ahead

    def test_only_the_current_account_counts(self):
        self._order('old', 'OPEN', dict(side='BUY', volume=0.01, submitted_epoch=50), 50)
        with self.store.connect() as db:
            db.execute("UPDATE demo_orders SET account_hash='old' WHERE key='old'")
            db.execute("INSERT OR REPLACE INTO meta VALUES ('demo_scope', ?)", (json.dumps('a'),))
        self._order('new', 'OPEN', dict(side='SELL', volume=0.02, submitted_epoch=60), 60)
        d = bot_desk.build(self.store, now=1000.0)
        self.assertEqual(d['orders']['open'], 1)
        self.assertEqual(len(d['log']), 1)

    def test_build_is_cached_briefly(self):
        first = bot_desk.build(self.store, now=1000.0)
        self._order('o9', 'OPEN', dict(side='BUY', volume=0.01, submitted_epoch=900), 900)
        self.assertIs(bot_desk.build(self.store, now=1005.0), first)
        self.assertEqual(bot_desk.build(self.store, now=1000.0 + bot_desk.CACHE_SECONDS + 1)['orders']['open'], 1)

    def test_read_only_module(self):
        src = Path(bot_desk.__file__).read_text(encoding='utf-8')
        for word in ('INSERT', 'UPDATE ', 'DELETE', 'order_send', 'agent_execution.save'):
            self.assertNotIn(word, src)


if __name__ == '__main__':
    unittest.main()
