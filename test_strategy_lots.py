"""Per-strategy fixed lots (Settings → strategy popup → Pairs & lot) and the Settings suggestions report."""
import json
import tempfile
import unittest
from pathlib import Path

import test_demo_execution as demo_tests
from dashboard_store import Store
from demo_execution import DemoExecutor
from live_test import SCHEMA, VALID
from quant_agent import RESULTS_SCHEMA
from trade_controls import (controls, entry_sizing, load_strategy_lots, save_strategy_lots, validate,
                            validate_strategy_lots)


class StrategyLotRules(unittest.TestCase):
    def test_strategy_lot_wins_then_shared_then_risk(self):
        c = dict(validate({'pair_lots': {'AUDUSD': .03}}), strategy_lots={'BBMA': {'AUDUSD': .07, 'EURUSD': .02}})
        self.assertEqual(entry_sizing(c, 'AUDUSD', .01, 'BBMA')[1], .07)
        self.assertFalse(entry_sizing(c, 'AUDUSD', .01, 'BBMA')[0]['risk_enabled'])
        self.assertEqual(entry_sizing(c, 'AUDUSD', .01, 'CONFLUENCE')[1], .03)     # no own lot: shared pair lot
        self.assertEqual(entry_sizing(c, 'EURUSD', .01, 'BBMA')[1], .02)
        settings, lot = entry_sizing(c, 'EURUSD', .01, 'ORB')                      # nothing set: risk sizing
        self.assertTrue(settings['risk_enabled'])
        self.assertEqual(lot, .01)
        self.assertEqual(entry_sizing(c, 'AUDUSD')[1], .03)                         # old callers unchanged

    def test_agent_ledger_owner(self):
        c = dict(validate({}), strategy_lots={'AGENT:0123abcd': {'XAUUSD': .02}})
        self.assertEqual(entry_sizing(c, 'XAUUSD', .01, 'AGENT:0123abcd')[1], .02)
        self.assertTrue(entry_sizing(c, 'XAUUSD', .01, 'AGENT:ffffffff')[0]['risk_enabled'])

    def test_validation(self):
        for bad in ({'NOPE': {'AUDUSD': .1}}, {'BBMA': {'AUDUSD': 0}}, {'BBMA': {'AUDUSD': True}},
                    {'BBMA': {'bad symbol': .1}}, {'BBMA': {'AUDUSD': 101}}, {'AGENT:xyz': {'AUDUSD': .1}}, []):
            with self.assertRaises(ValueError):
                validate_strategy_lots(bad)
        self.assertEqual(validate_strategy_lots({'BBMA': {}, 'ORB': {'XAUUSD': 1}}), {'ORB': {'XAUUSD': 1.0}})


class StrategyLotStore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'db.sqlite3')

    def test_save_replace_remove(self):
        save_strategy_lots(self.store, 'BBMA', {'AUDUSD': .05})
        save_strategy_lots(self.store, 'CONFLUENCE', {'XAUUSD': .04})
        self.assertEqual(save_strategy_lots(self.store, 'BBMA', {'GBPUSD': .3}),
                         {'BBMA': {'GBPUSD': .3}, 'CONFLUENCE': {'XAUUSD': .04}})
        self.assertEqual(save_strategy_lots(self.store, 'BBMA', {}), {'CONFLUENCE': {'XAUUSD': .04}})
        with self.assertRaises(ValueError):
            save_strategy_lots(self.store, 'BBMA', {'AUDUSD': -1})
        self.assertEqual(load_strategy_lots(self.store), {'CONFLUENCE': {'XAUUSD': .04}})

    def test_account_save_never_wipes_strategy_lots(self):
        save_strategy_lots(self.store, 'BBMA', {'AUDUSD': .05})
        with self.store.connect() as db:   # what POST /api/controls does
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('trade_controls', json.dumps(validate({'risk_percent': 1}))))
        c = controls(self.store, {'trade_controls': {}})
        self.assertEqual(c['strategy_lots'], {'BBMA': {'AUDUSD': .05}})
        self.assertEqual(c['risk_percent'], 1)


class StrategyLotExecution(unittest.TestCase):
    setUp = demo_tests.Demo.setUp
    tearDown = demo_tests.Demo.tearDown
    result = demo_tests.Demo.result
    submit = demo_tests.Demo.submit

    def test_each_strategy_uses_its_own_lot(self):
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('trade_controls', json.dumps(validate({'pair_lots': {'AUDUSD': .03}}))))
        save_strategy_lots(self.store, 'BBMA', {'AUDUSD': .05})
        for strategy, want in (('BBMA', .05), ('CONFLUENCE', .03)):
            ex = DemoExecutor(self.mt5, self.store, self.cfg, lot=.01)
            self.submit(ex, self.result(strategy, key=strategy))
            self.assertEqual(self.mt5.sent[-1]['volume'], want)


# ---------------------------------------------------------------- suggestions report
NOW = 1_800_000_000.0


