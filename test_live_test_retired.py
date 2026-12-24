"""Retired Live Test agents (24 Dec 2026 cleanup): stay REMOVED after a restart, history kept."""
import json
import tempfile
import unittest
from pathlib import Path

import agent_execution
from dashboard_store import Store
from live_test import RETIRED_KEY, LiveTestEngine, apply_retired, ensure_default_agents

CFG = {'symbols': ['XAUUSD', 'EURUSD']}


class RetiredAgentsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 't.sqlite3')
        self.eng = LiveTestEngine(self.store)
        ensure_default_agents(self.eng, CFG)
        self.gone = next(i for i in self.eng.agents if i.startswith('CRT_H1_M5|EURUSD|'))
        self.kept = next(i for i in self.eng.agents if i.startswith('CRT_H1_M5|XAUUSD|'))

    def retire(self, *items):
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (RETIRED_KEY, json.dumps(list(items))))

    def status(self, aid):
        with self.store.connect() as db:
            return db.execute('SELECT status FROM live_test_agents WHERE id=?', (aid,)).fetchone()[0]

    def restart(self):
        eng = LiveTestEngine(self.store)
        ensure_default_agents(eng, CFG)
        apply_retired(eng, agent_execution.load(self.store))   # as bbma_bot does at start
        return eng

    def test_retired_agent_stays_gone_after_restarts(self):
        self.retire(self.gone)
        for _ in range(2):
            eng = self.restart()
            self.assertNotIn(self.gone, eng.agents)
            self.assertEqual(self.status(self.gone), 'REMOVED')
        self.assertIn(self.kept, eng.agents)

    def test_a_whole_slot_covers_new_settings_versions(self):
        self.retire('CRT_H1_M5|EURUSD')
        eng = self.restart()
        self.assertFalse([i for i in eng.agents if i.startswith('CRT_H1_M5|EURUSD|')])
        self.assertIn(self.kept, eng.agents)

    def test_open_trade_keeps_the_agent_paused_until_it_closes(self):
        self.eng.set_status(self.gone, 'RUNNING')
        with self.store.connect() as db:
            db.execute('INSERT INTO live_test_positions VALUES (?,?,?,?,?)', ('t1', self.gone, 'OPEN', '{}', 0))
        self.retire(self.gone)
        eng = self.restart()
        self.assertEqual((eng.agents[self.gone].status, self.status(self.gone)), ('PAUSED', 'PAUSED'))
        with self.store.connect() as db:
            db.execute('DELETE FROM live_test_positions')
        self.assertNotIn(self.gone, self.restart().agents)

    def test_an_agent_that_trades_live_is_never_retired(self):
        self.eng.set_status(self.gone, 'RUNNING')
        agent_execution.set_enabled(self.store, self.gone, True)
        self.retire(self.gone)
        self.assertEqual(self.restart().agents[self.gone].status, 'RUNNING')

    def test_no_list_or_a_broken_list_changes_nothing(self):
        self.assertEqual(apply_retired(self.eng), 0)
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (RETIRED_KEY, 'not json'))
        self.assertEqual(apply_retired(self.eng), 0)
        self.assertIn(self.gone, self.eng.agents)


if __name__ == '__main__':
    unittest.main()
