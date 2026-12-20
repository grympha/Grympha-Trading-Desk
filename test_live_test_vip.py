"""VIP_SIGNALS paper agent: replays parsed channel posts (four versions). No MT5, temp DB."""
import json
import tempfile
import unittest
from pathlib import Path

import vip_feed
from dashboard_store import Store
from live_test import SCHEMA
from live_test_vip import MODES, VipSignals
from lt_testkit import q

T0 = 1_797_000_000.0
SELL = dict(side='SELL', lo=3700.0, hi=3710.0, sl=3717.0, tps=[3690.0, 3685.0, 3680.0])


class VipAgentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 't.sqlite3')
        with self.store.connect() as db:
            db.executescript(SCHEMA)

    def tearDown(self):
        self.tmp.cleanup()

    def agent(self, mode):
        return VipSignals({'mode': mode}, store=self.store)

    def ev(self, agent, state, t, bid, spread=0.3):
        return agent.evaluate(t, q(bid, bid + spread, t), [], .01, state, market=object(), symbol='XAUUSD')

    def post(self, sig=SELL, t=T0, mid=1):
        self.assertTrue(vip_feed.add(self.store, mid, t, sig))

    def test_add_dedups_by_message_id(self):
        self.post()
        self.assertFalse(vip_feed.add(self.store, 1, T0, SELL))
        self.assertEqual(len(vip_feed.recent(self.store, 0)), 1)

    def test_market_be_enters_at_once_with_half_off_at_tp1(self):
        self.post()
        a, st = self.agent('market_be'), {}
        s = self.ev(a, st, T0 + 20, 3698.0)
        self.assertEqual((s['side'], s['initial_sl'], s['initial_tp']), ('SELL', 3717.0, 3680.0))
        self.assertEqual(s['extra']['partial_price'], 3690.0)
        self.assertEqual((s['extra']['partial_fraction'], s['extra']['be_on_partial']), (0.5, True))
        self.assertEqual(s['entry_candle_end'], T0 + 20 + 24 * 3600)
        self.assertIsNone(self.ev(a, st, T0 + 35, 3698.0))          # taken once

    def test_market_skips_old_posts_and_price_past_tp1(self):
        self.post(t=T0 - 400)
        self.assertIsNone(self.ev(self.agent('market_be'), {}, T0, 3698.0))
        self.post(t=T0, mid=2)
        self.assertIsNone(self.ev(self.agent('market_be'), {}, T0 + 20, 3689.0))

    def test_market_tp1_takes_all_at_tp1(self):
        self.post()
        s = self.ev(self.agent('market_tp1'), {}, T0 + 20, 3698.0)
        self.assertEqual(s['initial_tp'], 3690.0)
        self.assertNotIn('partial_price', s['extra'])

    def test_zone_waits_for_near_edge_then_expires(self):
        self.post()
        a, st = self.agent('zone_be'), {}
        self.assertIsNone(self.ev(a, st, T0 + 20, 3695.0))
        s = self.ev(a, st, T0 + 3600, 3700.1)
        self.assertEqual((s['side'], s['initial_tp'], s['extra']['partial_price']), ('SELL', 3680.0, 3690.0))
        self.post(mid=2, t=T0 + 4000)
        self.assertIsNone(self.ev(a, st, T0 + 4000 + 6 * 3600 + 15, 3705.0))   # expired unfilled

    def test_buy_zone_fills_on_ask(self):
        self.post(dict(side='BUY', lo=3670.0, hi=3680.0, sl=3663.0, tps=[3690.0, 3696.0, 3700.0]))
        s = self.ev(self.agent('zone_be'), {}, T0 + 60, 3679.6)            # ask 3679.9 <= 3680
        self.assertEqual(s['side'], 'BUY')

    def test_cap2_stops_after_two_losses_today(self):
        a = self.agent('market_be_cap2')
        aid = f'VIP_SIGNALS|XAUUSD|{a.config_id}'
        with self.store.connect() as db:
            for i in range(2):
                db.execute('INSERT INTO live_test_trades VALUES (?,?,?,?)',
                           (f't{i}', aid, T0 - 100, json.dumps({'pnl_r': -1.0})))
        self.post()
        self.assertIsNone(self.ev(a, {}, T0 + 20, 3698.0))
        self.assertIsNotNone(self.ev(self.agent('market_be'), {}, T0 + 20, 3698.0))

    def test_no_store_no_signal(self):
        self.assertIsNone(VipSignals({'mode': 'market_be'}).evaluate(T0, q(3698, 3698.3, T0), [], .01, {},
                                                                    market=object(), symbol='XAUUSD'))

    def test_handle_logs_and_confirms_once(self):
        sent = []
        text = 'Gold Sell @ 3700 - 3710\nSl: 3717\nTp1: 3690\nTp2: 3685\nTp3: 3680'
        self.assertEqual(vip_feed.handle(self.store, 7, T0, text, notify=sent.append)['side'], 'SELL')
        self.assertIsNone(vip_feed.handle(self.store, 7, T0, text, notify=sent.append))
        self.assertIsNone(vip_feed.handle(self.store, 8, T0, 'TP3 hit', notify=sent.append))
        self.assertEqual(sent, ['VIP logged (paper): SELL 3700-3710, SL 3717, TP 3690/3685/3680'])

    def test_registered_paused_and_can_trade_live(self):
        import agent_execution
        from live_test import LiveTestEngine, ensure_default_agents
        eng = LiveTestEngine(self.store)
        ensure_default_agents(eng, {})
        vip = [la for la in eng.agents.values() if la.agent.strategy_id == 'VIP_SIGNALS']
        self.assertEqual(sorted(la.agent.config['mode'] for la in vip), sorted(MODES))
        self.assertTrue(all(la.status == 'PAUSED' and la.symbol == 'XAUUSD' for la in vip))
        # 20 Dec 2026: the user lifted the paper-only block; Trade live works like any other agent.
        agent_execution.set_enabled(self.store, vip[0].id, True)
        self.assertEqual(list(agent_execution.load(self.store)), [vip[0].id])
        self.assertEqual(agent_execution.sync_licence(self.store, [vip[0].id])['on'], [vip[0].id])


    def test_channel_match_ignores_styled_letters(self):
        styled = '\U0001d404\U0001d40b\U0001d408\U0001d413\U0001d404 \U0001d413\U0001d411\U0001d400\U0001d403\U0001d408\U0001d40d\U0001d406 \U0001d406\U0001d411\U0001d40e\U0001d414\U0001d40f \U0001f1fa\U0001f1f8'
        self.assertTrue(vip_feed.matches(styled, 'ELITE TRADING GROUP'))
        self.assertFalse(vip_feed.matches('Other channel', 'ELITE TRADING GROUP'))

    def test_listener_only_for_the_bots_own_database(self):
        self.assertIsNone(vip_feed.start(self.store, {}))


if __name__ == '__main__':
    unittest.main()
