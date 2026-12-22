"""LiveTestEngine.signals(limit) and _by_symbol counts come from SQL, not by loading every signal row."""
import json
import tempfile
import unittest
from pathlib import Path

from dashboard_store import Store
from live_test import LiveTestEngine


class SignalQueries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.eng = LiveTestEngine(Store(Path(self.tmp.name) / 'db.sqlite3'))
        rows = [('a', 1, dict(base_symbol='XAUUSD', symbol='XAUUSD', event='SIGNAL')),
                ('a', 2, dict(base_symbol='XAUUSD', symbol='XAUUSD', event='NO_FILL')),
                ('b', 3, dict(symbol='BTCUSD', event='NO_FILL')),            # older rows: no base_symbol
                ('b', 4, dict(base_symbol='BTCUSD', symbol='BTCUSD', event='SIGNAL'))]
        with self.eng.store.connect() as db:
            for aid, ep, p in rows:
                db.execute('INSERT INTO live_test_signals(agent_id,signal_id,epoch,payload) VALUES (?,?,?,?)',
                           (aid, None, ep, json.dumps(dict(p, epoch=ep))))

    def tearDown(self):
        self.tmp.cleanup()

    def test_limit_returns_newest_first(self):
        self.assertEqual([s['epoch'] for s in self.eng.signals(limit=2)], [4, 3])
        self.assertEqual(len(self.eng.signals()), 4)
        self.assertEqual([s['epoch'] for s in self.eng.signals('a')], [2, 1])

    def test_signal_counts(self):
        self.assertEqual(self.eng.signal_counts(), {'XAUUSD': (2, 1), 'BTCUSD': (2, 1)})
        with self.eng.store.connect() as db:                       # a new row: only it is added to the total
            db.execute('INSERT INTO live_test_signals(agent_id,signal_id,epoch,payload) VALUES (?,?,?,?)',
                       ('a', None, 5, json.dumps(dict(base_symbol='XAUUSD', event='NO_FILL'))))
        self.assertEqual(LiveTestEngine(self.eng.store).signal_counts(), {'XAUUSD': (3, 2), 'BTCUSD': (2, 1)})
        with self.eng.store.connect() as db:
            db.execute('DELETE FROM live_test_signals')
        self.assertEqual(self.eng.signal_counts(), {})


if __name__ == '__main__':
    unittest.main()
