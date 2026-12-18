"""VIP_CLONE (momentum push clone, 15/15/30) paper agent: deterministic M1 fixtures, no MT5."""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from market_data import Bar
from live_test_vip_clone import VipClone
from lt_testkit import q

MYT = ZoneInfo('Asia/Kuala_Lumpur')
M1 = 60


def myt(h, mi, d=16):
    return datetime(2026, 12, d, h, mi, tzinfo=MYT).timestamp()


class Market:
    def __init__(self, bars):
        self.bars = bars

    def candles(self, symbol, tf, n, now=None):
        assert tf == 'M1'
        return [b for b in self.bars if b.time + M1 <= now][-n:]


def bars(end, closes):
    """M1 bars whose last one closes at `end`; high/low = close +-0.2."""
    t0 = int(end) - len(closes) * M1
    return [Bar(t0 + i * M1, c, c + 0.2, c - 0.2, c) for i, c in enumerate(closes)]


FLAT = [3700.0] * 60


def push(d=1):
    """Flat hour, then a 4-point push in the last 5 bars (15-min move 4, at the 1 h extreme)."""
    return FLAT[:-5] + [3700 + d * x for x in (0.8, 1.6, 2.4, 3.2, 4.0)]


def ev(agent, market, t, bid, state):
    return agent.evaluate(t, q(bid, bid + 0.3, t), [], .01, state, market=market, symbol='XAUUSD')


class VipCloneTest(unittest.TestCase):
    def test_buy_after_push_with_half_at_tp1_and_breakeven(self):
        t = myt(10, 0)
        s = ev(VipClone(), Market(bars(t, push())), t + 2, 3704.0, {})
        self.assertEqual((s['side'], s['initial_sl'], s['initial_tp']), ('BUY', 3689.3, 3734.3))
        self.assertEqual((s['extra']['partial_price'], s['extra']['partial_fraction'], s['extra']['be_on_partial']),
                         (3719.3, 0.5, True))
        self.assertEqual(s['entry_candle_end'], t + 2 + 24 * 3600)

    def test_sell_after_push_down(self):
        t = myt(10, 0)
        s = ev(VipClone(), Market(bars(t, push(-1))), t + 2, 3696.0, {})
        self.assertEqual((s['side'], s['initial_sl'], s['initial_tp']), ('SELL', 3711.0, 3666.0))

    def test_no_signal_on_small_push_or_off_the_5_minute_mark(self):
        t = myt(10, 0)
        small = FLAT[:-5] + [3700.4, 3700.8, 3701.2, 3701.6, 3701.9]
        self.assertIsNone(ev(VipClone(), Market(bars(t, small)), t + 2, 3702.0, {}))
        t2 = myt(10, 3)
        self.assertIsNone(ev(VipClone(), Market(bars(t2, push())), t2 + 2, 3704.0, {}))

    def test_not_before_6_myt_and_three_a_day(self):
        t = myt(5, 55)
        self.assertIsNone(ev(VipClone(), Market(bars(t, push())), t + 2, 3704.0, {}))
        a, st = VipClone(), {}
        for k in range(3):
            t = myt(10, 5 * k)
            self.assertIsNotNone(ev(a, Market(bars(t, push())), t + 2, 3704.0, st))
        t = myt(10, 15)
        self.assertIsNone(ev(a, Market(bars(t, push())), t + 2, 3704.0, st))
        t = myt(10, 0, d=17)                                   # a new MYT day resets the count
        self.assertIsNotNone(ev(a, Market(bars(t, push())), t + 2, 3704.0, st))

    def test_same_bar_evaluated_once(self):
        a, st, t = VipClone(), {}, myt(10, 0)
        m = Market(bars(t, push()))
        self.assertIsNotNone(ev(a, m, t + 2, 3704.0, st))
        self.assertIsNone(ev(a, m, t + 17, 3704.0, st))

    def test_registered_paused_on_xauusd(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 't.sqlite3'))
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'VIP_CLONE']
            self.assertEqual([(la.symbol, la.status) for la in got], [('XAUUSD', 'PAUSED')])


if __name__ == '__main__':
    unittest.main()
