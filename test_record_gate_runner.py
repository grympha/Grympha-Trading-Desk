"""Pair-record gate replay runner: slots, rows from results, failed run keeps old verdicts."""
import json
import time
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import record_gate as rg
import record_gate_runner as runner
from dashboard_store import Store
from live_test import VALID, LiveTestEngine, build_agent

DAY = 86400


class Fake:
    def __init__(self, strategy_id='LIVE_CONFLUENCE', config_id='c1', config=None):
        self.strategy_id, self.config_id, self.config = strategy_id, config_id, config or {}


def result(n, start, end, pnl=-1.0, symbol='EURUSD', agent=None):
    agent = agent or Fake()
    trades = [dict(pnl_r=pnl, entry_time=start + i, data_quality_status=VALID) for i in range(n)]
    return dict(strategy_id=agent.strategy_id, symbol=symbol, config_id=agent.config_id, start=start, end=end,
                trades=trades)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.store = Store(self.dir / 'db.sqlite3')
        LiveTestEngine(self.store)            # creates the Live Test tables


class Slots(Base):
    CFG = {'symbols': ['XAUUSD'], 'confluence': {'symbols': ['XAUUSD']}, 'live_test_extra_symbols': ['EURNZD']}

    def test_slots_excludes_extra_pairs(self):
        keys = [k for k, _, _ in rg.slots(self.CFG, self.store)]
        self.assertFalse([k for k in keys if 'EURNZD' in k])
        self.assertIn('LIVE_BBMA|XAUUSD|CSA_REENTRY', keys)
        self.assertTrue([k for k in keys if k.startswith('LIVE_CONFLUENCE|XAUUSD|')])

    def test_slots_include_live_agents(self):
        a = build_agent('SNR_ZONES', {})
        aid = f'SNR_ZONES|XAUUSD|{a.config_id}'
        with self.store.connect() as db:
            db.execute('INSERT INTO live_test_agents VALUES (?,?,?,?,?,?,?,?)',
                       (aid, 'SNR_ZONES', 'XAUUSD', a.config_id, json.dumps(a.config), 'RUNNING', '{}', 0))
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('agent_execution', json.dumps(
                {aid: dict(label='x', symbol='XAUUSD', strategy_id='SNR_ZONES', ledger='AGENT:1', enabled_epoch=1)})))
        slots = rg.slots(self.CFG, self.store)
        self.assertIn(f"SNR_ZONES|XAUUSD|{a.config.get('setup', '')}", [k for k, _, _ in slots])
        # a stored agent that is not switched on is not a slot
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('agent_execution', '{}'))
        self.assertNotIn('SNR_ZONES', [a.strategy_id for _, a, _ in rg.slots(self.CFG, self.store)])


class Rows(Base):
    def test_rows_from_results(self):
        s1, s2 = Fake(config_id='a'), Fake(config_id='b')
        slots = [('LIVE_CONFLUENCE|EURUSD|', s1, 'EURUSD'), ('LIVE_CONFLUENCE|GBPUSD|', s2, 'GBPUSD')]
        end = 1_000_000_000.0
        results = [result(40, end - 100 * DAY, end, symbol='GBPUSD', agent=s2),      # out of order on purpose
                   result(40, end - 365 * DAY, end, symbol='EURUSD', agent=s1)]
        rows = runner.rows_from_results(slots, results, 5.0)
        self.assertEqual([r['slot_key'] for r in rows], [k for k, _, _ in slots])
        self.assertEqual([r['verdict'] for r in rows], ['LOSING', 'TOO_FEW'])
        self.assertEqual(rows[0]['trades'], 40)
        rg.save_run(self.store, rows, False, 5.0)
        got = {r['slot_key']: r['verdict'] for r in rg.view(self.store)}
        self.assertEqual(got['LIVE_CONFLUENCE|GBPUSD|'], 'TOO_FEW')

    def test_r_values_sorted_by_entry_time(self):
        s = Fake()
        end = 1_000_000_000.0
        res = result(0, end - 365 * DAY, end, agent=s)
        # winners first in time, losers later, listed in reverse: halves must follow time order
        res['trades'] = [dict(pnl_r=-1.0, entry_time=end - 10 * DAY + i, data_quality_status=VALID) for i in range(20)] + \
                        [dict(pnl_r=1.0, entry_time=end - 300 * DAY + i, data_quality_status=VALID) for i in range(20)]
        row = runner.rows_from_results([('k', s, 'EURUSD')], [res], 1.0)[0]
        self.assertEqual((row['h1_r'], row['h2_r']), (20.0, -20.0))


    def test_only_valid_trades_and_none_pnl(self):
        s = Fake()
        end = 1_000_000_000.0
        res = result(40, end - 365 * DAY, end, agent=s)
        res['trades'] += [dict(pnl_r=-5.0, entry_time=end - i, data_quality_status='DATA_GAP') for i in range(10)]
        res['trades'].append(dict(pnl_r=None, entry_time=end - 99, data_quality_status=VALID))
        row = runner.rows_from_results([('k', s, 'EURUSD')], [res], 1.0)[0]
        self.assertEqual((row['trades'], row['net_r']), (41, -40.0))


