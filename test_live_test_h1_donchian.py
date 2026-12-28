"""XAU_H1_DONCHIAN (Gold Lab v2 lane 4) paper agent on scripted bars, no MT5."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from market_data import Bar
from live_test_h1_donchian import H1Donchian, adx, setup
from lt_testkit import q

H1, H4 = 3600, 14400
# Entry candle opens Wed 16 Dec 2026 10:00 server = 08:00 UTC (H4 candles close at 08:00 UTC too in this fixture)
OPEN = int(datetime(2026, 12, 16, 8, tzinfo=timezone.utc).timestamp())


def trend(n, tf, end, step, d=1, base=4000.0):
    """n closed candles ending at `end`, drifting `step` per candle in direction d with 4 USD wicks."""
    out = []
    for i in range(n):
        o = base + d * step * (i - n); c = o + d * step
        out.append(Bar(end - (n - i) * tf, o, max(o, c) + 4, min(o, c) - 4, c))
    return out


def with_close(bars, close):
    b = bars[-1]
    return bars[:-1] + [Bar(b.time, b.open, max(b.high, close), min(b.low, close), close)]


class Market:
    def __init__(self, end=OPEN, d=1, h4_d=None, close=None):
        self.h1 = trend(400, H1, end, 1.0, d)
        self.h1 = with_close(self.h1, 4000.0 + d * 20 if close is None else close)
        self.h4 = trend(800, H4, end, 4.0, d if h4_d is None else h4_d)

    def candles(self, symbol, tf, n, now=None):
        src, sec = (self.h1, H1) if tf == 'H1' else (self.h4, H4)
        return [b for b in src if b.time + sec <= now][-n:]


def signal(market, end=OPEN, agent=None, state=None, late=5, bid=4020.0):
    st = {'last_bar': 1} if state is None else state      # 1 = already warmed up
    return (agent or H1Donchian()).evaluate(end + late, q(bid, bid + .2, end + late), [], .01, st,
                                            market=market, symbol='XAUUSD')


class Entry(unittest.TestCase):
    def test_buy_above_the_36_bar_high_with_2_5_atr_stop_and_no_target(self):
        m = Market()
        s = signal(m)
        d, atr = setup(m.h1, m.h4, H1Donchian().config)
        self.assertEqual((d, s['side'], s['initial_tp'], s['trigger_price']), (1, 'BUY', None, 4020.2))
        self.assertAlmostEqual(s['initial_sl'], 4020.2 - 2.5 * atr, places=2)

    def test_sell_is_the_mirror(self):
        m = Market(d=-1)
        s = signal(m, bid=3980.0)
        atr = setup(m.h1, m.h4, H1Donchian().config)[1]
        self.assertEqual((s['side'], s['trigger_price']), ('SELL', 3980.0))
        self.assertAlmostEqual(s['initial_sl'], 3980.0 + 2.5 * atr, places=2)

    def test_close_inside_the_range_is_no_entry(self):
        self.assertIsNone(signal(Market(close=4001.0)))

    def test_h4_trend_must_agree(self):
        self.assertIsNone(signal(Market(h4_d=-1)))

    def test_weak_adx_is_no_entry(self):
        m = Market()
        strength = adx(m.h1)
        self.assertGreater(strength, 18)
        self.assertIsNone(signal(m, agent=H1Donchian({'adx_min': strength + 1})))

    def test_server_hours_follow_new_york_plus_7(self):
        at = lambda *a: int(datetime(*a, tzinfo=timezone.utc).timestamp())
        ok = lambda t: signal(Market(end=t), end=t) is not None
        self.assertFalse(ok(at(2026, 12, 15, 23)))        # 01:00 server
        self.assertTrue(ok(at(2026, 12, 16, 0)))          # 02:00
        self.assertTrue(ok(at(2026, 12, 16, 19)))         # 21:00
        self.assertFalse(ok(at(2026, 12, 16, 20)))        # 22:00
        self.assertTrue(ok(at(2026, 12, 18, 15)))         # Friday 17:00
        self.assertFalse(ok(at(2026, 12, 18, 16)))        # Friday 18:00
        self.assertFalse(ok(at(2026, 3, 18, 19)))         # 22:00: US summer time, Europe still on winter time

    def test_one_look_per_candle_and_never_an_old_one(self):
        m, st = Market(), {}
        self.assertIsNone(signal(m, state=st))                          # first look after a start = warm-up
        self.assertIsNone(signal(m, state=st))                          # same candle again
        self.assertIsNone(signal(m, late=1000))                         # too late


class Trail(unittest.TestCase):
    def pos(self, **k):
        return {**dict(side='BUY', status='OPEN', entry_price=4000.0, stop=3975.0, risk=25.0, mfe_r=0.0), **k}

    def test_trails_3_5_atr_behind_the_best_price_from_1r_and_only_tightens(self):
        m, a = Market(), H1Donchian()
        atr = setup(m.h1, m.h4, a.config)[1]
        p = self.pos(mfe_r=.99)
        a.manage_position(p, m, 'XAUUSD', OPEN + 5)
        self.assertEqual(p['stop'], 3975.0)
        p['mfe_r'] = 4.0                                  # best price 4100
        a.manage_position(p, m, 'XAUUSD', OPEN + 20)
        self.assertAlmostEqual(p['stop'], 4100 - 3.5 * atr, places=2)
        self.assertEqual(p['stop_moved_by'], 'TRAIL')
        kept = p['stop'] = p['stop'] + 5
        a.manage_position(p, m, 'XAUUSD', OPEN + 35)
        self.assertEqual(p['stop'], kept)
        s = self.pos(side='SELL', stop=4025.0, mfe_r=4.0)  # best price 3900
        a.manage_position(s, m, 'XAUUSD', OPEN + 5)
        self.assertAlmostEqual(s['stop'], 3900 + 3.5 * atr, places=2)

    def test_two_hours_off_after_a_losing_stop_only(self):
        for pnl, reason, off, want in ((-1.0, 'SL', 7100, False), (-1.0, 'SL', 7201, True),
                                       (-.2, 'TRAIL_STOP', 7100, False), (2.0, 'TRAIL_STOP', 60, True)):
            a, m, p = H1Donchian(), Market(), self.pos()
            a.manage_position(p, m, 'XAUUSD', OPEN - 9000)
            p.update(status='CLOSED', exit_time=OPEN - off, pnl_r=pnl, exit_reason=reason)
            st = {'last_bar': 1}
            self.assertEqual(signal(m, agent=a, state=st) is not None, want, (pnl, off))


class Registration(unittest.TestCase):
    def test_registered_paused_on_gold_and_held_over_the_weekend(self):
        import weekend_close
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        self.assertTrue(weekend_close.strategy_exempt('XAU_H1_DONCHIAN', {}))
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 't.sqlite3'))
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'XAU_H1_DONCHIAN']
            self.assertEqual([(la.symbol, la.status) for la in got], [('XAUUSD', 'PAUSED')])


if __name__ == '__main__':
    unittest.main()
