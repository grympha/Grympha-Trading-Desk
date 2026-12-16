"""B6 Guide Live Test agent: formation, activation, CS Vol quality, the three entry modes and filters."""
import unittest

import live_test_b6 as b6
from live_test import b6_agent_configs, build_agent
from market_data import Bar, Quote

H4D = 14400
T0 = 1_790_000_000 - 1_790_000_000 % H4D


def h4(rows, filler=100.0, n_fill=40):
    """n_fill flat doji bars (no colour, so no formations) then the scripted (o, h, l, c) rows."""
    out = [Bar(T0 + i * H4D, filler, filler + 0.5, filler - 0.5, filler) for i in range(n_fill)]
    return out + [Bar(T0 + (n_fill + i) * H4D, *r) for i, r in enumerate(rows)]


# B6 Buy at index 40: bull 100->101 then bear 101->99.5. BL 101, SZ 99.5-100 (near 100).
FORMATION = [(100.0, 101.2, 99.9, 101.0),     # 40 bull (1st CS)
             (101.0, 101.1, 99.4, 99.5),      # 41 bear (2nd CS)
             (99.5, 100.2, 99.4, 100.0)]      # 42 3rd CS: closes below the BL
ACTIVATION = [(100.0, 101.7, 99.9, 101.6)]    # 43 CS Vol: body 1.6 = 3.2 x SZ (Overspending)
REJECTION = [(101.6, 101.7, 101.2, 101.3),    # 44 bear: ends the CS Vol run
             (101.3, 101.4, 99.9, 100.6),     # 45 bear: wick into the SZ (In 2)
             (100.6, 101.5, 100.5, 101.4)]    # 46 bull closing above the BL (Out 3) -> entry


class FakeMarket:
    def __init__(self, bars):
        self.bars = bars

    def candles(self, symbol, tf, count, now=None):
        assert tf == 'H4'
        return [b for b in self.bars if b.time + H4D <= now][-count:]


def quote(bid, t, spread=0.02):
    return Quote('EURUSD', bid, bid + spread, t, 0.0, 0.01, 2)


def run(agent, bars, quotes):
    """Warm up at the close of the second-to-last bar, then feed `quotes` [(bid, t)]. Returns (signals, state)."""
    m, st = FakeMarket(bars), {}
    warm = bars[-2].time + H4D + 30
    agent.evaluate(warm, quote(bars[-2].close, warm), [], 0.01, st, market=m, symbol='EURUSD')
    sigs = []
    for bid, t in quotes:
        s = agent.evaluate(t, quote(bid, t), [], 0.01, st, market=m, symbol='EURUSD')
        if s:
            sigs.append(s)
    return sigs, st


def closed_of(bars):
    return bars[-1].time + H4D


class Scan(unittest.TestCase):
    def test_buy_formation_activation_and_rejection(self):
        bars = h4(FORMATION + ACTIVATION + REJECTION)
        s = next(x for x in b6.scan(bars, b6.B6Guide().config) if x['i'] == 40)
        self.assertEqual(s['side'], 'BUY')
        self.assertEqual((s['bl'], s['near'], s['far']), (101.0, 100.0, 99.5))
        self.assertEqual(s['act'], 43)
        self.assertAlmostEqual(s['spend'], 3.2)
        self.assertEqual((s['touch'], s['rejection']), (45, 46))
        self.assertIsNone(s['end'])

    def test_non_spending_cs_vol_is_ignored(self):
        small = [(100.95, 101.15, 100.9, 101.1)]               # body 0.15 = 0.3 x SZ
        bars = h4(FORMATION + small + REJECTION)
        s = next(x for x in b6.scan(bars, b6.B6Guide().config) if x['i'] == 40)
        self.assertEqual(s['end_reason'], 'NON_SPENDING')
        sigs, _ = run(build_agent('B6_GUIDE', {}), bars, [(101.4, closed_of(bars) + 60)])
        self.assertEqual(sigs, [])

    def test_third_candle_beyond_the_baseline_voids_the_formation(self):
        bad3 = [(99.5, 101.3, 99.4, 101.2)]
        bars = h4(FORMATION[:2] + bad3 + ACTIVATION + REJECTION)
        self.assertFalse([x for x in b6.scan(bars, b6.B6Guide().config) if x['i'] == 40])

    def test_body_close_beyond_the_far_edge_cancels(self):
        broken = [(101.6, 101.7, 101.2, 101.3), (101.3, 101.4, 99.0, 99.2)]    # closes below 99.5
        bars = h4(FORMATION + ACTIVATION + broken + [(99.2, 101.5, 99.1, 101.4)])
        s = next(x for x in b6.scan(bars, b6.B6Guide().config) if x['i'] == 40)
        self.assertEqual(s['end_reason'], 'SZ_BROKEN')
        self.assertIsNone(s['rejection'])