class Failed(Base):
    def test_failed_run_keeps_old_verdicts(self):
        cfg = dict(TestSlotsCfg)
        cfgp = self.dir / 'config.json'
        cfgp.write_text(json.dumps(cfg), encoding='utf-8')
        old = [dict(strategy='LIVE_BBMA', symbol='XAUUSD', setup='CSA_REENTRY', config_id='c', start=0.0, end=1.0,
                    trades=40, net_r=3.0, h1_r=1.0, h2_r=2.0, verdict='OK', created=1.0)]
        rg.save_run(self.store, old, True, 1.0)
        before = rg.view(self.store)

        def boom(*a, **k):
            raise RuntimeError('mt5 down')

        argv = ['--monthly', '--db', str(self.dir / 'db.sqlite3'), '--config', str(cfgp)]
        self.assertEqual(runner.main(argv, mt5=object(), run=boom), 1)
        self.assertEqual(rg.view(self.store), before)
        with self.store.connect() as db:
            err = db.execute('SELECT value FROM meta WHERE key=?', (rg.ERROR_KEY,)).fetchone()[0]
        self.assertEqual(json.loads(err), 'mt5 down')
        self.assertEqual(self.store.snapshot()['meta'][rg.ERROR_KEY], 'mt5 down')  # snapshot json.loads every meta value

        def ok(jobs, start, end, cfg, mt5, log=print, management=None):
            return [result(40, start, end, 1.0, symbol=b, agent=a) for a, b in jobs]

        self.assertEqual(runner.main(argv, mt5=object(), run=ok), 0)
        with self.store.connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM meta WHERE key=?', (rg.ERROR_KEY,)).fetchone())
        self.assertTrue(all(r['verdict'] == 'OK' for r in rg.view(self.store)))
        self.assertGreater(len(rg.view(self.store)), 1)

        only = argv + ['--slots', 'LIVE_BBMA|XAUUSD|CSA_REENTRY']
        seen = []
        self.assertEqual(runner.main(only, mt5=object(), run=lambda jobs, *a, **k: seen.append(len(jobs)) or ok(jobs, *a, **k)), 0)
        self.assertEqual(seen, [1])


