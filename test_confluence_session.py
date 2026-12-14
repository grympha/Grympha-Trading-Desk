"""Live-Test-only Confluence copy that skips 09:00-15:00 MYT (14 Dec 2026 1-year hour study)."""
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from live_test import LiveTestEngine, build_agent, confluence_session_agents, ensure_default_agents, live_strategy_agents
from live_test_confluence import ConfluenceSession, LiveConfluence
from test_confluence_rsi import store_with


class Agents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)

    def test_copy_of_the_live_agent_on_metals_and_crypto(self):
        store = store_with(self.tmp.name)
        cfg = {'symbols': ['XAUUSD', 'XAGUSD', 'EURUSD', 'BTCUSD', 'ETHUSD', 'XAUEUR']}
        got = {b: a for a, b in confluence_session_agents(cfg, store)}
        self.assertEqual(set(got), {'XAUUSD', 'XAGUSD', 'BTCUSD', 'ETHUSD'})
        x = got['XAUUSD']
        self.assertEqual((x.strategy_id, x.config['skip_hours_utc']), ('CONFLUENCE_SESSION', [60, 420]))
        self.assertEqual(x.label(), 'Confluence test · skip 09-15 MYT')
        live = next(a for a, b in live_strategy_agents(cfg, store) if a.strategy_id == 'LIVE_CONFLUENCE' and b == 'XAUUSD')
        self.assertEqual({k: v for k, v in x.config.items() if k != 'skip_hours_utc'}, live.config)
        self.assertEqual(build_agent('CONFLUENCE_SESSION', x.config).config_id, x.config_id)

    def test_registered_following_the_live_agent(self):
        store = store_with(self.tmp.name)
        eng = LiveTestEngine(store)
        cfg = {'symbols': ['XAUUSD', 'BTCUSD']}
        for a, b in live_strategy_agents(cfg, store):
            if a.strategy_id == 'LIVE_CONFLUENCE' and b == 'XAUUSD':
                eng.register(a, b, 'RUNNING')
        ensure_default_agents(eng, cfg)
        got = {la.base_symbol: la.status for la in eng.agents.values() if la.agent.strategy_id == 'CONFLUENCE_SESSION'}
        self.assertEqual(got, {'XAUUSD': 'RUNNING', 'BTCUSD': 'PAUSED'})


class Evaluate(unittest.TestCase):
    def test_skips_09_to_15_myt(self):
        agent = ConfluenceSession(dict(LiveConfluence().config, **ConfluenceSession.DEFAULTS_SESSION))
        sig = dict(side='BUY', extra={'signal_id': 'XAUUSD:1:BUY', 'setup': 'CONFLUENCE_4of5'})
        for hhmm, kept in ((59, True), (60, False), (6 * 60 + 59, False), (7 * 60, True)):   # UTC
            state = {}
            with mock.patch.object(LiveConfluence, 'evaluate', return_value=sig):
                out = agent.evaluate(86400 * 3 + hhmm * 60, SimpleNamespace(symbol='XAUUSD'), [1], .01, state,
                                     market=object(), symbol='XAUUSD')
            self.assertEqual(out is not None, kept, hhmm)
            if not kept:
                self.assertEqual(state['_emit'][0]['reason'], 'SKIP_HOURS')


if __name__ == '__main__':
    unittest.main()
