import copy
import json
import threading
import unittest
import urllib.error
import urllib.request

from dashboard_server import build_server, light_snapshot

ORDER = dict(key='k1', symbol='XAUUSD', status='OPEN',
             context=dict(condition={'name': 'BULLISH'}, setup='CSA', chart=[{'time': 1}] * 50,
                          review={'timeframes': {'H1': [1] * 50}}))
SNAP = dict(version='t', server_epoch=0, signals=[], meta={}, demo_orders=[ORDER],
            symbols=[dict(symbol='XAUUSD', chart=[1, 2], charts={'M5': [1, 2]}, review_market={'H1': [1] * 20}),
                     dict(symbol='EURUSD', chart=[3])])


class FakeStore:
    def snapshot(self):
        return copy.deepcopy(SNAP)


class LightStatus(unittest.TestCase):
    def test_trims_heavy_trade_context_but_keeps_summary(self):
        s = light_snapshot(copy.deepcopy(SNAP))
        ctx = s['demo_orders'][0]['context']
        self.assertNotIn('chart', ctx); self.assertNotIn('review', ctx)
        self.assertEqual(ctx['setup'], 'CSA'); self.assertEqual(ctx['condition']['name'], 'BULLISH')
        self.assertTrue(s['demo_orders'][0]['context_trimmed'])

    def test_single_chart_dropped_only_when_multi_timeframe_present(self):
        s = light_snapshot(copy.deepcopy(SNAP))
        self.assertNotIn('chart', s['symbols'][0]); self.assertIn('charts', s['symbols'][0])
        self.assertEqual(s['symbols'][1]['chart'], [3])  # old bot without charts keeps its chart
        self.assertNotIn('review_market', s['symbols'][0])

    def test_charts_only_for_the_pair_on_screen_others_get_activity(self):
        h1 = [dict(high=11.0, low=10.0)] * 20 + [dict(high=13.0, low=10.0)] * 2     # last two bars 3x the usual range
        snap = copy.deepcopy(SNAP)
        snap['symbols'].append(dict(symbol='BTCUSD', charts={'H1': h1, 'M5': [1]}))
        s = light_snapshot(snap, chart_pair='XAUUSD')
        gold, eur, btc = s['symbols']
        self.assertIn('charts', gold)
        for x in (eur, btc):
            self.assertNotIn('charts', x); self.assertNotIn('chart', x); self.assertTrue(x['charts_omitted'])
        self.assertAlmostEqual(btc['activity'], 3.0)
        self.assertIsNone(eur['activity'])                                         # too few H1 bars: no ratio
        self.assertIn('charts', light_snapshot(copy.deepcopy(SNAP))['symbols'][0])  # old page (no pair asked): all charts

    def test_gzip_when_the_browser_accepts_it(self):
        import gzip
        server = build_server(FakeStore(), 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_address[1]}'
        try:
            req = urllib.request.Request(base + '/api/status?chart=XAUUSD', headers={'Accept-Encoding': 'gzip'})
            with urllib.request.urlopen(req) as r:
                self.assertEqual(r.headers.get('Content-Encoding'), 'gzip')
                body = json.loads(gzip.decompress(r.read()))
            self.assertNotIn('charts', body['symbols'][1])
            with urllib.request.urlopen(base + '/api/status') as r:                # no gzip asked: plain JSON
                self.assertIsNone(r.headers.get('Content-Encoding')); json.load(r)
        finally:
            server.shutdown(); server.server_close()

    def test_status_is_light_and_trade_endpoint_returns_full_record(self):
        server = build_server(FakeStore(), 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{server.server_address[1]}'
        try:
            with urllib.request.urlopen(base + '/api/status') as r:
                status = json.load(r)
            self.assertNotIn('chart', status['demo_orders'][0]['context'])
            with urllib.request.urlopen(base + '/api/trade?key=k1') as r:
                full = json.load(r)
            self.assertEqual(len(full['context']['chart']), 50)
            for path in ['/api/trade?key=nope', '/api/trade']:
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(base + path)
                self.assertEqual(caught.exception.code, 404)
        finally:
            server.shutdown(); server.server_close()


if __name__ == '__main__':
    unittest.main()
