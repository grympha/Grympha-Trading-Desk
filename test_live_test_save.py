"""LiveTestEngine._save_agent skips rows whose only change is the latest price time (refreshed once a minute)."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dashboard_store import Store
from live_test import LiveTestEngine, LiveAgent, build_agent


class SaveAgent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.eng = LiveTestEngine(Store(Path(self.tmp.name) / 'db.sqlite3'))
        self.la = LiveAgent(build_agent('CMS_SSR', {}), 'AUDUSD')

    def tearDown(self):
        self.tmp.cleanup()

    def updated(self):
        with self.eng.store.connect() as db:
            return db.execute('SELECT updated FROM live_test_agents WHERE id=?', (self.la.id,)).fetchone()[0]

    def save_at(self, t):
        with patch('live_test.time.time', return_value=t):
            self.eng._save_agent(self.la)

    def test_unchanged_agent_written_once_a_minute(self):
        self.la.last_tick_epoch = 1; self.save_at(1000)
        self.la.last_tick_epoch = 2; self.save_at(1015)
        self.assertEqual(self.updated(), 1000)                 # only the price time moved: skipped
        self.la.last_tick_epoch = 3; self.save_at(1061)
        self.assertEqual(self.updated(), 1061)                 # a minute on: refreshed

    def test_any_real_change_is_written_at_once(self):
        self.save_at(1000)
        self.la.state['armed'] = True; self.save_at(1005)
        self.assertEqual(self.updated(), 1005)
        self.la.status = 'RUNNING'; self.save_at(1010)
        self.assertEqual(self.updated(), 1010)
        self.la.last_signal = {'side': 'BUY'}; self.save_at(1012)
        self.assertEqual(self.updated(), 1012)
        self.la.feed_status = 'STALE'; self.save_at(1013)
        self.assertEqual(self.updated(), 1013)


if __name__ == '__main__':
    unittest.main()
