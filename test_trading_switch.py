"""Trading on/off and Close all (Overview, and Admin per User through the licence). Fake MT5 only."""
import json
import tempfile
import unittest
from pathlib import Path

import licence as L
import licence_follow as F
import test_daily_target as tdt
import trading_switch as ts
from test_daily_target import MON_10


class Base(unittest.TestCase):          # the daily target's fake broker, without its tests
    setUp, tearDown, result, submit, latest = (tdt.Executor.setUp, tdt.Executor.tearDown, tdt.Executor.result,
                                               tdt.Executor.submit, tdt.Executor.latest)
    executor, run_at, open_position = tdt.Executor.executor, tdt.Executor.run_at, tdt.Executor.open_position


class Switch(Base):
    def test_off_blocks_new_entries_and_on_again_trades(self):
        ex = self.executor(MON_10)
        ts.set_off(self.store, True)
        with self.run_at(MON_10):
            self.submit(ex, self.result('BBMA', 'p'))
        self.assertEqual(self.mt5.sent, [])
        self.assertEqual(self.latest()['status'], 'SKIPPED_TRADING_OFF')
        ts.set_off(self.store, False)
        with self.run_at(MON_10):
            self.submit(ex, self.result('CONFLUENCE', 'q'))              # the next signal trades again
        self.assertEqual(len(self.mt5.sent), 1)

    def test_off_cancels_pending_entries_but_leaves_open_trades(self):
        ex = self.open_position(MON_10)
        with self.run_at(MON_10):
            self.submit(ex, self.result('BBMA', 'p2'))
        sent = len(self.mt5.sent)
        ts.set_off(self.store, True)
        with self.run_at(MON_10 + 15):
            ex.refresh()
        new = self.mt5.sent[sent:]
        self.assertEqual([r['action'] for r in new], [8])               # the pending entry is removed, no close
        self.assertFalse(any(r.get('position') == 701 for r in new))

    def test_close_all_closes_open_trades_once_and_finishes(self):
        ex = self.open_position(MON_10)
        with self.run_at(MON_10 + 5):
            req = ts.request_close(self.store)
            ex.refresh()
        close = self.mt5.sent[-1]
        self.assertEqual((close['action'], close['position']), (1, 701))
        self.assertIn('close all', close['comment'])
        self.assertEqual(self.latest()['close_all_' + req['id']]['status'], 'ACCEPTED')
        self.assertEqual(ts.pending(self.store, now=MON_10 + 6)['left'], 1)
        with self.run_at(MON_10 + 8):
            ex.refresh()                                                 # broker still shows it: never sent twice
        self.assertEqual(sum(1 for r in self.mt5.sent if r.get('position') == 701), 1)
        self.mt5.positions = []                                          # gone at the broker
        with self.run_at(MON_10 + 11):
            ex.refresh()
        self.assertIsNone(ts.pending(self.store, now=MON_10 + 12))
        self.assertFalse(ts.is_off(self.store))                          # Close all alone keeps trading on

    def test_close_all_leaves_trades_opened_after_it_and_b6(self):
        with self.run_at(MON_10 - 60):
            ts.request_close(self.store)
        ex = self.open_position(MON_10)                                  # opened after the request
        with self.run_at(MON_10):
            ex.refresh()
        self.assertFalse(any(r.get('position') == 701 for r in self.mt5.sent))
        self.assertIsNone(ts.pending(self.store, now=MON_10 + 1))        # nothing it covers: done

    def test_b6_trade_is_not_closed(self):
        ex = self.open_position(MON_10)
        with self.store.connect() as db:
            for key, payload in db.execute('SELECT key,payload FROM demo_orders').fetchall():
                db.execute('UPDATE demo_orders SET payload=? WHERE key=?',
                           (json.dumps({**json.loads(payload), 'agent_id': 'B6_GUIDE|AUDUSD|x'}), key))
        with self.run_at(MON_10 + 5):
            ts.request_close(self.store)
            ex.refresh()
        self.assertFalse(any(r.get('position') == 701 for r in self.mt5.sent))

    def test_unfinished_request_gives_up_after_five_minutes(self):
        req = ts.request_close(self.store)
        ts.progress(self.store, req, 2)
        self.assertIsNotNone(ts.pending(self.store, now=req['received'] + 60))
        self.assertIsNone(ts.pending(self.store, now=req['received'] + ts.GIVE_UP + 1))
        self.assertIn('5 minutes', ts.report(self.store)['close_id'] and ts._get(self.store, ts.CLOSE_KEY)['note'])


class FromAdmin(Base):
    def test_admin_off_cannot_be_switched_on_by_the_user(self):
        ts.apply_licence(self.store, {'trading_off': True})
        self.assertTrue(ts.is_off(self.store))
        with self.assertRaises(PermissionError):
            ts.set_off(self.store, False)
        ts.apply_licence(self.store, {})                                 # Admin switched it back on
        self.assertFalse(ts.is_off(self.store))

    def test_licence_close_all_is_requested_once(self):
        desk = {'close_all': {'id': 'abc', 'at': 1000.0}}
        ts.apply_licence(self.store, desk)
        first = ts._get(self.store, ts.CLOSE_KEY)
        self.assertEqual((first['id'], first['at'], first['by']), ('abc', 1000.0, 'admin'))
        ts.finish(self.store, first)
        ts.apply_licence(self.store, desk)                               # the same licence again: not re-armed
        self.assertTrue(ts._get(self.store, ts.CLOSE_KEY)['done'])
        self.assertEqual(ts.report(self.store)['close_id'], 'abc')

    def test_desk_fields_are_empty_until_used(self):
        self.assertEqual(ts.desk_fields(None), {})
        self.assertEqual(ts.desk_fields({'off': False}), {})
        u = ts.set_user(self.store, 111, off=True, close_all=True, now=5.0)
        self.assertEqual(ts.desk_fields(u), {'trading_off': True, 'close_all': u['close_all']})


class FollowCarriesSwitch(unittest.TestCase):
    setUp = __import__('test_licence_follow').Follow.setUp
    publish = __import__('test_licence_follow').Follow.publish
    issue = __import__('test_licence_follow').Follow.issue
    want = __import__('test_licence_follow').Follow.want

    def test_switch_reaches_one_user_only_and_keeps_their_list(self):
        self.issue(acct=11112222, follow=False)
        self.issue(acct=33334444, follow=False)
        ctl = {'11112222': {'off': True, 'close_all': {'id': 'x1', 'at': 5}}}
        done = F.refresh(self.want(controls=ctl), root=self.root, publish=self.publish, now=1_800_000_060)
        self.assertEqual(done, ['11112222'])
        lic = L.current(11112222, self.root)
        self.assertEqual((lic['desk']['trading_off'], lic['desk']['close_all']['id']), (True, 'x1'))
        self.assertEqual(lic['agents'], ['OLD|XAUUSD|x'])                # own list kept
        self.assertNotIn('trading_off', L.current(33334444, self.root)['desk'])
        ctl['11112222']['off'] = False                                   # switched back on
        F.refresh(self.want(controls=ctl), root=self.root, publish=self.publish, now=1_800_000_120)
        self.assertNotIn('trading_off', L.current(11112222, self.root)['desk'])

    def test_only_limits_the_refresh_to_one_account(self):
        self.issue(acct=11112222)
        self.issue(acct=33334444)
        done = F.refresh(self.want(), root=self.root, publish=self.publish, now=1_800_000_060, only=33334444)
        self.assertEqual(done, ['33334444'])


if __name__ == '__main__':
    unittest.main()
