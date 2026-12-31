"""XAU_D1_NR7, XAU_D1_DONCHIAN_W1 and XAU_TSMOM40_PB paper agents (user's spec, 31 Dec 2026) on scripted bars, no MT5."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from live_test import LiveTestEngine, Simulator, ensure_default_agents
from live_test_chandelier import atr, house_open
from live_test_d1_donchian import D1DonchianW1, closed_weeks
from live_test_d1pb import ema
from live_test_nr7 import D1Nr7
from live_test_tsmom import Tsmom40Pullback
from lt_testkit import q
from market_data import Bar

H4, D1 = 14400, 86400
SEC = {'M1': 60, 'H4': H4, 'D1': D1}
srv = lambda *a: int(datetime(*a, tzinfo=ZoneInfo('Europe/Athens')).timestamp())
MON = srv(2026, 12, 14)                     # Monday 00:00 server
WED = srv(2026, 12, 16)


def days(end, n=300, step=2.0, d=1, base=4000.0, wick=4.0):
    """n closed weekday D1 candles; the last one is the trading day before `end`."""
    out, t = [], end
    while len(out) < n:
        t -= D1
        if datetime.fromtimestamp(t + D1 // 2, timezone.utc).weekday() < 5:
            i = len(out)
            c = base - d * step * i
            o = c - d * step
            out.append(Bar(t, o, max(o, c) + wick, min(o, c) - wick, c))
    return out[::-1]


def swap(bars, i, **k):
    b = bars[i]
    out = list(bars)
    out[i] = Bar(b.time, *(k.get(f, getattr(b, f)) for f in ('open', 'high', 'low', 'close')))
    return out


class Market:
    """Serves closed candles only, as ReadOnlyMarketData does."""
    def __init__(self, **src):
        self.src = src

    def candles(self, symbol, tf, n, now=None):
        return [b for b in self.src.get(tf, []) if b.time + SEC[tf] <= now][-n:]


def ev(a, m, now, bid=4000.0, spread=.2, state=None):
    return a.evaluate(now, q(bid, round(bid + spread, 2), now), [], .01, {'last_bar': 1} if state is None else state,
                      market=m, symbol='XAUUSD')


class Shared(unittest.TestCase):
    def test_atr_is_ewm_of_true_range_seeded_with_the_first_bar(self):
        bars = [Bar(0, 0, 14, 0, 5), Bar(1, 5, 33, 5, 10)]                   # TR 14, 28
        self.assertEqual(atr(bars), [14, 14 + (28 - 14) / 14])

    def test_house_session_hours(self):
        for t, want in ((srv(2026, 12, 16, 0), False), (srv(2026, 12, 16, 1), False), (srv(2026, 12, 16, 2), True),
                        (srv(2026, 12, 18, 19), True), (srv(2026, 12, 18, 20), False), (srv(2026, 12, 19, 12), False),
                        (srv(2026, 3, 18, 1), False), (srv(2026, 3, 18, 2), True)):      # US summer, EU winter
            self.assertEqual(house_open(t), want, t)


class Trail(unittest.TestCase):
    """The chandelier all three agents share, on H4 bars with a 25 USD distance fixed at the signal."""
    def pos(self, side='BUY', **k):
        d = 1 if side == 'BUY' else -1
        return dict(side=side, status='OPEN', entry_price=4000.0, stop=4000.0 - d * 20, trail_dist=25.0, entry_bar=WED, **k)

    def step(self, p, bars, now=None):
        Tsmom40Pullback().manage_position(p, Market(H4=bars), 'XAUUSD', now or bars[-1].time + H4 + 5)
        return p

    def test_follows_the_best_price_from_0r_and_never_widens(self):
        b1 = Bar(WED, 4000, 4010, 3990, 4008)                                # best 4010 -> 3985
        p = self.step(self.pos(), [b1])
        self.assertEqual((p['stop'], p['stop_moved_by']), (3985.0, 'TRAIL'))
        p['stop'] = 3988.0                                                   # already tighter
        self.assertEqual(self.step(p, [b1, Bar(WED + H4, 4008, 4011, 3995, 4000)])['stop'], 3988.0)
        s = self.step(self.pos('SELL'), [Bar(WED, 4000, 4010, 3990, 3992)])
        self.assertEqual(s['stop'], 4015.0)

    def test_distance_stays_fixed_when_volatility_changes(self):
        wild = [Bar(WED - H4, 4000, 4300, 3700, 4000), Bar(WED, 4000, 4010, 3990, 4008)]
        self.assertEqual(self.step(self.pos(), wild)['stop'], 3985.0)

    def test_forming_and_earlier_candles_do_not_count(self):
        old = Bar(WED - H4, 4000, 4200, 3990, 4000)
        forming = Bar(WED, 4000, 4100, 3990, 4090)
        self.assertEqual(self.step(self.pos(), [old, forming], now=WED + 60)['stop'], 3980.0)

    def test_a_candle_that_closed_beyond_its_own_new_stop_exits_at_market(self):
        p = self.step(self.pos(), [Bar(WED, 4000, 4060, 3990, 4005)])        # new stop 4035 is above the market
        self.assertEqual((p['stop'], p['entry_candle_end']), (3980.0, WED + H4 + 5))

    def test_max_hold_closes_when_bar_n_closes(self):
        a = Tsmom40Pullback()
        n = a.config['max_hold_bars']
        self.assertEqual((n, D1Nr7().config['max_hold_bars'], D1DonchianW1().config['max_hold_bars']), (120, 40, 60))
        bars = [Bar(WED + i * H4, 4000, 4001, 3999, 4000) for i in range(n)]
        self.assertNotIn('entry_candle_end', self.step(self.pos(), bars[:-1]))
        self.assertIn('entry_candle_end', self.step(self.pos(), bars))


class Nr7(unittest.TestCase):
    """Signal day Tue 15 Dec with a 2 USD range (3999-4001); trade day Wed."""
    OPEN = WED + 3600

    def bars(self, d=1, end=WED, narrow=True):
        b = days(end, d=d)
        return swap(b, -1, open=4000.0, close=4000.0 + .5 * d, high=4001.0, low=3999.0 if narrow else 3980.0)

    def test_buy_stop_at_the_high_above_ema50_with_1_5_atr_stop(self):
        bars, a, st = self.bars(), D1Nr7(), {}
        m = Market(D1=bars)
        self.assertIsNone(ev(a, m, self.OPEN + 5, 4000.0, state=st))         # inside the range
        s = ev(a, m, self.OPEN + 20, 4001.5, state=st)                       # ask 4001.7: a resting stop fills at 4001
        self.assertEqual((s['side'], s['entry_price'], s['initial_tp'], s['timeframe']), ('BUY', 4001.0, None, 'D1'))
        self.assertAlmostEqual(s['initial_sl'], 4001 - 1.5 * atr(bars)[-1], places=2)
        self.assertAlmostEqual(s['extra']['trail_dist'], 2 * atr(bars)[-1], places=4)
        self.assertIsNone(ev(a, m, self.OPEN + 35, 4001.5, state=st))        # one entry per signal

    def test_sell_stop_at_the_low_below_ema50(self):
        a, st, m = D1Nr7(), {}, Market(D1=self.bars(-1))
        ev(a, m, self.OPEN + 5, 4000.0, state=st)
        s = ev(a, m, self.OPEN + 20, 3998.5, state=st)
        self.assertEqual((s['side'], s['entry_price']), ('SELL', 3999.0))

    def test_gap_open_beyond_the_trigger_fills_at_the_open(self):
        self.assertEqual(ev(D1Nr7(), Market(D1=self.bars()), self.OPEN + 5, 4010.0, state={})['entry_price'], 4010.2)

    def test_not_nr7_is_no_order(self):
        a, st, m = D1Nr7(), {}, Market(D1=self.bars(narrow=False))
        ev(a, m, self.OPEN + 5, 4000.0, state=st)
        self.assertIsNone(ev(a, m, self.OPEN + 20, 4005.0, state=st))

    def test_other_side_first_skips_the_day(self):
        a, st, m = D1Nr7(), {}, Market(D1=self.bars())
        ev(a, m, self.OPEN + 5, 4000.0, state=st)
        self.assertIsNone(ev(a, m, self.OPEN + 20, 3998.0, state=st))
        self.assertIsNone(ev(a, m, self.OPEN + 900, 4005.0, state=st))

    def test_a_side_touched_while_the_bot_was_off_skips_the_day(self):
        for bar in (Bar(self.OPEN, 4000, 4002, 4000, 4000), Bar(self.OPEN, 4000, 4000, 3998, 4000)):
            m = Market(D1=self.bars(), M1=[bar])
            for st in ({}, {'nr7': None}):
                self.assertIsNone(ev(D1Nr7(), m, self.OPEN + 7200, 4005.0, state=st))
            a, st = D1Nr7(), {}
            ev(a, Market(D1=self.bars()), self.OPEN + 5, 4000.0, state=st)   # armed, then two hours offline
            self.assertIsNone(ev(a, m, self.OPEN + 7200, 4005.0, state=st))

    def test_untouched_order_expires_with_the_day(self):
        a, st, bars = D1Nr7(), {}, self.bars()
        ev(a, Market(D1=bars), self.OPEN + 5, 4000.0, state=st)
        wide = bars + [Bar(WED, 4000, 4000.9, 3970, 4000)]
        self.assertIsNone(ev(a, Market(D1=wide), WED + D1 + 3605, 4005.0, state=st))

    def test_the_forming_day_is_never_read(self):
        forming = Bar(WED, 4000, 9000, 10, 8000)
        a, st, m = D1Nr7(), {}, Market(D1=self.bars() + [forming])
        ev(a, m, self.OPEN + 5, 4000.0, state=st)
        self.assertEqual(ev(a, m, self.OPEN + 20, 4001.5, state=st)['entry_price'], 4001.0)

    def test_wide_spread_is_skipped(self):
        self.assertIsNone(ev(D1Nr7(), Market(D1=self.bars()), self.OPEN + 5, 4010.0, spread=2.0, state={}))


class DonchianW1(unittest.TestCase):
    OPEN = WED + 3605

    def bars(self, d=1, close=None, end=WED):
        b = days(end, 700, d=d)
        c = 4000.0 + d * 30 if close is None else close
        return swap(b, -1, close=c, high=max(b[-1].high, c), low=min(b[-1].low, c))

    def test_buy_and_sell_beyond_20_days_with_the_weekly_trend(self):
        for d, side, entry in ((1, 'BUY', 4000.2), (-1, 'SELL', 4000.0)):
            bars = self.bars(d)
            s = ev(D1DonchianW1(), Market(D1=bars), self.OPEN)
            self.assertEqual((s['side'], s['trigger_price'], s['initial_tp']), (side, entry, None))
            self.assertAlmostEqual(s['initial_sl'], entry - d * 1.5 * atr(bars)[-1], places=2)
            self.assertAlmostEqual(s['extra']['trail_dist'], 2 * atr(bars)[-1], places=4)

    def test_a_wick_or_the_wrong_weekly_side_is_no_entry(self):
        b = self.bars(close=4000.0)
        self.assertIsNone(ev(D1DonchianW1(), Market(D1=swap(b, -1, high=4100.0)), self.OPEN))
        self.assertIsNone(ev(D1DonchianW1(), Market(D1=self.bars(-1, close=4090.0)), self.OPEN))  # D1 up, W1 down

    def test_only_fully_closed_weeks_count(self):
        bars = days(WED, 20)                                                 # Mon and Tue of this week are closed
        self.assertEqual(closed_weeks(bars, WED + 3605)[-1], bars[-3].close)  # last Friday
        friday = days(srv(2026, 12, 19), 20)
        self.assertEqual(closed_weeks(friday, srv(2026, 12, 21, 1))[-1], friday[-1].close)   # seen on Monday
        self.assertEqual(len(closed_weeks(friday, srv(2026, 12, 21, 1))), 4)

    def test_enters_on_the_first_look_after_the_weekend_but_never_late(self):
        bars, monday = self.bars(end=srv(2026, 12, 19)), srv(2026, 12, 21, 1)
        m1 = lambda n: [Bar(monday + 60 * i, 4000, 4001, 3999, 4000) for i in range(n)]
        self.assertIsNotNone(ev(D1DonchianW1(), Market(D1=bars, M1=m1(1)), monday + 65))
        self.assertIsNone(ev(D1DonchianW1(), Market(D1=bars, M1=m1(20)), monday + 1205))

    def test_first_look_after_a_start_and_repeat_looks_do_nothing(self):
        m, a, st = Market(D1=self.bars()), D1DonchianW1(), {}
        self.assertIsNone(ev(a, m, self.OPEN, state=st))
        self.assertIsNone(ev(a, m, self.OPEN + 15, state=st))

    def test_the_forming_day_is_never_read(self):
        inside = self.bars(close=4000.0) + [Bar(WED, 4000, 4500, 4000, 4500)]
        self.assertIsNone(ev(D1DonchianW1(), Market(D1=inside), self.OPEN))


class Tsmom(unittest.TestCase):
    END = srv(2026, 12, 16, 16)                                              # signal candle opens Wed 12:00 server

    def h4(self, d=1, end=None, dip=True, close=8.0, green=True):
        """Flat H4 candles around 4000 (EMA20 = 4000); the signal candle closes `close` beyond, after a dip or not."""
        end, near = end or self.END, 4000.0 - d if dip else 4000.0 + 3 * d
        mk = lambda t, o, c, far: Bar(t, o, max(o, c, far), min(o, c, far), c)
        out = [Bar(end - i * H4, 4000, 4003, 3997, 4000) for i in range(300, 3, -1)]
        out += [mk(end - 3 * H4, 4000 + 4 * d, 4000 + 5 * d, near), mk(end - 2 * H4, 4000 + 5 * d, 4000 + 5 * d, 4000 + 4 * d)]
        c = 4000 + close * d
        return out + [mk(end - H4, c - 2 * d if green else c + 2 * d, c, c - 2 * d)]

    def m(self, d=1, mom=None, **k):
        return Market(H4=self.h4(d, **k), D1=days(srv(2026, 12, 16), 100, d=d if mom is None else mom))

    def test_buy_and_sell_after_a_touch_of_ema20_with_2_atr_stop(self):
        for d, side, entry in ((1, 'BUY', 4000.2), (-1, 'SELL', 4000.0)):
            m = self.m(d)
            s = ev(Tsmom40Pullback(), m, self.END + 5)
            self.assertEqual((s['side'], s['trigger_price'], s['initial_tp'], s['timeframe']), (side, entry, None, 'H4'))
            self.assertAlmostEqual(s['initial_sl'], entry - d * 2 * atr(m.src['H4'])[-1], places=2)
            self.assertAlmostEqual(s['extra']['trail_dist'], 2.5 * atr(m.src['H4'])[-1], places=4)

    def test_needs_momentum_the_touch_the_break_and_the_colour(self):
        for k in (dict(mom=-1), dict(dip=False), dict(close=4.5), dict(green=False)):
            self.assertIsNone(ev(Tsmom40Pullback(), self.m(**k), self.END + 5), k)

    def test_momentum_compares_the_last_closed_day_with_the_one_40_days_before(self):
        m = self.m()
        flat = [Bar(b.time, 4000, 4001, 3999, 4000) for b in m.src['D1']]
        for i, want in ((-41, True), (-40, False), (-42, False)):
            m.src['D1'] = swap(flat, i, close=3990.0)
            self.assertEqual(ev(Tsmom40Pullback(), m, self.END + 5) is not None, want, i)
        m.src['D1'] = flat + [Bar(srv(2026, 12, 16), 4000, 4100, 4000, 4100)]    # today's candle still forms
        self.assertIsNone(ev(Tsmom40Pullback(), m, self.END + 5))

    def test_house_session_is_read_on_the_signal_candle(self):
        for end, want in ((srv(2026, 12, 16, 4), False), (srv(2026, 12, 16, 8), True), (srv(2026, 12, 18, 20), True)):
            self.assertEqual(ev(Tsmom40Pullback(), self.m(end=end), end + 5) is not None, want, end)
        end = srv(2026, 12, 19)                                              # Friday 20:00 candle, seen on Monday
        self.assertIsNone(ev(Tsmom40Pullback(), self.m(end=end), srv(2026, 12, 21, 1) + 5))


class Registration(unittest.TestCase):
    def test_registered_paused_on_gold_held_over_the_weekend_one_position(self):
        import weekend_close
        with tempfile.TemporaryDirectory() as d:
            from dashboard_store import Store
            eng = LiveTestEngine(Store(Path(d) / 't.sqlite3'))
            ensure_default_agents(eng, {})
            for sid in ('XAU_D1_NR7', 'XAU_D1_DONCHIAN_W1', 'XAU_TSMOM40_PB'):
                got = [la for la in eng.agents.values() if la.agent.strategy_id == sid]
                self.assertEqual([(la.symbol, la.status, la.agent.config['max_positions']) for la in got],
                                 [('XAUUSD', 'PAUSED', 1)], sid)
                self.assertTrue(weekend_close.strategy_exempt(sid, {}))

    def test_the_position_keeps_what_the_trail_needs(self):
        sig = ev(D1DonchianW1(), Market(D1=DonchianW1().bars()), DonchianW1.OPEN)
        a = D1DonchianW1()
        pos = Simulator.open(SimpleNamespace(id='x', agent=a, symbol='XAUUSD'), sig, q(4000.0, 4000.2, 0), DonchianW1.OPEN)
        self.assertEqual((pos['entry_bar'], pos['strategy_version']), (WED, 'xau_d1_donchian_w1@1'))
        self.assertGreater(pos['trail_dist'], 0)


if __name__ == '__main__':
    unittest.main()
