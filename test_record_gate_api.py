"""Validator dashboard API, panel data, Telegram helpers (temp stores only)."""
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import dashboard_access as da
import record_gate as rg
import record_gate_runner as runner
import telegram_notify
from dashboard_server import build_server
from dashboard_store import Store
from live_test import LiveTestEngine

from test_record_gate import row

NOW = 1_800_000_000.0


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'db.sqlite3')
        LiveTestEngine(self.store)
        rg.save_run(self.store, [row('LOSING')], True, NOW)       # -> PROPOSED_BLOCK
        self.server = build_server(self.store, 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def get(self):
        with urllib.request.urlopen(self.base + '/api/record-gate') as r:
            return json.load(r)

    def post(self, body):
        req = urllib.request.Request(self.base + '/api/record-gate', data=json.dumps(body).encode(), method='POST',
                                     headers={'Content-Type': 'application/json', 'X-Dashboard-Request': 'controls',
                                              'Origin': self.base})
        return urllib.request.urlopen(req)

    def code(self, body):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post(body)
        return e.exception.code

    def test_get_shape(self):
        v = self.get()
        self.assertEqual(v['mode'], 'SHADOW')
        self.assertEqual(v['shadow'], {'would_block': 0, 'r': 0.0})
        self.assertIsNone(v['error'])
        (g,) = v['rows']
        self.assertEqual((g['state'], g['live_test']), ('PROPOSED_BLOCK', {'trades': 0, 'net_r': 0.0}))

    def test_approve_and_reject(self):
        key = 'LIVE_CONFLUENCE|EURUSD|'
        with self.post({'action': 'approve', 'slot_key': key}) as r:
            self.assertEqual(json.load(r)['validator']['rows'][0]['state'], 'BLOCKED')
        self.assertEqual(self.code({'action': 'approve', 'slot_key': key}), 400)    # nothing pending any more
        self.assertEqual(self.get()['rows'][0]['state'], 'BLOCKED')

    def test_manual_block_unblock_auto(self):
        key = 'LIVE_CONFLUENCE|EURUSD|'
        with self.post({'action': 'block', 'slot_key': key}) as r:
            g = json.load(r)['validator']['rows'][0]
        self.assertEqual((g['state'], g['note']), ('BLOCKED', 'MANUAL'))
        with self.post({'action': 'unblock', 'slot_key': key}) as r:
            self.assertEqual(json.load(r)['validator']['rows'][0]['state'], 'ALLOWED')
        with self.post({'action': 'auto', 'slot_key': key}) as r:
            self.assertIsNone(json.load(r)['validator']['rows'][0]['note'])
        self.assertEqual(self.code({'action': 'block', 'slot_key': 'nope'}), 400)

    def test_bad_requests(self):
        self.assertEqual(self.code({'action': 'mode', 'value': 'MAYBE'}), 400)
        self.assertEqual(self.code({'action': 'nope'}), 400)
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post({'action': 'mode', 'value': 'MAYBE'})
        self.assertIn('mode must be one of', e.exception.read().decode())
        with self.post({'action': 'mode', 'value': 'ON'}) as r:
            self.assertEqual(json.load(r)['validator']['mode'], 'ON')

    def test_recheck_while_running_is_409(self):
        with patch.object(runner, 'start', side_effect=RuntimeError('A record-gate run is already running')):
            self.assertEqual(self.code({'action': 'recheck'}), 409)

    def test_licence_user_may_post_and_read(self):
        user = dict(role='user', tabs=['overview'])       # no System Health tab: the panel shows on Overview
        self.assertTrue(da.post_allowed(user, '/api/record-gate'))
        self.assertTrue(da.get_allowed(user, '/api/record-gate'))
        self.assertFalse(da.post_allowed(dict(role='none'), '/api/record-gate'))


class Helpers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'db.sqlite3')
        LiveTestEngine(self.store)
        with self.store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS demo_orders (key TEXT PRIMARY KEY, account_hash TEXT, setup_key TEXT, '
                       'strategy TEXT, symbol TEXT, created REAL, updated REAL, status TEXT, payload TEXT)')

    def order(self, n, status, created, **payload):
        with self.store.connect() as db:
            db.execute('INSERT INTO demo_orders VALUES (?,?,?,?,?,?,?,?,?)',
                       (f'k{n}', 'a', f's{n}', 'CONFLUENCE', 'EURUSD', created, created, status, json.dumps(payload)))

    def test_telegram_event(self):
        self.assertIs(telegram_notify.EVENTS['record_gate'][1], True)
        self.assertTrue(telegram_notify.load_prefs(self.store)['record_gate'])

    def test_shadow_tally(self):
        self.order(1, 'CLOSED', 1, record_gate={'action': 'shadow'}, risk={'estimated_loss': 50}, realised=-50)
        self.order(2, 'CLOSED', 2, record_gate={'action': 'shadow'}, risk={'estimated_loss': 50}, realised=100)
        self.order(3, 'OPEN', 3, record_gate={'action': 'shadow'}, risk={'estimated_loss': 50})
        self.order(4, 'CLOSED', 4, record_gate={'action': 'allow'}, risk={'estimated_loss': 50}, realised=-50)
        t = rg.shadow_tally(self.store, now=10)
        self.assertEqual((t['would_block'], round(t['r'], 6)), (3, 1.0))

    def test_forward_record_filters_setup(self):
        with self.store.connect() as db:
            for aid, setup in (('LIVE_BBMA|EURUSD|a', 'CSA_REENTRY'), ('LIVE_BBMA|EURUSD|b', 'MHV_REVERSAL')):
                db.execute('INSERT INTO live_test_agents VALUES (?,?,?,?,?,?,?,?)',
                           (aid, 'LIVE_BBMA', 'EURUSD', 'c', json.dumps({'setup': setup}), 'RUNNING', '{}', 0))
            for i, (aid, r, q) in enumerate((('LIVE_BBMA|EURUSD|a', 2.0, 'VALID'), ('LIVE_BBMA|EURUSD|a', -0.5, 'VALID'),
                                             ('LIVE_BBMA|EURUSD|a', 9.0, 'DATA_GAP'), ('LIVE_BBMA|EURUSD|b', 5.0, 'VALID'))):
                db.execute('INSERT INTO live_test_trades VALUES (?,?,?,?)',
                           (f't{i}', aid, i, json.dumps({'pnl_r': r, 'data_quality_status': q})))
        g = row(strategy='LIVE_BBMA', setup='CSA_REENTRY')
        g['slot_key'] = 'LIVE_BBMA|EURUSD|CSA_REENTRY'
        self.assertEqual(rg.forward_records(self.store, [g], now=10)[g['slot_key']], {'trades': 2, 'net_r': 1.5})

    def test_old_rows_are_not_read(self):
        old = time.time() - 400 * 86400
        self.order(1, 'CLOSED', old, record_gate={'action': 'shadow'}, risk={'estimated_loss': 50}, realised=-50)
        self.order(2, 'CLOSED', time.time() - 10, record_gate={'action': 'shadow'}, risk={'estimated_loss': 50}, realised=-50)
        self.assertEqual(rg.shadow_tally(self.store)['would_block'], 1)
        with self.store.connect() as db:
            db.execute('INSERT INTO live_test_trades VALUES (?,?,?,?)',
                       ('o', 'LIVE_BBMA|EURUSD|a', old, json.dumps({'pnl_r': 5.0, 'data_quality_status': 'VALID'})))
            db.execute('INSERT INTO live_test_trades VALUES (?,?,?,?)',
                       ('n', 'LIVE_BBMA|EURUSD|a', time.time() - 10, json.dumps({'pnl_r': 1.0, 'data_quality_status': 'VALID'})))
        g = row(strategy='LIVE_BBMA')
        g['slot_key'] = 'LIVE_BBMA|EURUSD|'
        self.assertEqual(rg.forward_records(self.store, [g])[g['slot_key']], {'trades': 1, 'net_r': 1.0})

    def test_announce_once(self):
        changes = rg.save_run(self.store, [row('LOSING')], True, NOW)
        self.assertEqual(rg.queue_announce(self.store, changes), 1)
        text = rg.take_announce(self.store)
        self.assertEqual(text.splitlines()[0], '\U0001F6E1 Validator monthly check: 1 new proposals')
        self.assertIn('Confluence EURUSD: ALLOWED → PROPOSED_BLOCK (-5.0R)', text)
        self.assertIsNone(rg.take_announce(self.store))
        self.assertEqual(rg.queue_announce(self.store, []), 0)

    def test_blocked_message_once_per_slot_per_day(self):
        for n, t in enumerate((NOW - 30, NOW - 20, NOW - 10)):
            self.order(n, 'BLOCKED_RECORD', t, note='Validator: blocked', record_gate={'slot_key': 'S|EURUSD|'})
        self.order(9, 'BLOCKED_RECORD', NOW - 5, note='Validator: other', record_gate={'slot_key': 'S|GBPUSD|'})
        self.assertEqual(len(rg.blocked_messages(self.store, NOW)), 2)
        self.assertEqual(rg.blocked_messages(self.store, NOW + 60), [])      # already sent
        self.order(10, 'BLOCKED_RECORD', NOW + 100, note='Validator: blocked', record_gate={'slot_key': 'S|EURUSD|'})
        self.assertEqual(rg.blocked_messages(self.store, NOW + 120), [])     # same slot, same UTC day
        self.order(11, 'BLOCKED_RECORD', NOW + 86400 + 100, note='Validator: blocked', record_gate={'slot_key': 'S|EURUSD|'})
        self.assertEqual(len(rg.blocked_messages(self.store, NOW + 86400 + 120)), 1)
        with self.store.connect() as db:                                     # every meta value is JSON
            raw = db.execute("SELECT value FROM meta WHERE key=?", (rg.SEEN_KEY,)).fetchone()[0]
        self.assertIsInstance(json.loads(raw), dict)


if __name__ == '__main__':
    unittest.main()
