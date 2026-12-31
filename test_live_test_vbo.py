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


OLD = dict(entry_timeframe='M1', k=0.5, stop_r=1.0, arm_hour=1, flat_hour=23, server_tz='Europe/Athens',
           max_gap_seconds=1800, max_positions=1)


class Market:
    """d=1: Tuesday closed above its D1 EMA50 (only BUY may trade), d=-1: below."""
    def __init__(self, m1_extra=(), d=1):
        self.d1 = [Bar(PREV - 86400 * i, 4240, 4260, 4220, 4240 - d * i) for i in range(120, 0, -1)]
        self.d1.append(Bar(PREV, 4220, 4250, 4210, 4240))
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
        s = ev(WilliamsVbo(), {}, ARM + 120, 4220, market=Market(d=-1))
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

    def test_the_level_against_the_daily_trend_ends_the_day(self):
        for d, against, wanted in ((1, 4215, 4265), (-1, 4265, 4215)):
            a, st, m = WilliamsVbo(), {}, Market(d=d)
            self.assertIsNone(ev(a, st, ARM + 120, against, market=m))
            self.assertIsNone(ev(a, st, ARM + 600, wanted, market=m))        # does not wait for the other side

    def test_trend_uses_the_prior_closed_day_only(self):
        m = Market()
        m.d1.append(Bar(ARM - 3600, 4240, 4241, 1000, 1000))                 # today's candle, still forming
        self.assertEqual(ev(WilliamsVbo(), {}, ARM + 120, 4265, market=m)['side'], 'BUY')

    def test_too_little_daily_history_is_no_trade(self):
        m = Market()
        m.d1 = m.d1[-40:]
        self.assertIsNone(ev(WilliamsVbo(), {}, ARM + 120, 4265, market=m))

    def test_a_stored_first_version_keeps_its_id_and_trades_both_sides(self):
        old = WilliamsVbo(OLD)
        self.assertEqual((old.config_id, old.version), ('d0c509de2509', 'xau_williams_vbo@1'))
        self.assertEqual(ev(old, {}, ARM + 120, 4215)['side'], 'SELL')
        self.assertEqual(WilliamsVbo().version, 'xau_williams_vbo@2')

    def test_the_new_version_takes_over_and_the_old_one_is_paused_with_its_trades(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        for was, live in (('RUNNING', False), ('PAUSED', False), ('RUNNING', True)):
            with tempfile.TemporaryDirectory() as d:
                store = Store(Path(d) / 't.sqlite3')
                eng = LiveTestEngine(store)
                old = eng.register(WilliamsVbo(OLD), 'XAUUSD', was).id
                with store.connect() as db:
                    db.execute("INSERT INTO live_test_positions VALUES ('p', ?, 'OPEN', '{\"trade_id\": \"p\"}', 0)", (old,))
                    db.execute("INSERT INTO live_test_trades VALUES ('t', ?, 1, '{}')", (old,))
                eng = LiveTestEngine(store)                                  # the bot restarts with the new code
                ensure_default_agents(eng, {}, {old} if live else ())
                got = {la.agent.version[-2:]: la.status for la in eng.agents.values()
                       if la.agent.strategy_id == 'XAU_WILLIAMS_VBO'}
                self.assertEqual(got, {'@1': 'RUNNING' if live else 'PAUSED', '@2': was})
                self.assertEqual(eng.agents[old].open_positions, [{'trade_id': 'p'}])   # still managed to its exit
                self.assertEqual(eng.trades(old) and len(eng.trades(old)), 1)
                eng.set_status(old, 'RUNNING')                               # the user's later choice stays
                ensure_default_agents(eng, {})
                self.assertEqual(eng.agents[old].status, 'RUNNING')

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