class KeyRoundTrip(Base):
    """The key the runner saves a slot under must equal the key the runtime check derives for its signal."""
    CFG = {'symbols': ['XAUUSD'], 'confluence': {'symbols': ['XAUUSD']}, 'orb': {'symbols': ['XAUUSD']}}

    def runtime_key(self, signal):
        r = rg.check(self.store, signal, self.CFG)
        self.assertNotIn('error', r)
        return r['slot_key']

    def test_live_strategies(self):
        keys = [k for k, _, _ in rg.slots(self.CFG, self.store)]
        for sig, key in ((dict(strategy='BBMA', setup='CSA_REENTRY', symbol='XAUUSD.m'), 'LIVE_BBMA|XAUUSD|CSA_REENTRY'),
                         (dict(strategy='CONFLUENCE', symbol='XAUUSD'), 'LIVE_CONFLUENCE|XAUUSD|'),
                         (dict(strategy='ORB', symbol='XAUUSD'), 'LIVE_ORB|XAUUSD|')):
            self.assertEqual(self.runtime_key(sig), key)
            self.assertIn(key, keys)

    def test_agent_signal(self):
        import agent_execution
        a = build_agent('SNR_ZONES', {})
        aid = f'SNR_ZONES|XAUUSD|{a.config_id}'
        with self.store.connect() as db:
            db.execute('INSERT INTO live_test_agents VALUES (?,?,?,?,?,?,?,?)',
                       (aid, 'SNR_ZONES', 'XAUUSD', a.config_id, json.dumps(a.config), 'RUNNING', '{}', 0))
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('agent_execution', json.dumps(
                {aid: dict(label='x', symbol='XAUUSD', strategy_id='SNR_ZONES', ledger='AGENT:1', enabled_epoch=1)})))
        pos = dict(side='BUY', entry_price=2000.0, initial_sl=1990.0, initial_tp=2020.0, trade_id='t1', symbol='XAUUSD.m')
        sig = agent_execution.signal_from(pos, dict(label='x', strategy_id='SNR_ZONES'), aid, 1000.0)
        self.assertTrue(agent_execution.is_agent(sig['strategy']))
        keys = [k for k, _, _ in rg.slots(self.CFG, self.store)]
        self.assertIn(self.runtime_key(sig), keys)
        self.assertEqual(self.runtime_key(sig), f"SNR_ZONES|XAUUSD|{a.config.get('setup', '')}")


def ts(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=timezone.utc).timestamp()


