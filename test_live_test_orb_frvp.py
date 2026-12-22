"""ORB + FRVP POC pullback (XAUUSD) test agent: deterministic fixtures, no MT5."""
import unittest
from datetime import datetime, timezone

from market_data import Bar
from live_test_orb_frvp import OrbFrvp, server_day, tick_profile
from lt_testkit import q

M5 = 300
D0 = datetime(2026, 1, 13, 22, 0, tzinfo=timezone.utc).timestamp()   # 00:00 server on 14 Jan (winter, UTC+2)


def srv(h, m=0):
    return D0 + h * 3600 + m * 60


def range_bids(lo=1990.0, hi=2030.0):
    """Edges at lo/hi, a heavy middle 2005-2015, the busiest price 2010.1."""
    bids = [lo, hi] + [2010.1] * 150
    p = 2005.0
    while p <= 2015.0:
        bids += [p] * 20
        p += 0.25
    return bids


class Market:
    def __init__(self, bids, m5_after):
        n = len(bids)
        self._ticks = [(srv(1) + i * (5 * 3600 - 60) / n, b, b + .1) for i, b in enumerate(bids)]
        start = srv(7)
        self.m5 = [Bar(int(start - (20 - i) * M5), 2010, 2011, 2009, 2010) for i in range(20)]
        self.m5 += [Bar(int(start + i * M5), o, h, l, c) for i, (o, h, l, c) in enumerate(m5_after)]

    def ticks(self, symbol, start, end):
        return [t for t in self._ticks if start < t[0] <= end]

    def candles(self, symbol, tf, n, now=None):
        return [b for b in self.m5 if b.time + M5 <= now][-n:]


def run(m, until, quote_at=None, agent=None):
    """Evaluate every 60 s from 01:00 server; `quote_at(t)` -> (bid, ask), default far from the POC."""
    agent, state, t = agent or OrbFrvp(), {}, srv(1)
    while t <= until:
        bid, ask = quote_at(t) if quote_at else (2020.0, 2020.1)
        sig = agent.evaluate(t, q(bid, ask, t), m.candles('XAUUSD', 'M5', 80, now=t), .01, state,
                             market=m, symbol='XAUUSD')
        if sig:
            return sig, state
        t += 60
    return None, state


def reasons(state):
    return [e['reason'] for e in state.get('_emit', [])]


class Clock(unittest.TestCase):
    def test_server_day_uses_the_fixed_bot_offset(self):
        self.assertEqual(server_day(srv(3)), ('2026-01-14', D0))
        summer = datetime(2026, 7, 14, 22, 0, tzinfo=timezone.utc).timestamp()   # bot epoch of 00:00 server
        self.assertEqual(server_day(summer + 5 * 3600), ('2026-07-15', summer))
        self.assertEqual(server_day(summer - 60)[0], '2026-07-14')


class Rules(unittest.TestCase):
    def setUp(self):
        self.poc, self.vah, self.val, _, _ = tick_profile(range_bids())

    def test_profile_poc_is_the_busiest_price(self):
        self.assertTrue(2009.9 < self.poc < 2010.6)
        self.assertTrue(self.val < self.poc < self.vah)

    def test_buy_after_vah_break_fills_at_poc(self):
        m = Market(range_bids(), [(2012, 2021, 2012, 2020)] + [(2020, 2021, 2019, 2020)] * 10)
        poc = self.poc
        sig, _ = run(m, srv(8), lambda t: (poc - .2, poc - .1) if t >= srv(7, 20) else (2020.0, 2020.1))
        self.assertEqual(sig['side'], 'BUY')
        self.assertEqual(sig['signal_time'], srv(7))
        sl = round(self.val - .6, 2)
        self.assertAlmostEqual(sig['initial_sl'], sl)
        entry = sig['trigger_price']
        self.assertAlmostEqual(sig['initial_tp'], round(entry + 2 * (entry - sl), 2), places=2)
        self.assertEqual(sig['entry_candle_end'], srv(23))

    def test_sell_after_val_break_mirror(self):
        m = Market(range_bids(), [(2008, 2008, 1999, 2000)] + [(2000, 2001, 1999, 2000)] * 10)
        poc = self.poc
        sig, _ = run(m, srv(8), lambda t: (poc + .1, poc + .2) if t >= srv(7, 20) else (2000.0, 2000.1))
        self.assertEqual(sig['side'], 'SELL')
        self.assertAlmostEqual(sig['initial_sl'], round(self.vah + .6, 2))

    def test_no_pullback_within_30_bars_times_out(self):
        m = Market(range_bids(), [(2012, 2021, 2012, 2020)] + [(2020, 2021, 2019, 2020)] * 40)
        sig, state = run(m, srv(10))
        self.assertIsNone(sig)
        self.assertIn('PULLBACK_TIMEOUT', reasons(state))

    def test_small_range_is_skipped(self):
        m = Market([2006.0, 2008.0] * 200, [(2012, 2021, 2012, 2020)])
        sig, state = run(m, srv(7, 30))
        self.assertIsNone(sig)
        self.assertEqual(reasons(state), ['RANGE_SIZE'])

    def test_bot_started_after_the_range_reads_all_ticks(self):
        m = Market(range_bids(), [(2012, 2021, 2012, 2020)] + [(2020, 2021, 2019, 2020)] * 10)
        agent, state, poc = OrbFrvp(), {}, self.poc
        t = srv(6, 30)                                    # first call long after the range closed
        sig = None
        while t <= srv(8) and not sig:
            bid, ask = (poc - .2, poc - .1) if t >= srv(7, 20) else (2020.0, 2020.1)
            sig = agent.evaluate(t, q(bid, ask, t), m.candles('XAUUSD', 'M5', 80, now=t), .01, state,
                                 market=m, symbol='XAUUSD')
            t += 60
        self.assertEqual(sig['side'], 'BUY')

    def test_registered_paused_on_xauusd(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 'x.sqlite3'), None)
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'ORB_FRVP_POC']
            self.assertEqual(len(got), 1)
            self.assertEqual(got[0].base_symbol, 'XAUUSD')
            self.assertEqual(got[0].status, 'PAUSED')


if __name__ == '__main__':
    unittest.main()
