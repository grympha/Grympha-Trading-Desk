"""Live-Test-only BBMA agents with the Oma Ali guide's H4 trend filter, beside the live BBMA agents."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from dashboard_store import Store
from live_test import LiveTestEngine, bbma_h4_agents, build_agent, ensure_default_agents, live_strategy_agents
from live_test_bbma import BbmaH4, LiveBBMA

SETTINGS = {'bbma': {'csa_reentry': True, 'momentum_reentry': True, 'mhv': False},
            'confluence': {'min_score': 4}}


def store_with(tmp):
    store = Store(Path(tmp) / 'db.sqlite3')
    with store.connect() as db:
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('strategy_settings', json.dumps(SETTINGS)))
    return store


class H4Market:
    """Use one symbol per market (indicator frames are cached per symbol and bar times). H4 candles in a steady trend: up=True closes and mid BB end above EMA50."""
    def __init__(self, up=True, n=300):
        step = 1.0 if up else -1.0
        self.bars = [SimpleNamespace(time=1_700_000_000 + i * 14400, open=1000 + i * step,
                                     high=1000 + i * step + 2, low=1000 + i * step - 2, close=1000 + i * step + step / 2)
                     for i in range(n)]

    def candles(self, symbol, tf, count, now=None):
        assert tf == 'H4'
        return self.bars[-count:]


def plan_result(side):
    return {'setup': {'side': side, 'type': 'MOMENTUM_REENTRY', 'bar_time': 1},
            'entry_plan': {'id': 'p1', 'side': side}, 'skipped': None}


class Agents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)

    def test_copy_of_live_csa_and_momentum_only(self):
        store = store_with(self.tmp.name)
        cfg = {'symbols': ['XAUUSD', 'EURUSD'], 'signal_lookback': 9}
        got = bbma_h4_agents(cfg, store)
        self.assertEqual(sorted((b, a.config['setup']) for a, b in got),
                         [('EURUSD', 'CSA_REENTRY'), ('EURUSD', 'MOMENTUM_REENTRY'),
                          ('XAUUSD', 'CSA_REENTRY'), ('XAUUSD', 'MOMENTUM_REENTRY')])
        x = next(a for a, b in got if b == 'XAUUSD' and a.config['setup'] == 'CSA_REENTRY')
        live = next(a for a, b in live_strategy_agents(cfg, store)
                    if a.strategy_id == 'LIVE_BBMA' and b == 'XAUUSD' and a.config['setup'] == 'CSA_REENTRY')
        self.assertEqual({k: v for k, v in x.config.items() if k != 'h4_trend'}, live.config)
        self.assertEqual((x.strategy_id, x.config['h4_trend'], x.config['signal_lookback']), ('BBMA_H4', True, 9))
        self.assertEqual(x.label(), 'BBMA test · CSA re-entry · H4 trend')
        self.assertIs(type(build_agent('BBMA_H4', x.config)), BbmaH4)
        self.assertEqual(build_agent('BBMA_H4', x.config).config_id, x.config_id)
        self.assertNotEqual(x.config_id, live.config_id)

    def test_registered_following_the_live_agent(self):
        store = store_with(self.tmp.name)
        eng = LiveTestEngine(store)
        cfg = {'symbols': ['XAUUSD', 'EURUSD']}
        for a, b in live_strategy_agents(cfg, store):
            if a.strategy_id == 'LIVE_BBMA' and b == 'XAUUSD':
                eng.register(a, b, 'RUNNING')
        ensure_default_agents(eng, cfg)
        got = sorted((la.base_symbol, la.status) for la in eng.agents.values() if la.agent.strategy_id == 'BBMA_H4')
        self.assertEqual(got, [('EURUSD', 'PAUSED'), ('EURUSD', 'PAUSED'), ('XAUUSD', 'RUNNING'), ('XAUUSD', 'RUNNING')])
        ensure_default_agents(eng, cfg)                                           # idempotent
        self.assertEqual(len([1 for la in eng.agents.values() if la.agent.strategy_id == 'BBMA_H4']), 4)


class Filter(unittest.TestCase):
    def test_trade_with_the_h4_trend_is_kept(self):
        a = BbmaH4({'setup': 'MOMENTUM_REENTRY', 'h4_trend': True})
        self.assertEqual(a.filter_result(plan_result('BUY'), H4Market(up=True), 'UP', 0)['entry_plan']['id'], 'p1')
        self.assertIsNotNone(a.filter_result(plan_result('SELL'), H4Market(up=False), 'DOWN', 0)['entry_plan'])

    def test_trade_against_the_h4_trend_is_skipped(self):
        a = BbmaH4({'setup': 'MOMENTUM_REENTRY', 'h4_trend': True})
        r = a.filter_result(plan_result('BUY'), H4Market(up=False), 'DOWN', 0)
        self.assertIsNone(r['entry_plan'])
        self.assertEqual(r['skipped']['reason'], 'GUIDE_H4_TREND')
        self.assertIn('not above', r['skipped']['detail'])
        self.assertIsNone(a.filter_result(plan_result('SELL'), H4Market(up=True), 'UP', 0)['entry_plan'])

    def test_short_h4_history_skips(self):
        a = BbmaH4({'setup': 'CSA_REENTRY', 'h4_trend': True})
        r = a.filter_result(plan_result('BUY'), H4Market(up=True, n=20), 'SHORT', 0)
        self.assertIsNone(r['entry_plan'])
        self.assertIn('Insufficient H4', r['skipped']['detail'])

    def test_no_plan_untouched_and_live_mirror_unfiltered(self):
        res = {'setup': None, 'entry_plan': None}
        self.assertIs(BbmaH4({'h4_trend': True}).filter_result(res, None, 'X', 0), res)
        live = LiveBBMA({'setup': 'MOMENTUM_REENTRY'})
        r = plan_result('BUY')
        self.assertIs(live.filter_result(r, H4Market(up=False), 'DOWN', 0), r)
        self.assertNotIn('h4_trend', live.config)                                  # live agent id unchanged


if __name__ == '__main__':
    unittest.main()
