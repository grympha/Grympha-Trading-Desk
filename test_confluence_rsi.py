"""Live-Test-only Confluence agents with an H4/H1 RSI momentum check (10 Dec 2026 study) beside the live ones."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from dashboard_store import Store
from live_test import LiveTestEngine, build_agent, confluence_rsi_agents, ensure_default_agents, live_strategy_agents
from live_test_confluence import ConfluenceRsi, LiveConfluence, rsi_ok

SETTINGS = {'bbma': {'csa_reentry': True, 'momentum_reentry': True, 'mhv': False},
            'confluence': {'min_score': 4, 'pair_scores': {'XAUUSD': 3}, 'skip_extended_r': 1.5}}


def store_with(tmp, settings=SETTINGS):
    store = Store(Path(tmp) / 'db.sqlite3')
    with store.connect() as db:
        db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', ('strategy_settings', json.dumps(settings)))
    return store


class Rule(unittest.TestCase):
    def test_buy_needs_both_rsi_high(self):
        c = ConfluenceRsi.DEFAULTS_RSI
        self.assertTrue(rsi_ok('BUY', 62, 60, c))
        self.assertFalse(rsi_ok('BUY', 61.9, 70, c))
        self.assertFalse(rsi_ok('BUY', 70, 59.9, c))

    def test_sell_mirrors_the_levels(self):
        c = ConfluenceRsi.DEFAULTS_RSI
        self.assertTrue(rsi_ok('SELL', 38, 40, c))
        self.assertFalse(rsi_ok('SELL', 38.1, 30, c))
        self.assertFalse(rsi_ok('SELL', 30, 40.1, c))


class Agents(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)

    def test_copy_of_the_live_agent_on_the_low_cost_pairs_only(self):
        store = store_with(self.tmp.name)
        cfg = {'symbols': ['XAUUSD', 'EURUSD', 'BTCUSD'], 'confluence': {'sl_atr': 1.7}}
        got = {b: a for a, b in confluence_rsi_agents(cfg, store)}
        self.assertEqual(set(got), {'XAUUSD', 'BTCUSD'})                       # no forex
        x = got['XAUUSD']
        self.assertEqual((x.strategy_id, x.config['h4_rsi_min'], x.config['h1_rsi_min'], x.config['min_score'],
                          x.config['sl_atr'], x.config['skip_extended_r']), ('CONFLUENCE_RSI', 62, 60, 3, 1.7, 1.5))
        self.assertEqual(x.config['skip_hours_utc'], [240, 480])                 # 12:00-16:00 MYT
        self.assertEqual(x.label(), 'Confluence test · RSI H4 62 / H1 60 · skip 12-16 MYT')
        live = next(a for a, b in live_strategy_agents(cfg, store) if a.strategy_id == 'LIVE_CONFLUENCE' and b == 'XAUUSD')
        self.assertEqual({k: v for k, v in x.config.items() if k not in ('h4_rsi_min', 'h1_rsi_min', 'skip_hours_utc')},
                         live.config)
        self.assertIs(type(build_agent('CONFLUENCE_RSI', x.config)), ConfluenceRsi)
        self.assertEqual(build_agent('CONFLUENCE_RSI', x.config).config_id, x.config_id)

    def test_pairs_can_be_set_in_config(self):
        store = store_with(self.tmp.name)
        cfg = {'symbols': ['XAUUSD', 'EURUSD'], 'confluence_test': {'rsi_pairs': ['EURUSD']}}
        self.assertEqual([b for _, b in confluence_rsi_agents(cfg, store)], ['EURUSD'])

    def test_registered_following_the_live_agent(self):
        store = store_with(self.tmp.name)
        eng = LiveTestEngine(store)
        cfg = {'symbols': ['XAUUSD', 'BTCUSD']}
        for a, b in live_strategy_agents(cfg, store):
            if a.strategy_id == 'LIVE_CONFLUENCE' and b == 'XAUUSD':
                eng.register(a, b, 'RUNNING')
        ensure_default_agents(eng, cfg)
        got = {la.base_symbol: la.status for la in eng.agents.values() if la.agent.strategy_id == 'CONFLUENCE_RSI'}
        self.assertEqual(got, {'XAUUSD': 'RUNNING', 'BTCUSD': 'PAUSED'})
        ensure_default_agents(eng, cfg)                                           # idempotent
        self.assertEqual(len([1 for la in eng.agents.values() if la.agent.strategy_id == 'CONFLUENCE_RSI']), 2)


class Evaluate(unittest.TestCase):
    def run_with(self, side, h4, h1, now=0):
        agent = ConfluenceRsi(dict(LiveConfluence().config, **ConfluenceRsi.DEFAULTS_RSI))
        sig = dict(side=side, extra={'signal_id': 'XAUUSD:1:' + side, 'setup': 'CONFLUENCE_4of5'})
        state = {}
        with mock.patch.object(LiveConfluence, 'evaluate', return_value=sig), \
                mock.patch.object(ConfluenceRsi, '_rsi', return_value=(h4, h1)):
            out = agent.evaluate(now, SimpleNamespace(symbol='XAUUSD'), [1], 0.01, state, market=object(), symbol='XAUUSD')
        return out, state.get('_emit', [])

    def test_signal_kept_when_momentum_agrees(self):
        out, ev = self.run_with('BUY', 65, 61)
        self.assertEqual(out['side'], 'BUY'); self.assertEqual(ev, [])

    def test_signal_skipped_and_logged_when_momentum_disagrees(self):
        out, ev = self.run_with('SELL', 45, 35)
        self.assertIsNone(out)
        self.assertEqual((ev[0]['event'], ev[0]['reason']), ('SKIP', 'RSI_MOMENTUM'))
        self.assertIn('H4 RSI 45.0', ev[0]['detail'])

    def test_skips_12_to_16_myt(self):
        for hhmm, kept in ((3 * 60 + 59, True), (4 * 60, False), (7 * 60 + 59, False), (8 * 60, True)):   # UTC
            out, ev = self.run_with('BUY', 65, 61, now=86400 * 3 + hhmm * 60)
            self.assertEqual(out is not None, kept, hhmm)
            if not kept:
                self.assertEqual(ev[0]['reason'], 'SKIP_HOURS')


if __name__ == '__main__':
    unittest.main()