class Due(Base):
    def setUp(self):
        super().setUp()
        rg._ensure(self.store)
        self.agents = [('K|A|', Fake(config_id='new'), 'A')]
        self.fn = lambda cfg, store: self.agents

    def due(self, now):
        return runner.due(self.store, {}, now, slots_fn=self.fn)

    def meta(self, key, value):
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (key, json.dumps(value)))

    def stored(self, cid):
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO record_gate (slot_key, config_id) VALUES (?,?)', ('K|A|', cid))

    def test_due_first_weekend(self):
        self.assertEqual(self.due(ts(2026, 12, 5)), (True, None))
        self.meta(rg.LAST_MONTHLY_KEY, ts(2026, 12, 5))
        self.assertEqual(self.due(ts(2026, 12, 12)), (False, None))
        self.assertEqual(self.due(ts(2026, 12, 6)), (False, None))
        self.assertEqual(self.due(ts(2026, 12, 4)), (False, None))   # Friday

    def test_monthly_catch_up(self):
        self.assertEqual(self.due(ts(2026, 12, 4)), (False, None))   # Fri 4th: before the first weekend
        self.assertEqual(self.due(ts(2026, 12, 7)), (False, None))   # Mon 7th: first week, not a weekend
        self.assertEqual(self.due(ts(2026, 12, 8)), (True, None))    # Tue 8th, no run this month: catch up
        self.meta(rg.LAST_MONTHLY_KEY, ts(2026, 12, 5))
        self.assertEqual(self.due(ts(2026, 12, 8)), (False, None))   # already ran this month
        self.assertEqual(self.due(ts(2027, 1, 12)), (True, None))    # last run was last month

    def test_due_changed_config_within_24h(self):
        self.meta(rg.LAST_MONTHLY_KEY, ts(2026, 12, 5))
        self.stored('old')
        t0 = ts(2026, 12, 9)
        self.assertEqual(self.due(t0), (False, None))                 # first seen now
        self.assertEqual(self.due(t0 + 3600), (True, ['K|A|']))
        self.assertEqual(self.due(t0 + 24 * 3600), (False, None))     # gave up after 24 h
        self.stored('new')                                            # config matches again
        self.assertEqual(self.due(t0 + 25 * 3600), (False, None))
        with self.store.connect() as db:
            v = db.execute('SELECT value FROM meta WHERE key=?', ('record_gate_pending',)).fetchone()[0]
        self.assertEqual(json.loads(v), {})

    def test_no_stored_row_is_not_changed(self):
        self.meta(rg.LAST_MONTHLY_KEY, ts(2026, 12, 5))
        self.assertEqual(self.due(ts(2026, 12, 9)), (False, None))
        self.assertEqual(self.due(ts(2026, 12, 9) + 7200), (False, None))

    def test_not_due_while_running(self):
        with patch.object(runner, 'status', return_value={'state': 'RUNNING'}):
            self.assertEqual(self.due(ts(2026, 12, 5)), (False, None))

    def test_backoff_after_failed_job(self):
        now = ts(2026, 12, 5)
        for state in ('FAILED', 'INTERRUPTED'):
            with patch.object(runner, 'status', return_value={'state': state, 'finished': now - 3600}):
                self.assertEqual(self.due(now), (False, None))
            with patch.object(runner, 'status', return_value={'state': state, 'finished': now - 7 * 3600}):
                self.assertEqual(self.due(now), (True, None))

    def test_backoff_applies_to_rechecks(self):
        self.meta(rg.LAST_MONTHLY_KEY, ts(2026, 12, 5))
        self.stored('old')
        t0 = ts(2026, 12, 9)
        self.due(t0)
        with patch.object(runner, 'status', return_value={'state': 'FAILED', 'finished': t0 + 3000}):
            self.assertEqual(self.due(t0 + 3600), (False, None))
        with patch.object(runner, 'status', return_value={'state': 'FAILED', 'finished': t0 + 3000}):
            self.assertEqual(self.due(t0 + 3000 + 7 * 3600), (True, ['K|A|']))

    def test_recheck_success_clears_pending(self):
        self.meta(rg.LAST_MONTHLY_KEY, ts(2026, 12, 5))
        self.stored('old')
        t0 = ts(2026, 12, 9)
        self.due(t0)
        self.assertEqual(self.due(t0 + 3600), (True, ['K|A|']))
        row = dict(verdict='OK', trades=40, net_r=1.0, h1_r=.5, h2_r=.5, slot_key='K|A|', strategy='K',
                   symbol='A', setup='', config_id='new', start=0, end=1, created=t0)
        rg.save_run(self.store, [row], False, t0 + 3700)
        self.assertEqual(self.due(t0 + 3800), (False, None))
        with self.store.connect() as db:
            v = db.execute('SELECT value FROM meta WHERE key=?', ('record_gate_pending',)).fetchone()[0]
        self.assertEqual(json.loads(v), {})


TestSlotsCfg = Slots.CFG


class Status(Base):
    def test_status_none_before_any_run(self):
        self.assertIsNone(runner.status(self.store))

    def test_run_owned_by_another_dashboard(self):
        import os, tempfile
        from pathlib import Path
        log = Path(tempfile.mkdtemp()) / 'run.log'
        now = time.time()

        def state(text, age):
            log.write_text(text, encoding='utf-8')
            os.utime(log, (now - age, now - age))
            runner._save(self.store, dict(state='RUNNING', pid=-1, started=now - age, finished=None))
            with patch.object(runner, 'LOG', log), patch.object(runner, '_proc', None):
                return runner.status(self.store, now=now)['state']

        self.assertEqual(state('XAUUSD ...\nSaved 1 verdicts, 0 state changes.\n', 5), 'DONE')
        self.assertEqual(state('Record gate: 3 slots\n', 60), 'RUNNING')
        self.assertEqual(state('Record gate: 3 slots\n', runner.STALE_LOG + 60), 'INTERRUPTED')
        log.write_text('Saved 1 verdicts, 0 state changes.\n', encoding='utf-8')  # finished, but marked interrupted earlier
        runner._save(self.store, dict(state='INTERRUPTED', pid=-1, started=now - 100, finished=now - 5))
        with patch.object(runner, 'LOG', log):
            self.assertEqual(runner.status(self.store, now=now)['state'], 'DONE')


if __name__ == '__main__':
    unittest.main()
