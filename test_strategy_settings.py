import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd

import strategy_settings as ss
from bbma_bot import find_setup
from dashboard_server import build_server
from dashboard_store import Store
from test_bbma import CFG

GOOD = {'bbma': {'csa_reentry': True, 'momentum_reentry': False, 'mhv': True}, 'confluence': {'min_score': 5, 'pair_scores': {'XAUUSD': 3}, 'skip_extended_r': 1.5}, 'orb': {'trade': False, 'skip_weekdays': [2, 3], 'skip_months': [12], 'signals_per_day': 1, 'sl_multiplier': 0.9, 'buy_sl_buffer_points': 60, 'sell_sl_buffer_points': 100, 'tp_mode': 'dynamic', 'fixed_rr': 2.0}}


class StrategySettings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.store = Store(Path(self.tmp.name) / 'd.sqlite3')

    def tearDown(self):
        self.tmp.cleanup()

    def test_defaults_follow_config_until_saved(self):
        cfg = {'enable_mhv': True, 'confluence': {'min_score': 3}}
        self.assertEqual(ss.load(self.store, cfg), {'bbma': {'csa_reentry': True, 'momentum_reentry': True, 'mhv': True}, 'confluence': {'min_score': 3, 'pair_scores': {}, 'skip_extended_r': 1.5}, 'orb': {'trade': False, 'skip_weekdays': [2, 3], 'skip_months': [12], 'signals_per_day': 1, 'sl_multiplier': 0.9, 'buy_sl_buffer_points': 60, 'sell_sl_buffer_points': 100, 'tp_mode': 'dynamic', 'fixed_rr': 2.0}})
        ss.save(self.store, GOOD)
        self.assertEqual(ss.load(self.store, cfg), GOOD)

    def test_skip_if_extended(self):
        on = ss.validate({**GOOD, 'confluence': {'min_score': 4, 'skip_extended_r': 2}})
        self.assertEqual(on['confluence']['skip_extended_r'], 2.0)
        for off in (0, None):
            self.assertEqual(ss.validate({**GOOD, 'confluence': {'min_score': 4, 'skip_extended_r': off}})['confluence']['skip_extended_r'], 0.0)
        for bad in (0.2, 9, '1.5', True):
            with self.assertRaises(ValueError):
                ss.validate({**GOOD, 'confluence': {'min_score': 4, 'skip_extended_r': bad}})

    def test_pair_scores(self):
        s = ss.validate({**GOOD, 'confluence': {'min_score': 4, 'pair_scores': {'XAUUSD': 3, 'XAGUSD': 5, 'EURUSD': 4}}})
        self.assertEqual(s['confluence'], {'min_score': 4, 'pair_scores': {'XAGUSD': 5, 'XAUUSD': 3}, 'skip_extended_r': 1.5})  # 4 = default, dropped
        self.assertEqual([ss.confluence_score(s, p) for p in ('XAUUSD', 'XAGUSD', 'EURUSD')], [3, 5, 4])
        old = ss.validate({**GOOD, 'confluence': {'min_score': 5}})     # saved before per-pair scores existed
        self.assertEqual(old['confluence'], {'min_score': 5, 'pair_scores': {}, 'skip_extended_r': 1.5})  # saved before skip-if-extended: default 1.5
        for bad in ({'XAUUSD': 2}, {'XAUUSD': '3'}, {'XAU USD': 3}, {'': 3}, ['XAUUSD'], {'XAUUSD': True}):
            with self.assertRaises(ValueError):
                ss.validate({**GOOD, 'confluence': {'min_score': 4, 'pair_scores': bad}})
        with self.assertRaises(ValueError):
            ss.validate({**GOOD, 'confluence': {'min_score': 4, 'other': 1}})

    def test_validation(self):
        bad = [
            {'bbma': GOOD['bbma']},
            {**GOOD, 'confluence': {'min_score': 2}},
            {**GOOD, 'confluence': {'min_score': '5'}},
            {**GOOD, 'bbma': {**GOOD['bbma'], 'mhv': 'yes'}},
            {**GOOD, 'bbma': {'csa_reentry': False, 'momentum_reentry': False, 'mhv': False}},
            {**GOOD, 'bbma': {**GOOD['bbma'], 'extra': True}},
            {**GOOD, 'orb': {'trade': 'yes'}},
            {**GOOD, 'orb': {**GOOD['orb'], 'trade': 'yes'}},
            {**GOOD, 'orb': {**GOOD['orb'], 'skip_weekdays': [0, 1, 2, 3, 4]}},
            {**GOOD, 'orb': {**GOOD['orb'], 'skip_weekdays': [5]}},
            {**GOOD, 'orb': {**GOOD['orb'], 'skip_months': list(range(1, 13))}},
            {**GOOD, 'orb': {**GOOD['orb'], 'signals_per_day': 4}},
            {**GOOD, 'orb': {**GOOD['orb'], 'sl_multiplier': 1.5}},
            {**GOOD, 'orb': {**GOOD['orb'], 'tp_mode': 'trailing'}},
            {**GOOD, 'orb': {**GOOD['orb'], 'fixed_rr': 9}},
        ]
        for value in bad:
            with self.assertRaises(ValueError):
                ss.validate(value)

    def test_settings_saved_before_orb_keep_their_values(self):
        with self.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('strategy_settings',?)", (json.dumps({'bbma': GOOD['bbma'], 'confluence': {'min_score': 5}}),))
        s = ss.load(self.store, {})
        self.assertEqual((s['confluence']['min_score'], s['bbma']['mhv'], s['orb']['trade'], s['orb']['skip_months']), (5, True, False, [12]))
        with self.store.connect() as db:  # saved when ORB only had the trade switch
            db.execute("INSERT OR REPLACE INTO meta VALUES ('strategy_settings',?)", (json.dumps({'bbma': GOOD['bbma'], 'confluence': {'min_score': 5}, 'orb': {'trade': True}}),))
        s = ss.load(self.store, {})
        self.assertEqual((s['orb']['trade'], s['orb']['signals_per_day'], s['orb']['tp_mode']), (True, 1, 'dynamic'))

    def test_damaged_value_falls_back_to_config(self):
        with self.store.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('strategy_settings','{\"oops\":1}')")
        self.assertEqual(ss.load(self.store, {})['confluence']['min_score'], 4)

    def test_bbma_respects_allowed_setups(self):
        r = dict(time=0, open=104., high=108., low=102., close=107., mid=104., ma5_low=103., ma10_low=102.,
                 ma5_high=106., ma10_high=105., upper=112., lower=98., atr=2.)
        s = pd.DataFrame([dict(r, time=i * 900) for i in range(50)])
        self.assertEqual(find_setup(s, 'BUY', CFG)['type'], 'CSA_REENTRY')            # unchanged default
        on = dict(CFG, **ss.bbma_overrides(ss.defaults()))
        self.assertEqual(find_setup(s, 'BUY', on)['type'], 'CSA_REENTRY')
        off = dict(CFG, **ss.bbma_overrides({'bbma': {'csa_reentry': False, 'momentum_reentry': True, 'mhv': False}, 'confluence': {'min_score': 4}, 'orb': {'trade': False, 'skip_weekdays': [2, 3], 'skip_months': [12], 'signals_per_day': 1, 'sl_multiplier': 0.9, 'buy_sl_buffer_points': 60, 'sell_sl_buffer_points': 100, 'tp_mode': 'dynamic', 'fixed_rr': 2.0}}))
        self.assertIsNone(find_setup(s, 'BUY', off))
        self.assertEqual(ss.bbma_overrides(GOOD), {'enable_mhv': True, '_allowed_setups': ['CSA_REENTRY', 'MHV_REVERSAL']})

    def test_bbma_skip_if_late_is_optional_and_validated(self):
        on = ss.validate({**GOOD, 'bbma': {**GOOD['bbma'], 'skip_late_atr': 3}})
        self.assertEqual(on['bbma']['skip_late_atr'], 3.0)
        self.assertEqual(ss.bbma_overrides(on)['skip_late_atr'], 3.0)
        for off in (0, None):                                     # off is not stored: settings as before
            self.assertNotIn('skip_late_atr', ss.validate({**GOOD, 'bbma': {**GOOD['bbma'], 'skip_late_atr': off}})['bbma'])
        self.assertNotIn('skip_late_atr', ss.validate(GOOD)['bbma'])
        self.assertNotIn('skip_late_atr', ss.defaults()['bbma'])
        for bad in (0.5, 11, '3', True):
            with self.assertRaises(ValueError):
                ss.validate({**GOOD, 'bbma': {**GOOD['bbma'], 'skip_late_atr': bad}})

    def test_confluence_pair_hours_optional_and_validated(self):
        conf = {**GOOD['confluence'], 'pair_hours': {'XAUUSD': {'start': '10:00', 'end': '19:00'}}}
        self.assertEqual(ss.validate({**GOOD, 'confluence': conf})['confluence']['pair_hours'],
                         {'XAUUSD': {'start': '10:00', 'end': '19:00'}})
        self.assertNotIn('pair_hours', ss.validate(GOOD)['confluence'])            # none set: settings as before
        self.assertNotIn('pair_hours', ss.validate({**GOOD, 'confluence': {**GOOD['confluence'], 'pair_hours': {}}})['confluence'])
        with self.assertRaises(ValueError):
            ss.validate({**GOOD, 'confluence': {**GOOD['confluence'], 'pair_hours': {'XAUUSD': {'start': '10:00', 'end': '10:00'}}}})

    def test_bbma_pair_hours_optional_and_validated(self):
        bbma = {**GOOD['bbma'], 'pair_hours': {'XAUUSD': {'start': '20:00', 'end': '11:00'}}}
        got = ss.validate({**GOOD, 'bbma': bbma})['bbma']
        self.assertEqual(got['pair_hours'], {'XAUUSD': {'start': '20:00', 'end': '11:00'}})
        self.assertNotIn('pair_hours', ss.validate(GOOD)['bbma'])                  # none set: settings as before
        self.assertNotIn('pair_hours', ss.validate({**GOOD, 'bbma': {**GOOD['bbma'], 'pair_hours': {}}})['bbma'])
        self.assertNotIn('pair_hours', ss.bbma_overrides(ss.validate({**GOOD, 'bbma': bbma})))
        with self.assertRaises(ValueError):
            ss.validate({**GOOD, 'bbma': {**GOOD['bbma'], 'pair_hours': {'XAUUSD': {'start': '10:00', 'end': '10:00'}}}})

    def test_live_bbma_agent_mirrors_skip_if_late(self):
        from live_test_bbma import LiveBBMA, dashboard_settings
        off = LiveBBMA.from_live_config({}, 'CSA_REENTRY', dashboard_settings(self.store, {}))
        self.assertNotIn('skip_late_atr', off.config)
        self.assertNotIn('skip_late_atr', off.analysis_config(.01))
        cur = ss.load(self.store, {}); cur['bbma']['skip_late_atr'] = 3; ss.save(self.store, cur)
        on = LiveBBMA.from_live_config({}, 'CSA_REENTRY', dashboard_settings(self.store, {}))
        self.assertEqual(on.analysis_config(.01)['skip_late_atr'], 3.0)
        self.assertTrue(on.label().endswith(' · skip late 3 ATR'))
        self.assertNotEqual(on.config_id, off.config_id)

    def test_live_bbma_agent_follows_bbma_pair_hours(self):
        from live_test_bbma import LiveBBMA, dashboard_settings
        before = LiveBBMA.from_live_config({}, 'CSA_REENTRY', dashboard_settings(self.store, {}), 'XAUUSD')
        cur = ss.load(self.store, {}); cur['bbma']['pair_hours'] = {'XAUUSD': {'start': '20:00', 'end': '11:00'}}
        ss.save(self.store, cur)
        cfg = {'tick_timestamp_offset_hours': 2}                     # MT5 server time = UTC+2
        gold = LiveBBMA.from_live_config(cfg, 'CSA_REENTRY', dashboard_settings(self.store, cfg), 'XAUUSD')
        other = LiveBBMA.from_live_config(cfg, 'CSA_REENTRY', dashboard_settings(self.store, cfg), 'EURUSD')
        self.assertEqual(gold.config['entry_hours_utc'], [18 * 60, 9 * 60])
        self.assertNotIn('entry_hours_utc', other.config)
        self.assertNotIn('entry_hours_utc', before.config)
        self.assertNotEqual(gold.config_id, before.config_id)
        self.assertTrue(gold._in_hours(19 * 3600) and gold._in_hours(8 * 3600))
        self.assertFalse(gold._in_hours(12 * 3600))

    def test_dashboard_endpoint_saves_and_rejects(self):
        server = build_server(self.store, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]; base = f'http://127.0.0.1:{port}'
        def post(body, headers=None):
            h = {'Content-Type': 'application/json', 'X-Dashboard-Request': 'controls', 'Origin': base, 'Host': f'127.0.0.1:{port}'}
            h.update(headers or {})
            return urllib.request.urlopen(urllib.request.Request(base + '/api/strategy-settings', json.dumps(body).encode(), h, method='POST'))
        try:
            with post(GOOD) as r:
                self.assertEqual(json.load(r)['settings'], GOOD)
            self.assertEqual(ss.load(self.store), GOOD)
            with self.assertRaises(urllib.error.HTTPError) as bad:
                post({**GOOD, 'confluence': {'min_score': 1}})
            self.assertEqual(bad.exception.code, 400)
            with self.assertRaises(urllib.error.HTTPError) as forbidden:
                post(GOOD, {'Origin': 'http://evil.example'})
            self.assertEqual(forbidden.exception.code, 403)
            with urllib.request.urlopen(base + '/api/status') as r:
                self.assertEqual(json.load(r)['meta']['strategy_settings'], GOOD)
        finally:
            server.shutdown(); server.server_close()


if __name__ == '__main__':
    unittest.main()
