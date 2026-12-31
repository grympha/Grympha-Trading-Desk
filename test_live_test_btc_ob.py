"""BTC_OB_BREAKOUT paper agent (user's spec, 31 Dec 2026) on scripted bars, no MT5."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from live_test import LiveTestEngine, ensure_default_agents
from live_test_btc_ob import BtcObBreakout, bias, swings
from live_test_chandelier import atr
from lt_testkit import MultiTFMT5, q
from market_data import Bar, ReadOnlyMarketData

M30, H4 = 1800, 14400
T = int(datetime(2026, 12, 19, 12, tzinfo=ZoneInfo('Europe/Athens')).timestamp())     # Saturday: 24/7
BASE = 90000.0


def zigzag(d=1, n=60, end=T):
    """H4 path with rising (d=1) or falling highs and lows."""
    out, p = [], BASE
    for i in range(n):
        o, c = p, p + d * (300 if i % 8 < 5 else -200)
        out.append(Bar(end - (n - i) * H4, o, max(o, c) + 20 + (c > o) * 10, min(o, c) - 20 - (c < o) * 10, c))
        p = c
    return out


def m30(d=1, tail=None):
    """Quiet bars, a swing, an opposite-colour block (90000-90400 wide), then the break. SELL mirrors around BASE."""
    rows = [(0, 100, -100, 10)] * 60 + (tail or [
        (10, 900, 0, 800), (800, 850, 300, 500),              # swing high 900
        (500, 520, -400, -300),                               # order block: down candle, high 520, low -400
        (-300, 600, -350, 550), (550, 1300, 500, 1200)])      # closes above 900
    f = lambda o, h, l, c: (o, h, l, c) if d > 0 else (-o, -l, -h, -c)
    return [Bar(T - (len(rows) - i) * M30, *(BASE + x for x in f(*r))) for i, r in enumerate(rows)]


class Market:
    def __init__(self, d=1, h4_d=None, tail=None):
        self.src = {'M30': (m30(d, tail), M30), 'H4': (zigzag(d if h4_d is None else h4_d), H4)}

    def candles(self, symbol, tf, n, now=None):
        bars, sec = self.src[tf]
        return [b for b in bars if b.time + sec <= now][-n:]


def ev(a, st, t, bid, m, spread=10.0):
    return a.evaluate(t, q(bid, bid + spread, t, 'BTCUSD'), [], .01, st, market=m, symbol='BTCUSD')


LIMIT = BASE + 60                                             # midpoint of 90520 and 89600


class Rules(unittest.TestCase):
    def test_three_bar_swings_and_h4_bias(self):
        self.assertEqual(swings([Bar(i, 0, h, -h, 0) for i, h in enumerate((1, 3, 2, 2, 5, 4))]), ([1, 4], [1, 4]))
        self.assertEqual((bias(zigzag(1)), bias(zigzag(-1)), bias(zigzag()[:3])), (1, -1, 0))
        wide = [Bar(i, 0, h, -h, 0) for i, h in enumerate((1, 3, 1, 4, 1))]              # HH + LL
        self.assertEqual(bias(wide), 0)

    def test_limit_at_the_block_midpoint_stop_beyond_it_target_2r(self):
        for d in (1, -1):
            a, st, m = BtcObBreakout(), {}, Market(d)
            self.assertIsNone(ev(a, st, T + 5, BASE + d * 1200, m))
            sl = BASE + d * (-400 - .1 * atr(m.src['M30'][0])[-1])
            self.assertIsNone(ev(a, st, T + 20, BASE + d * 200, m))
            bid = LIMIT - 20 if d > 0 else 2 * BASE - LIMIT + 5
            s = ev(a, st, T + 35, bid, m)
            limit = BASE + d * 60
            self.assertEqual((s['side'], s['trigger_price']), ('BUY' if d > 0 else 'SELL', limit))
            self.assertAlmostEqual(s['initial_sl'], sl, places=2)
            self.assertAlmostEqual(s['initial_tp'], limit + 2 * (limit - sl), places=1)
            self.assertEqual(s['entry_candle_end'], T + 120 * M30)               # fill candle = bar 1

    def test_no_order_without_bias_break_or_block(self):
        up = [(0, 900, 0, 800), (800, 850, 300, 810)] + [(500, 700, 400, 600)] * 11 + [(600, 1300, 500, 1200)]
        for m in (Market(h4_d=-1), Market(tail=[(10, 900, 0, 800), (800, 850, -400, 0), (0, 880, -10, 870)]),
                  Market(tail=up)):
            a, st = BtcObBreakout(), {}
            ev(a, st, T + 5, BASE + 1200, m)
            self.assertIsNone(st.get('pending'))

    def test_block_is_the_nearest_opposite_candle_within_10_bars(self):
        a, st = BtcObBreakout(), {}
        tail = [(10, 900, 0, 800), (800, 850, 300, 500)] + [(400, 700, 380, 600)] * 9 + [(600, 1300, 500, 1200)]
        ev(a, st, T + 5, BASE + 1200, Market(tail=tail))
        self.assertEqual(st['pending']['price'], BASE + 575)                     # 10 bars back: 850 / 300

    def test_expires_after_12_bars_and_cancels_when_the_stop_trades_first(self):
        a, st, m = BtcObBreakout(), {}, Market()
        ev(a, st, T + 5, BASE + 1200, m)
        self.assertIsNone(ev(a, st, T + 12 * M30, LIMIT - 20, m))
        self.assertIsNone(st['pending'])
        a, st = BtcObBreakout(), {}
        ev(a, st, T + 5, BASE + 1200, m)
        self.assertIsNone(ev(a, st, T + 20, BASE - 2000, m))                      # gapped through both
        self.assertIsNone(ev(a, st, T + 35, LIMIT - 20, m))

    def test_two_fills_a_server_day(self):
        a, m = BtcObBreakout(), Market()
        for used, want in ((1, True), (2, False)):
            st = {'fills': {'2026-12-19': used}}
            ev(a, st, T + 5, BASE + 1200, m)
            self.assertEqual(ev(a, st, T + 20, LIMIT - 20, m) is not None, want)
            self.assertIsNone(st['pending'])

    def test_no_new_order_from_a_break_that_closed_during_a_trade(self):
        a, st, m = BtcObBreakout(), {}, Market()
        ev(a, st, T + 5, BASE + 1200, m)
        self.assertIsNotNone(ev(a, st, T + 20, LIMIT - 20, m))
        nxt = m.src['M30'][0]
        nxt.append(Bar(T, BASE + 1200, BASE + 1400, BASE + 1100, BASE + 1350))
        self.assertIsNone(ev(a, st, T + M30 + 60, BASE + 1300, m))                # trade just closed
        self.assertIsNone(st.get('pending'))

    def test_spread_guard_uses_25_dollars(self):
        small = [(10, 120, 0, 90), (90, 95, 40, 60), (60, 65, 0, 5), (5, 60, 0, 55), (55, 230, 50, 220)]
        a, st = BtcObBreakout(), {}
        ev(a, st, T + 5, BASE + 220, Market(tail=small))
        self.assertIsNone(st.get('pending'))
        self.assertEqual(st['_emit'][-1]['reason'], 'SPREAD_OVER_10PCT_OF_STOP')

    def test_forming_candles_are_never_read(self):
        a, st, m = BtcObBreakout(), {}, Market()
        ev(a, st, T - 60, BASE + 1200, m)                                         # the break candle is still open
        self.assertIsNone(st.get('pending'))


class Engine(unittest.TestCase):
    def engine(self, d, cfg):
        from dashboard_store import Store
        eng = LiveTestEngine(Store(Path(d) / 't.sqlite3'))
        ensure_default_agents(eng, cfg)
        return eng, [la for la in eng.agents.values() if la.agent.strategy_id == 'BTC_OB_BREAKOUT']

    def test_registered_paused_on_btc_only_when_btc_is_configured(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual([(la.symbol, la.status) for la in self.engine(d, {'symbols': ['BTCUSD', 'XAUUSD']})[1]],
                             [('BTCUSD', 'PAUSED')])
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.engine(d, {'symbols': ['XAUUSD']})[1], [])

    def test_one_position_at_a_time_through_the_real_engine(self):
        with tempfile.TemporaryDirectory() as d:
            eng, (la,) = self.engine(d, {'symbols': ['BTCUSD']})
            eng.set_status(la.id, 'RUNNING')
            m = Market()
            mt5 = MultiTFMT5({'M30': m.src['M30'][0], 'H4': m.src['H4'][0]}, names=('BTCUSD',))
            feed = ReadOnlyMarketData(mt5, {})
            for i, bid in enumerate((BASE + 1200, LIMIT - 20, LIMIT - 25, LIMIT - 30)):
                mt5.set_quote(bid, bid + 10, T + 5 + 15 * i)
                eng.run(feed, now=T + 5 + 15 * i)
            la = eng.agents[la.id]
            self.assertEqual([(p['side'], p['strategy_version']) for p in la.open_positions], [('BUY', 'btc_ob_breakout@1')],
                             la.state)


if __name__ == '__main__':
    unittest.main()