class Entries(unittest.TestCase):
    def test_rejection_enters_at_market_with_3r_target(self):
        bars = h4(FORMATION + ACTIVATION + REJECTION)
        t = closed_of(bars) + 60
        sigs, _ = run(build_agent('B6_GUIDE', {'mode': 'REJECTION'}), bars, [(101.4, t)])
        self.assertEqual(len(sigs), 1)
        s = sigs[0]
        self.assertEqual(s['side'], 'BUY')
        self.assertEqual(s['initial_sl'], 99.39)                  # far edge 99.5 - 0.1 x ATR (1.071)
        risk = 101.42 - (99.5 - 0.1 * 15 / 14)
        self.assertAlmostEqual(s['initial_tp'], round(101.42 + 3 * risk, 2))
        self.assertEqual(s['extra']['b6_type'], 'T1')            # guide: T1 = the 2nd candle is the bigger one
        self.assertEqual(s['extra']['trigger'], 'REJECTION')

    def test_no_entry_on_a_stale_candle(self):
        bars = h4(FORMATION + ACTIVATION + REJECTION)
        sigs, _ = run(build_agent('B6_GUIDE', {}), bars, [(101.4, closed_of(bars) + 3600)])
        self.assertEqual(sigs, [])

    def test_limit_fills_at_half_the_rejection_body(self):
        bars = h4(FORMATION + ACTIVATION + REJECTION)
        t = closed_of(bars)
        sigs, st = run(build_agent('B6_GUIDE', {'mode': 'REJECTION_LIMIT'}), bars,
                       [(101.4, t + 60), (101.2, t + 600), (100.97, t + 1200)])
        self.assertEqual(len(sigs), 1)
        self.assertEqual(sigs[0]['extra']['limit_price'], 101.0)
        self.assertLessEqual(sigs[0]['extra']['fill_price'], 101.0)
        self.assertIsNone(st.get('pending'))

    def test_limit_cancelled_when_the_stop_trades_first(self):
        bars = h4(FORMATION + ACTIVATION + REJECTION)
        t = closed_of(bars)
        sigs, st = run(build_agent('B6_GUIDE', {'mode': 'REJECTION_LIMIT'}), bars,
                       [(101.4, t + 60), (101.4, t + 120)])
        self.assertTrue(st.get('pending'))
        m = FakeMarket(bars)
        self.assertIsNone(build_agent('B6_GUIDE', {'mode': 'REJECTION_LIMIT'})._pending(
            st['pending'], t + 200, quote(99.3, t + 200), st, 'EURUSD'))
        self.assertIsNone(st['pending'])
        self.assertEqual(st['_emit'][-1]['reason'], 'STOP_BEFORE_FILL')
        del m

    def test_bms_t3_entry(self):
        bms = [(101.6, 101.7, 100.8, 100.9),     # 44 Big bear (touches the BL)
               (100.9, 101.0, 100.4, 100.5),     # 45 Medium bear
               (100.5, 100.8, 100.4, 100.7)]     # 46 Small bull, closes between BL and S1
        bars = h4(FORMATION + ACTIVATION + bms)
        sigs, _ = run(build_agent('B6_GUIDE', {'mode': 'BMS'}), bars, [(100.7, closed_of(bars) + 60)])
        self.assertEqual(len(sigs), 1)
        self.assertEqual((sigs[0]['extra']['bms_type'], sigs[0]['extra']['bms_small']), ('T3', 'BL_S1'))
        # the rejection agent sees no rejection here (no candle reached the SZ)
        sigs, _ = run(build_agent('B6_GUIDE', {'mode': 'REJECTION'}), bars, [(100.7, closed_of(bars) + 60)])
        self.assertEqual(sigs, [])

    def test_key_level_filter(self):
        bars = h4(FORMATION + ACTIVATION + REJECTION, filler=90.0)       # last week's levels near 90: far away
        sigs, st = run(build_agent('B6_GUIDE', {'key_levels': True}), bars, [(101.4, closed_of(bars) + 60)])
        self.assertEqual(sigs, [])
        self.assertEqual(st['_emit'][-1]['reason'], 'NOT_AT_KEY_LEVEL')

    def test_configs_per_pair(self):
        cfgs = b6_agent_configs({}, 'EURUSD')
        self.assertEqual(len(cfgs), 9)
        self.assertEqual({c['mode'] for c in cfgs}, {'REJECTION', 'REJECTION_LIMIT', 'BMS'})
        labels = {build_agent('B6_GUIDE', c).label() for c in cfgs}
        self.assertIn('B6 · Rejection · key levels', labels)
        # D1 paper test (16 Dec 2026): the three modes on daily candles, no key-level copies
        d1 = [c for c in cfgs if c.get('entry_timeframe') == 'D1']
        self.assertEqual(sorted(c['mode'] for c in d1), ['BMS', 'REJECTION', 'REJECTION_LIMIT'])
        self.assertFalse(any(c['key_levels'] for c in d1))
        self.assertIn('B6 D1 · Rejection', labels)
        # the H4 agents keep their ids (no new setting in their config)
        self.assertEqual(build_agent('B6_GUIDE', {'mode': 'REJECTION', 'key_levels': False}).config_id, '6bc3c1eb2ca5')

    def test_d1_agent_reads_daily_candles(self):
        D = 86400
        t0 = T0 - T0 % D
        rows = [(100.0, 100.5, 99.5, 100.0)] * 40 + FORMATION + ACTIVATION + REJECTION
        bars = [Bar(t0 + i * D, *r) for i, r in enumerate(rows)]

        class Daily:
            def candles(self, symbol, tf, count, now=None):
                assert tf == 'D1'
                return [b for b in bars if b.time + D <= now][-count:]
        agent, st = build_agent('B6_GUIDE', {'mode': 'REJECTION', 'entry_timeframe': 'D1'}), {}
        warm = bars[-2].time + D + 30
        agent.evaluate(warm, quote(bars[-2].close, warm), [], 0.01, st, market=Daily(), symbol='EURUSD')
        t = bars[-1].time + D + 60
        s = agent.evaluate(t, quote(101.4, t), [], 0.01, st, market=Daily(), symbol='EURUSD')
        self.assertEqual(s['timeframe'], 'D1')
        self.assertEqual(s['signal_time'], bars[-1].time + D)
        self.assertEqual(s['entry_candle_end'], t + 42 * D)          # time exit after 42 daily candles


if __name__ == '__main__':
    unittest.main()
