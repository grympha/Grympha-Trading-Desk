"""XAU_H4_WEEKLY_BRK and XAU_H1_SESSION_MOM (Gold Lab v2 lanes 6 and 7) paper agents on scripted bars, no MT5."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from live_test_d1pb import ema, wilder_atr
from live_test_gold_lab import H1SessionMomentum, H4WeeklyBreakout, efficiency
from live_test_h1_donchian import H1Donchian, adx
from lt_testkit import q
from market_data import Bar
from test_live_test_h1_donchian import H1, H4, trend, with_close

at = lambda *a: int(datetime(*a, tzinfo=timezone.utc).timestamp())
OPEN = at(2026, 12, 16, 8)                                  # Wed 10:00 server


class Market:
    def __init__(self, h1=None, h4=None, m1=()):
        self.src = {'H1': (h1 or trend(400, H1, OPEN, 1.0), H1), 'H4': (h4 or trend(600, H4, OPEN, 4.0), H4),
                    'M1': (list(m1), 60)}

    def candles(self, symbol, tf, n, now=None):
        bars, sec = self.src[tf]
        return [b for b in bars if b.time + sec <= now][-n:]


def signal(agent, market, now=OPEN + 5, state=None, bid=4000.0):
    return agent.evaluate(now, q(bid, bid + .2, now), [], .01, {'last_bar': 1} if state is None else state,
                          market=market, symbol='XAUUSD')


class WeeklyBreakout(unittest.TestCase):
    def h4(self, d=1, close=None, end=OPEN):
        return with_close(trend(600, H4, end, 4.0, d), 4000.0 + d * 20 if close is None else close)

    def test_buy_and_sell_beyond_30_h4_bars_with_2_atr_stop(self):
        for d, side, entry in ((1, 'BUY', 4000.2), (-1, 'SELL', 4000.0)):
            h4 = self.h4(d)
            s = signal(H4WeeklyBreakout(), Market(h4=h4))
            self.assertEqual((s['side'], s['trigger_price'], s['initial_tp'], s['timeframe']), (side, entry, None, 'H4'))
            self.assertAlmostEqual(s['initial_sl'], entry - d * 2 * wilder_atr(h4)[-1], places=2)

    def test_no_break_or_weak_adx_is_no_entry(self):
        self.assertIsNone(signal(H4WeeklyBreakout(), Market(h4=self.h4(close=3999.0))))
        h4 = self.h4()
        self.assertIsNone(signal(H4WeeklyBreakout({'adx_min': adx(h4) + 1}), Market(h4=h4)))

    def test_after_the_nightly_break_or_weekend_late_counts_traded_minutes(self):
        end = at(2026, 12, 18, 22)                            # Friday's last H4 candle closes at 24:00 server
        monday = at(2026, 12, 20, 23)
        m1 = lambda n: [Bar(monday + 60 * i, 4000, 4001, 3999, 4000) for i in range(n)]
        self.assertIsNotNone(signal(H4WeeklyBreakout(), Market(h4=self.h4(end=end), m1=m1(1)), monday + 65))
        self.assertIsNone(signal(H4WeeklyBreakout(), Market(h4=self.h4(end=end), m1=m1(20)), monday + 1205))

    def test_closes_after_48_h4_candles(self):
        a, pos = H4WeeklyBreakout(), dict(side='BUY', status='OPEN', entry_price=4000.0, stop=3900.0, risk=100.0, mfe_r=0.0)
        m = Market()
        a.manage_position(dict(pos), m, 'XAUUSD', OPEN + 5)
        early = dict(pos, entry_bar=OPEN - 47 * H4)
        a.manage_position(early, m, 'XAUUSD', OPEN + 5)
        self.assertNotIn('entry_candle_end', early)
        due = dict(pos, entry_bar=OPEN - 48 * H4)
        a.manage_position(due, m, 'XAUUSD', OPEN + 5)
        self.assertEqual(due['entry_candle_end'], OPEN + 5)

    def test_trail_uses_h4_atr(self):
        m, a = Market(), H4WeeklyBreakout()
        p = dict(side='BUY', status='OPEN', entry_price=4000.0, stop=3975.0, risk=25.0, mfe_r=6.0)
        a.manage_position(p, m, 'XAUUSD', OPEN + 5)
        self.assertAlmostEqual(p['stop'], 4150 - 3.5 * wilder_atr(m.src['H4'][0])[-1], places=2)

    def test_eight_hours_off_after_any_exit(self):
        for off, want in ((8 * H1 - 60, False), (8 * H1, True)):
            a, m = H4WeeklyBreakout(), Market(h4=self.h4())
            p = dict(side='BUY', status='OPEN', entry_price=4000.0, stop=3900.0, risk=100.0, mfe_r=0.0)
            a.manage_position(p, m, 'XAUUSD', OPEN - 9 * H1)
            p.update(status='CLOSED', exit_time=OPEN - off, pnl_r=2.0, exit_reason='CANDLE_END')
            self.assertEqual(signal(a, m) is not None, want)


class SessionMomentum(unittest.TestCase):
    def h1(self, end=OPEN, d=1, dip=True, green=True):
        """A steady trend whose last candle reaches back to EMA21 and closes beyond it in the trend direction."""
        bars = trend(400, H1, end, 1.0, d)
        e = ema([b.close for b in bars], 21)[-1]
        b = bars[-1]
        far = e if dip else e + d * 8                         # 0.6 ATR is about 5 USD here
        o = b.close - d if green else b.close + d
        return bars[:-1] + [Bar(b.time, o, max(o, b.close, far), min(o, b.close, far), b.close)]

    def test_buy_and_sell_after_a_touch_of_ema21_with_1_8_atr_stop(self):
        for d, side, entry in ((1, 'BUY', 4000.2), (-1, 'SELL', 4000.0)):
            h1 = self.h1(d=d)
            s = signal(H1SessionMomentum(), Market(h1=h1, h4=trend(600, H4, OPEN, 4.0, d)))
            self.assertEqual((s['side'], s['trigger_price'], s['initial_tp'], s['timeframe']), (side, entry, None, 'H1'))
            self.assertAlmostEqual(s['initial_sl'], entry - d * 1.8 * wilder_atr(h1)[-1], places=2)

    def test_needs_the_touch_the_candle_colour_and_both_trends(self):
        self.assertIsNone(signal(H1SessionMomentum(), Market(h1=self.h1(dip=False))))
        self.assertIsNone(signal(H1SessionMomentum(), Market(h1=self.h1(green=False))))
        self.assertIsNone(signal(H1SessionMomentum(), Market(h1=self.h1(), h4=trend(600, H4, OPEN, 4.0, -1))))

    def test_choppy_h4_is_no_entry(self):
        self.assertAlmostEqual(efficiency([0, 1, 2, 3], 3), 1.0)
        self.assertAlmostEqual(efficiency([0, 1, 0, 1], 3), 1 / 3)
        self.assertIsNone(signal(H1SessionMomentum({'er_min': 1.1}), Market(h1=self.h1())))

    def test_signal_candles_open_8_to_16_server(self):
        for hour_utc, want in ((6, False), (7, True), (15, True), (16, False)):     # entry 08, 09, 17, 18 server
            t = at(2026, 12, 16, hour_utc)
            m = Market(h1=self.h1(end=t), h4=trend(600, H4, t - t % H4, 4.0))
            self.assertEqual(signal(H1SessionMomentum(), m, t + 5) is not None, want, hour_utc)

    def test_closes_after_36_h1_candles(self):
        a, m = H1SessionMomentum(), Market()
        p = dict(side='BUY', status='OPEN', entry_price=4000.0, stop=3900.0, risk=100.0, mfe_r=0.0, entry_bar=OPEN - 36 * H1)
        a.manage_position(p, m, 'XAUUSD', OPEN + 5)
        self.assertEqual(p['entry_candle_end'], OPEN + 5)


class Registration(unittest.TestCase):
    def test_both_registered_paused_and_held_over_the_weekend(self):
        import weekend_close
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 't.sqlite3'))
            ensure_default_agents(eng, {})
            for sid in ('XAU_H4_WEEKLY_BRK', 'XAU_H1_SESSION_MOM'):
                self.assertTrue(weekend_close.strategy_exempt(sid, {}))
                got = [la for la in eng.agents.values() if la.agent.strategy_id == sid]
                self.assertEqual([(la.symbol, la.status) for la in got], [('XAUUSD', 'PAUSED')])

    def test_the_first_agent_keeps_its_id(self):
        self.assertEqual(H1Donchian().config_id, '48ba224d6686')


if __name__ == '__main__':
    unittest.main()
