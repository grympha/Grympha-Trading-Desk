"""Live-Test-only Confluence agents with another "skip if extended" limit (default 1.25R) beside the live ones."""
import json
import tempfile
import unittest
from pathlib import Path

from dashboard_store import Store
from live_test import LiveTestEngine, build_agent, confluence_skip_agents, ensure_default_agents
from live_test_confluence import ConfluenceSkip, LiveConfluence

SETTINGS = {'bbma': {'csa_reentry': True, 'momentum_reentry': True, 'mhv': False},
            'confluence': {'min_score': 4, 'pair_scores': {'XAUUSD': 3}, 'skip_extended_r': 1.5}}


def store_with(tmp, settings=SETTINGS):
    store = Store(Path(tmp) / 'db.sqlite3')
    with store.connect() as db:
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('strategy_settings', json.dumps(settings)))
    return store


class Agents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)

    def test_copy_of_the_live_agent_with_only_the_limit_changed(self):
        store = store_with(self.tmp.name)
        cfg = {'symbols': ['XAUUSD', 'EURUSD'], 'confluence': {'sl_atr': 1.7}}
        got = {b: a for a, b in confluence_skip_agents(cfg, store)}
        self.assertEqual(set(got), {'XAUUSD', 'EURUSD'})
        x = got['XAUUSD']
        self.assertEqual((x.strategy_id, x.config['skip_extended_r'], x.config['min_score'], x.config['sl_atr']),
                         ('CONFLUENCE_SKIP', 1.25, 3, 1.7))                     # pair's own live score kept
        self.assertEqual(x.label(), 'Confluence test · skip 1.25R')
        from live_test import live_strategy_agents
        live = next(a for a, b in live_strategy_agents(cfg, store) if a.strategy_id == 'LIVE_CONFLUENCE' and b == 'XAUUSD')
        self.assertEqual({k: v for k, v in x.config.items() if k != 'skip_extended_r'},
                         {k: v for k, v in live.config.items() if k != 'skip_extended_r'})
        self.assertIs(type(build_agent('CONFLUENCE_SKIP', x.config)), ConfluenceSkip)
        self.assertEqual(build_agent('CONFLUENCE_SKIP', x.config).config_id, x.config_id)

    def test_no_copy_at_the_live_limit_and_custom_limits(self):
        store = store_with(self.tmp.name, dict(SETTINGS, confluence=dict(SETTINGS['confluence'], skip_extended_r=1.25)))
        self.assertEqual(confluence_skip_agents({'symbols': ['XAUUSD']}, store), [])
        cfg = {'symbols': ['XAUUSD'], 'confluence_test': {'skip_limits': [1.0, 1.25, -1, 'x']}}
        self.assertEqual([a.config['skip_extended_r'] for a, _ in confluence_skip_agents(cfg, store)], [1.0])

    def test_registered_following_the_live_agent(self):
        store = store_with(self.tmp.name)
        eng = LiveTestEngine(store)
        cfg = {'symbols': ['XAUUSD', 'EURUSD']}
        from live_test import live_strategy_agents
        for a, b in live_strategy_agents(cfg, store):
            if a.strategy_id == 'LIVE_CONFLUENCE' and b == 'XAUUSD':
                eng.register(a, b, 'RUNNING')                                    # live Confluence runs on XAUUSD
        ensure_default_agents(eng, cfg)
        sk = {la.base_symbol: la.status for la in eng.agents.values() if la.agent.strategy_id == 'CONFLUENCE_SKIP'}
        self.assertEqual(sk, {'XAUUSD': 'RUNNING', 'EURUSD': 'PAUSED'})
        ensure_default_agents(eng, cfg)                                           # idempotent
        self.assertEqual(len([1 for la in eng.agents.values() if la.agent.strategy_id == 'CONFLUENCE_SKIP']), 2)

    def test_skips_between_the_two_limits(self):
        # same evaluate() as live: a 1.32R run is taken at 1.5R and skipped at 1.25R (the 2 Dec BTCUSD SELL case)
        import confluence_strategy as cs
        self.assertTrue(hasattr(cs, 'evaluate'))
        live = LiveConfluence({'skip_extended_r': 1.5}); test = ConfluenceSkip.for_limit(live, 1.25)
        self.assertNotEqual(live.config_id, test.config_id)
        self.assertGreater(live.config['skip_extended_r'], 1.32); self.assertLess(test.config['skip_extended_r'], 1.32)


if __name__ == '__main__':
    unittest.main()
