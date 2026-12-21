"""XAU_WILLIAMS_VBO (user SOP XAU_WILLIAMS_VBO_V1) paper agent: scripted candles, no MT5."""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from market_data import Bar
from live_test_vbo import WilliamsVbo
from lt_testkit import q

TZ = ZoneInfo('Europe/Athens')
ARM = int(datetime(2026, 12, 16, 1, 0, tzinfo=TZ).timestamp())      # Wed 01:00 server = 23:00 UTC Tue
FLAT = int(datetime(2026, 12, 16, 23, 0, tzinfo=TZ).timestamp())
PREV = ARM - 3600 - 86400                                            # Tue D1 candle: range 40


class Market:
    def __init__(self, m1_extra=()):
        self.d1 = [Bar(PREV - 86400, 4200, 4230, 4190, 4220), Bar(PREV, 4220, 4250, 4210, 4240)]
        self.m1 = [Bar(ARM, 4240, 4241, 4239, 4240)] + list(m1_extra)

    def candles(self, symbol, tf, n, now=None):
        src, sec = (self.d1, 86400) if tf == 'D1' else (self.m1, 60)
        return [b for b in src if b.time + sec <= now][-n:]


def ev(a, st, t, bid, ask=None, market=None):
    return a.evaluate(t, q(bid, ask or bid + 0.2, t), [], .01, st, market=market or Market(), symbol='XAUUSD')


class WilliamsVboTest(unittest.TestCase):
    def test_waits_for_the_0100_candle_then_buys_at_ask_above_open_plus_half_range(self):
        a, st = WilliamsVbo(), {}
        self.assertIsNone(ev(a, st, ARM + 30, 4270))                    # 01:00 candle not closed yet
        self.assertIsNone(ev(a, st, ARM + 90, 4259.7))                  # ask 4259.9 < 4260
        s = ev(a, st, ARM + 120, 4259.9)                                # ask 4260.1 >= 4240 + 20
        self.assertEqual((s['side'], s['initial_tp'], s['entry_candle_end']), ('BUY', None, FLAT))
        self.assertAlmostEqual(s['initial_sl'], 4260.1 - 40, places=2)
        self.assertIsNone(ev(a, st, ARM + 600, 4210))                   # OCO: one trade a day

    def test_sell_at_bid_below_open_minus_half_range(self):
        s = ev(WilliamsVbo(), {}, ARM + 120, 4220)
        self.assertEqual(s['side'], 'SELL')
        self.assertAlmostEqual(s['initial_sl'], 4260.0, places=2)

    def test_no_trade_before_0100_after_2300_or_on_weekends(self):
        self.assertIsNone(ev(WilliamsVbo(), {}, ARM - 60, 4300))
        self.assertIsNone(ev(WilliamsVbo(), {}, FLAT + 60, 4300))
        sat = int(datetime(2026, 12, 19, 12, 0, tzinfo=TZ).timestamp())
        self.assertIsNone(ev(WilliamsVbo(), {}, sat, 4300))

    def test_both_legs_at_once_skips_the_day(self):
        a, st = WilliamsVbo(), {}
        self.assertIsNone(ev(a, st, ARM + 120, 4219, 4261))
        self.assertIsNone(ev(a, st, ARM + 600, 4270))

    def test_restart_after_a_level_was_touched_never_enters_late(self):
        m = Market([Bar(ARM + 60, 4240, 4262, 4239, 4255)])
        self.assertIsNone(ev(WilliamsVbo(), {}, ARM + 300, 4270, market=m))

    def test_registered_paused(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 't.sqlite3'))
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'XAU_WILLIAMS_VBO']
            self.assertEqual([(la.symbol, la.status) for la in got], [('XAUUSD', 'PAUSED')])


if __name__ == '__main__':
    unittest.main()
