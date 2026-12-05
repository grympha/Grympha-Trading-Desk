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


class Manual(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'db.sqlite3')
        self.key = rg.slot_key('LIVE_CONFLUENCE', 'EURUSD', None)

    def state(self):
        with self.store.connect() as db:
            return dict(db.execute('SELECT state, override_until, note FROM record_gate_state WHERE slot_key=?',
                                   (self.key,)).fetchone())

    def test_manual_block_survives_ok_monthly_runs(self):
        rg.save_run(self.store, [row('OK')], True, 1000.0)
        self.assertEqual(rg.manual(self.store, self.key, 'block', 1001.0), 'BLOCKED')
        self.assertEqual(self.state()['note'], rg.MANUAL)
        rg.save_run(self.store, [row('OK')], True, 10 ** 9)                  # a month later, still OK
        self.assertEqual(self.state()['state'], 'BLOCKED')

    def test_manual_unblock_survives_losing_runs_and_auto_hands_back(self):
        rg.save_run(self.store, [row()], True, 1000.0)
        rg.decide(self.store, self.key, True, 1001.0)                        # approved block
        self.assertEqual(rg.manual(self.store, self.key, 'unblock', 1002.0), 'ALLOWED')
        self.assertEqual(rg.save_run(self.store, [row()], True, 10 ** 9), [])  # losing, but held by hand
        self.assertEqual(self.state()['state'], 'ALLOWED')
        self.assertEqual(rg.manual(self.store, self.key, 'auto', 10 ** 9 + 1), 'ALLOWED')
        self.assertEqual(self.state(), {'state': 'ALLOWED', 'override_until': None, 'note': None})
        rg.save_run(self.store, [row()], True, 10 ** 9 + 2)
        self.assertEqual(self.state()['state'], 'PROPOSED_BLOCK')            # monthly check decides again

    def test_manual_on_a_proposal_and_bad_input(self):
        rg.save_run(self.store, [row()], True, 1000.0)
        self.assertEqual(rg.manual(self.store, self.key, 'block', 1001.0), 'BLOCKED')
        with self.assertRaises(ValueError):
            rg.manual(self.store, self.key, 'maybe', 1002.0)
        with self.assertRaises(ValueError):
            rg.manual(self.store, 'LIVE_CONFLUENCE|NOPE|', 'block', 1002.0)

    def test_manual_block_note_and_enforcement(self):
        rg.save_run(self.store, [row('OK', symbol='EURNZD')], True, 1000.0)
        key = rg.slot_key('LIVE_CONFLUENCE', 'EURNZD', None)
        rg.manual(self.store, key, 'block', 0.0)
        sig, cfg = dict(strategy='CONFLUENCE', symbol='EURNZD', key='k'), {'symbols': ['EURNZD'], 'confluence': {'symbols': []}}
        self.assertEqual(rg.check(self.store, sig, cfg)['note'],
                         'Validator: Confluence EURNZD blocked by hand since 1970-01-01. Not enforced (Shadow).')
        rg.set_mode(self.store, 'ON')
        got = rg.check(self.store, sig, cfg)
        self.assertEqual((got['action'], got['note']), ('block', 'Validator: Confluence EURNZD blocked by hand since 1970-01-01.'))


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'db.sqlite3')
        self.sig = dict(strategy='CONFLUENCE', symbol='EURNZD', key='k')
        self.cfg = {'symbols': ['EURNZD'], 'confluence': {'symbols': []}}

    def blocked(self, key='LIVE_CONFLUENCE|EURNZD|', state='BLOCKED', config_id='c1'):
        rg.save_run(self.store, [row(strategy='LIVE_CONFLUENCE', symbol='EURNZD', config_id=config_id,
                                     net_r=-122.0)], True, 1000.0)
        with self.store.connect() as db:
            db.execute('UPDATE record_gate_state SET state=? WHERE slot_key=?', (state, key))

    def test_check_modes(self):
        self.blocked()
        for mode, action in (('OFF', 'allow'), ('SHADOW', 'shadow'), ('ON', 'block')):
            rg.set_mode(self.store, mode)
            self.assertEqual(rg.check(self.store, self.sig, self.cfg)['action'], action, mode)
        self.blocked(state='PROPOSED_BLOCK')
        rg.set_mode(self.store, 'ON')
        self.assertEqual(rg.check(self.store, self.sig, self.cfg)['action'], 'shadow')

    def test_check_note_text(self):
        self.blocked()
        rg.set_mode(self.store, 'ON')
        self.assertEqual(rg.check(self.store, self.sig, self.cfg)['note'],
                         'Validator: Confluence EURNZD lost -122.0R over 12 months (both halves negative). '
                         'Approved block since 1970-01-01.')

    def test_check_suffix_symbol(self):
        self.blocked()
        rg.set_mode(self.store, 'ON')
        r = rg.check(self.store, dict(self.sig, symbol='EURNZD.m'), self.cfg)
        self.assertEqual((r['action'], r['slot_key']), ('block', 'LIVE_CONFLUENCE|EURNZD|'))

    def test_check_unknown_slot_allows_without_error(self):
        r = rg.check(self.store, self.sig, self.cfg)
        self.assertEqual(r['action'], 'allow')
        self.assertNotIn('error', r)

    def test_check_error_fails_open(self):
        class Broken:
            def connect(self):
                raise RuntimeError('boom')
        r = rg.check(Broken(), self.sig, self.cfg)
        self.assertEqual(r['action'], 'allow')
        self.assertIn('boom', r['error'])

    def test_check_malformed_cfg_fails_open(self):
        r = rg.check(self.store, self.sig, {'confluence': {'symbols': 5}})
        self.assertEqual(r['action'], 'allow')
        self.assertIn('error', r)
        self.assertIsNotNone(rg._meta_get(self.store, rg.CHECK_ERROR_KEY))

    def test_check_error_clears_on_success_and_shows_in_panel(self):
        rg.check(self.store, self.sig, {'confluence': {'symbols': 5}})
        p = rg.panel(self.store)
        self.assertEqual(p['error_source'], 'check')
        self.assertTrue(p['error'])
        self.assertIsNone(rg._meta_get(self.store, rg.ERROR_KEY))     # runner key untouched
        rg._meta_set(self.store, rg.ERROR_KEY, 'replay broke')
        self.assertEqual((rg.panel(self.store)['error'], rg.panel(self.store)['error_source']), ('replay broke', 'replay'))
        rg._meta_set(self.store, rg.ERROR_KEY, None)
        self.assertEqual(rg.check(self.store, self.sig, self.cfg)['action'], 'allow')
        self.assertIsNone(rg._meta_get(self.store, rg.CHECK_ERROR_KEY))
        self.assertIsNone(rg.panel(self.store)['error'])

    def test_check_ignores_config_change(self):
        self.blocked(config_id='old')
        rg.set_mode(self.store, 'ON')
        rg.save_run(self.store, [row(verdict='TOO_FEW', symbol='EURNZD', config_id='new')], False, 2000.0)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM record_gate_state').fetchone()['state'], 'PROPOSED_UNBLOCK')
        self.assertEqual(rg.check(self.store, self.sig, self.cfg)['action'], 'block')

    def test_check_agent_signal(self):
        rg.save_run(self.store, [row(strategy='SNR_ZONES', symbol='XAUUSD')], True, 1000.0)
        with self.store.connect() as db:
            db.execute("UPDATE record_gate_state SET state='BLOCKED'")
        rg.set_mode(self.store, 'ON')
        sig = dict(strategy='AGENT:1234abcd', agent_id='SNR_ZONES|XAUUSD|abc', symbol='XAUUSD', agent_label='S&R')
        self.assertEqual(rg.check(self.store, sig, self.cfg)['action'], 'block')

    def test_check_agent_pair_outside_bases(self):
        rg.save_run(self.store, [row(strategy='SNR_ZONES', symbol='US30')], True, 1000.0)
        with self.store.connect() as db:
            db.execute("UPDATE record_gate_state SET state='BLOCKED'")
        rg.set_mode(self.store, 'ON')
        sig = dict(strategy='AGENT:1234abcd', agent_id='SNR_ZONES|US30|abc', symbol='US30.cash', agent_label='S&R')
        r = rg.check(self.store, sig, self.cfg)
        self.assertEqual((r['action'], r['slot_key']), ('block', 'SNR_ZONES|US30|'))

    def test_check_proposed_unblock_note(self):
        self.blocked(state='PROPOSED_UNBLOCK')
        rg.set_mode(self.store, 'ON')
        r = rg.check(self.store, self.sig, self.cfg)
        self.assertEqual((r['action'], r['note']), ('block', 'Validator: Confluence EURNZD is blocked; '
                                                    'an unblock is waiting for your approval.'))

    def test_check_blocked_non_losing_and_shadow_notes(self):
        rg.save_run(self.store, [row(strategy='LIVE_CONFLUENCE', symbol='EURNZD', verdict='OK')], True, 1000.0)
        with self.store.connect() as db:
            db.execute("UPDATE record_gate_state SET state='BLOCKED'")
        rg.set_mode(self.store, 'ON')
        self.assertIn('its latest replay is OK', rg.check(self.store, self.sig, self.cfg)['note'])
        self.blocked()
        rg.set_mode(self.store, 'SHADOW')
        note = rg.check(self.store, self.sig, self.cfg)['note']
        self.assertNotIn('Approved block', note)

    def test_check_bbma_setup_slot(self):
        rg.save_run(self.store, [row(strategy='LIVE_BBMA', symbol='XAUUSD', setup='CSA_REENTRY')], True, 1000.0)
        with self.store.connect() as db:
            db.execute("UPDATE record_gate_state SET state='BLOCKED'")
        rg.set_mode(self.store, 'ON')
        r = rg.check(self.store, dict(strategy='BBMA', setup='CSA_REENTRY', symbol='XAUUSD'), self.cfg)
        self.assertEqual((r['action'], r['slot_key']), ('block', 'LIVE_BBMA|XAUUSD|CSA_REENTRY'))

    def test_mode_tolerates_null_value(self):
        rg._ensure(self.store)
        with self.store.connect() as db:
            db.execute('DROP TABLE meta')
            db.execute('CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)')
            db.execute('INSERT INTO meta VALUES (?, NULL)', (rg.MODE_KEY,))
        self.assertEqual(rg.mode(self.store), 'SHADOW')


class SeenWrites(unittest.TestCase):
    def test_blocked_messages_skip_unchanged_write(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / 'db.sqlite3')
        rg._ensure(store)
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS demo_orders(created REAL, symbol TEXT, status TEXT, payload TEXT)')
        rg.blocked_messages(store, 1000.0)
        calls = []
        orig = rg._meta_set
        rg._meta_set = lambda *a, **k: calls.append(a) or orig(*a, **k)
        try:
            self.assertEqual(rg.blocked_messages(store, 1000.0), [])
            self.assertEqual(calls, [])
            with store.connect() as db:
                db.execute("INSERT INTO demo_orders VALUES (1001.0,'EURNZD','BLOCKED_RECORD',?)",
                           ('{"note":"n","record_gate":{"slot_key":"k"}}',))
            self.assertEqual(len(rg.blocked_messages(store, 1002.0)), 1)
            self.assertEqual(len(calls), 1)
        finally:
            rg._meta_set = orig


if __name__ == '__main__':
    unittest.main()