class SettingsAdvice(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'db.sqlite3')
        with self.store.connect() as db:
            db.executescript(SCHEMA)
            db.execute(RESULTS_SCHEMA)
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('strategies', json.dumps({
                'BBMA': {'symbols': ['AUDUSD', 'EURUSD']}, 'CONFLUENCE': {'symbols': ['AUDUSD', 'XAUUSD']}, 'ORB': {'symbols': ['XAUUSD']}})))
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('strategy_settings', json.dumps({
                'bbma': {}, 'confluence': {'min_score': 4, 'pair_scores': {'XAUUSD': 3}}, 'orb': {}})))
        self.n = 0

    def agent(self, aid, strategy, symbol, config, trades=(), quant=None):
        with self.store.connect() as db:
            db.execute('INSERT INTO live_test_agents VALUES (?,?,?,?,?,?,?,?)',
                       (aid, strategy, symbol, aid.split('|')[-1], json.dumps(config), 'RUNNING', '{}', NOW))
            for r in trades:
                self.n += 1
                db.execute('INSERT INTO live_test_trades VALUES (?,?,?,?)',
                           (f't{self.n}', aid, NOW, json.dumps(dict(pnl_r=r, data_quality_status=VALID))))
            if quant:
                n, avg = quant
                db.execute('INSERT INTO quant_results VALUES (?,?,?,?,?,?,?,?,?,?)',
                           (aid, strategy, symbol, aid.split('|')[-1], '', NOW - 90 * 86400, NOW, NOW, 'NO EDGE',
                            json.dumps(dict(trades=n, avg_r=avg, net_r=n * avg))))

    def build(self):
        from settings_advice import build
        return build(self.store, now=NOW)

    def test_bbma_setups_versions_add_up_and_both_negative_pair_is_flagged(self):
        self.agent('LIVE_BBMA|AUDUSD|v1', 'LIVE_BBMA', 'AUDUSD', {'setup': 'CSA_REENTRY'}, [-1] * 6, (40, -0.2))
        self.agent('LIVE_BBMA|AUDUSD|v2', 'LIVE_BBMA', 'AUDUSD', {'setup': 'CSA_REENTRY'}, [-1] * 3 + [0.5] * 2)
        self.agent('LIVE_BBMA|EURUSD|v1', 'LIVE_BBMA', 'EURUSD', {'setup': 'CSA_REENTRY'}, [1] * 12, (50, 0.3))
        r = self.build()['strategies']['BBMA']
        self.assertEqual(r['pairs']['AUDUSD']['forward']['n'], 11)               # two versions of one slot
        self.assertAlmostEqual(r['pairs']['AUDUSD']['forward']['net_r'], -8.0)
        csa = r['setups']['CSA_REENTRY']
        self.assertEqual(csa['forward']['n'], 23)
        self.assertEqual(csa['quant']['n'], 90)
        flagged = [t for t in r['tips'] if any(a.get('kind') == 'pair_off' for a in t.get('actions', []))]
        self.assertEqual([a['symbol'] for a in flagged[0]['actions']], ['AUDUSD'])

    def test_pairs_switched_off_get_no_tips(self):
        self.agent('LIVE_BBMA|AUDUSD|v1', 'LIVE_BBMA', 'AUDUSD', {'setup': 'CSA_REENTRY'}, [-1] * 12, (40, -0.2))
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('disabled_pairs', json.dumps({'BBMA': ['AUDUSD']})))
        tips = self.build()['strategies']['BBMA']['tips']
        self.assertFalse([a for t in tips for a in t.get('actions', []) if a.get('symbol') == 'AUDUSD'])

    def test_confluence_types_are_not_added_and_score_suggestion(self):
        self.agent('LIVE_CONFLUENCE|XAUUSD|a', 'LIVE_CONFLUENCE', 'XAUUSD', {'min_score': 3}, [1] * 4)
        self.agent('CONFLUENCE_SCORE|XAUUSD|b', 'CONFLUENCE_SCORE', 'XAUUSD', {'min_score': 3}, [1] * 6, (60, 0.11))
        self.agent('CONFLUENCE_SCORE|XAUUSD|c', 'CONFLUENCE_SCORE', 'XAUUSD', {'min_score': 5}, [], (5, 0.5))
        self.agent('LIVE_CONFLUENCE|AUDUSD|d', 'LIVE_CONFLUENCE', 'AUDUSD', {'min_score': 4}, [-1] * 10, (80, -0.1))
        r = self.build()['strategies']['CONFLUENCE']
        x = r['pairs']['XAUUSD']
        self.assertEqual(x['scores']['3']['forward']['n'], 6)                   # larger type only, never 4+6
        self.assertEqual(x['scores']['3']['forward']['source'], 'CONFLUENCE_SCORE')
        self.assertEqual(x['suggested'], 3)                                      # 5/5 has too few backtest trades
        self.assertEqual(x['live_score'], 3)
        self.assertIsNone(r['pairs']['AUDUSD']['suggested'])
        acts = [a for t in r['tips'] for a in t.get('actions', [])]
        self.assertIn(dict(kind='pair_score', symbol='XAUUSD', score=3), acts)
        self.assertIn(dict(kind='pair_off', symbol='AUDUSD'), acts)            # negative at its live score 4/5

    def test_promoted_agent_and_empty_desk(self):
        from settings_advice import build
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        empty = build(Store(Path(tmp.name) / 'e.sqlite3'), now=NOW)
        self.assertEqual(empty['status'], 'OK')
        self.assertEqual(empty['agents'], {})
        self.agent('SNR_ZONES|XAUUSD|z', 'SNR_ZONES', 'XAUUSD', {'mode': 'RETEST'}, [1, -1, 1], (149, 0.21))
        with self.store.connect() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('agent_execution', json.dumps({
                'SNR_ZONES|XAUUSD|z': dict(label='S&R', symbol='XAUUSD', strategy_id='SNR_ZONES', ledger='AGENT:0123abcd')})))
        a = self.build()['agents']['SNR_ZONES|XAUUSD|z']
        self.assertEqual(a['forward']['n'], 3)
        self.assertEqual(a['quant']['n'], 149)
        self.assertEqual(a['ledger'], 'AGENT:0123abcd')
        self.assertIn('short record', a['tips'][0]['text'])


if __name__ == '__main__':
    unittest.main()
