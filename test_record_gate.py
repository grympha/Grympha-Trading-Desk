"""Pair-record gate: verdict, state machine, storage."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import record_gate as rg
from dashboard_store import Store


def row(verdict='LOSING', **kw):
    base = dict(strategy='LIVE_CONFLUENCE', symbol='EURUSD', setup=None, config_id='c1', start=0.0, end=1.0,
                trades=40, net_r=-5.0, h1_r=-2.0, h2_r=-3.0, verdict=verdict, created=1.0)
    base.update(kw)
    return base


class Verdict(unittest.TestCase):
    def test_verdict_losing_needs_both_halves(self):
        self.assertEqual(rg.verdict([-1] * 20 + [1] * 5 + [-1] * 10, 365)['verdict'], 'LOSING')
        self.assertEqual(rg.verdict([1] * 16 + [-1] * 20, 365)['verdict'], 'OK')

    def test_verdict_too_few(self):
        self.assertEqual(rg.verdict([-1] * 29, 365)['verdict'], 'TOO_FEW')
        self.assertEqual(rg.verdict([-1] * 40, 120)['verdict'], 'TOO_FEW')

    def test_odd_count_extra_trade_in_second_half(self):
        v = rg.verdict([-1] * 15 + [-1] * 16, 365)
        self.assertEqual((v['trades'], v['h1_r'], v['h2_r'], v['net_r']), (31, -15, -16, -31))

    def test_slot_key(self):
        self.assertEqual(rg.slot_key('A', 'EURUSD', None), 'A|EURUSD|')
        self.assertEqual(rg.slot_key('A', 'EURUSD', 'csa'), 'A|EURUSD|csa')


class Transitions(unittest.TestCase):
    def test_transition_table(self):
        t = lambda s, v, m=False: rg.transition(s, v, m, None, 100.0)
        self.assertEqual(t(None, 'LOSING'), 'PROPOSED_BLOCK')
        self.assertEqual(t('ALLOWED', 'LOSING'), 'PROPOSED_BLOCK')
        self.assertEqual(t('PROPOSED_BLOCK', 'LOSING'), 'PROPOSED_BLOCK')
        self.assertEqual(t('PROPOSED_BLOCK', 'OK'), 'ALLOWED')
        self.assertEqual(t('PROPOSED_BLOCK', 'TOO_FEW'), 'ALLOWED')
        self.assertEqual(t('BLOCKED', 'OK'), 'PROPOSED_UNBLOCK')
        self.assertEqual(t('BLOCKED', 'TOO_FEW'), 'PROPOSED_UNBLOCK')
        self.assertEqual(t('PROPOSED_UNBLOCK', 'OK'), 'PROPOSED_UNBLOCK')
        self.assertEqual(t('PROPOSED_UNBLOCK', 'LOSING'), 'BLOCKED')
        self.assertEqual(t('BLOCKED', 'LOSING'), 'BLOCKED')
        self.assertEqual(t('ALLOWED', 'TOO_FEW'), 'ALLOWED')
        self.assertEqual(t(None, 'OK'), 'ALLOWED')
        self.assertEqual(t('BLOCKED', 'OK', True), 'PROPOSED_UNBLOCK')

    def test_override_holds_until_next_monthly(self):
        self.assertEqual(rg.transition('ALLOWED', 'LOSING', False, 200.0, 100.0), 'ALLOWED')
        self.assertEqual(rg.transition('ALLOWED', 'LOSING', True, 200.0, 100.0), 'ALLOWED')
        self.assertEqual(rg.transition('ALLOWED', 'LOSING', False, 200.0, 300.0), 'ALLOWED')
        self.assertEqual(rg.transition('ALLOWED', 'LOSING', True, 200.0, 300.0), 'PROPOSED_BLOCK')
        self.assertEqual(rg.transition('BLOCKED', 'OK', False, 200.0, 100.0), 'BLOCKED')
        self.assertEqual(rg.transition('BLOCKED', 'OK', True, 200.0, 300.0), 'PROPOSED_UNBLOCK')


class Storage(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'db.sqlite3')

    def test_decide_and_mode(self):
        key = rg.slot_key('LIVE_CONFLUENCE', 'EURUSD', None)
        ch = rg.save_run(self.store, [row()], True, 1000.0)
        self.assertEqual(ch, [{'slot_key': key, 'old': None, 'new': 'PROPOSED_BLOCK'}])
        self.assertEqual(rg.decide(self.store, key, True, 1001.0), 'BLOCKED')
        with self.assertRaises(ValueError):
            rg.decide(self.store, key, True, 1002.0)
        self.assertEqual(rg.mode(self.store), 'SHADOW')
        rg.set_mode(self.store, 'ON')
        self.assertEqual(rg.mode(self.store), 'ON')
        with self.assertRaises(ValueError):
            rg.set_mode(self.store, 'BAD')

    def test_reject_sets_override_to_next_month_and_blocks_reproposal(self):
        key = rg.slot_key('LIVE_CONFLUENCE', 'EURUSD', None)
        now = datetime(2026, 12, 4, tzinfo=timezone.utc).timestamp()
        rg.save_run(self.store, [row()], True, now)
        self.assertEqual(rg.decide(self.store, key, False, now), 'ALLOWED')
        nxt = datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()
        self.assertEqual(rg.view(self.store)[0]['override_until'], nxt)
        self.assertEqual(rg.save_run(self.store, [row()], False, now + 86400), [])
        self.assertEqual(rg.save_run(self.store, [row()], True, now + 86400), [])
        ch = rg.save_run(self.store, [row()], True, nxt + 1)
        self.assertEqual(ch[0]['new'], 'PROPOSED_BLOCK')
        v = rg.view(self.store)[0]
        self.assertEqual((v['state'], v['verdict'], v['override_until']), ('PROPOSED_BLOCK', 'LOSING', None))

    def test_reject_unblock_returns_to_blocked(self):
        key = rg.slot_key('LIVE_CONFLUENCE', 'EURUSD', None)
        rg.save_run(self.store, [row()], True, 10.0)
        rg.decide(self.store, key, True, 11.0)
        rg.save_run(self.store, [row('OK')], False, 12.0)
        self.assertEqual(rg.view(self.store)[0]['state'], 'PROPOSED_UNBLOCK')
        self.assertEqual(rg.decide(self.store, key, False, 13.0), 'BLOCKED')

    def test_save_run_is_atomic(self):
        rg.save_run(self.store, [row(symbol='EURUSD', net_r=-5.0)], True, 10.0)
        bad = row(symbol='GBPUSD'); del bad['verdict']
        with self.assertRaises(Exception):
            rg.save_run(self.store, [row(symbol='EURUSD', net_r=-9.0), bad], True, 20.0)
        v = rg.view(self.store)
        self.assertEqual(len(v), 1)
        self.assertEqual(v[0]['net_r'], -5.0)


if __name__ == '__main__':
    unittest.main()
