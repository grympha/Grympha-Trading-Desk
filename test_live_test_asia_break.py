"""London Asia-range break (XAUUSD) paper agent: deterministic fixtures, no MT5."""
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from market_data import Bar
from live_test_asia_break import AsiaBreak
from lt_testkit import q

NY = ZoneInfo('America/New_York')
M5 = 300
DAY = datetime(2026, 1, 14)                   # a Wednesday


def ny(h, mi, day=DAY):
    return datetime(day.year, day.month, day.day, h, mi, tzinfo=NY).timestamp()


class Market:
    def __init__(self, bars):
        self.bars = bars

    def candles(self, symbol, tf, n, now=None):
        assert tf == 'M5'
        return [b for b in self.bars if b.time + M5 <= now][-n:]


def asia(day, lo, hi):
    """96 M5 bars from 19:00 NY the evening before `day` to 02:55, spanning lo..hi."""
    t0 = ny(19, 0, day - timedelta(days=1))
    return [Bar(int(t0 + i * M5), lo + 1, hi if i == 10 else lo + 2, lo if i == 20 else lo + 1, lo + 1)
            for i in range(96)]


def build(today_lo=2000.0, today_hi=2010.0, after=()):
    """20 earlier weekday Asia ranges 10 wide, today's range, then `after` bars from 03:00 [(h, l)]."""
    bars, d = [], DAY
    days = []
    while len(days) < 20:
        d -= timedelta(days=1)
        if d.weekday() < 5:
            days.append(d)
    for d in reversed(days):
        bars += asia(d, 1900.0, 1910.0)
    bars += asia(DAY, today_lo, today_hi)
    bars += [Bar(int(ny(3, 0) + i * M5), today_lo + 1, h, l, l + 1) for i, (h, l) in enumerate(after)]
    return Market(bars)


def run(market, start, until, bid, spread=0.2, agent=None):
    agent = agent or AsiaBreak()
    state, t = {}, start
    while t <= until:
        sig = agent.evaluate(t, q(bid, bid + spread, t), market.candles('XAUUSD', 'M5', 80, now=t), .01, state,
                             market=market, symbol='XAUUSD')
        if sig:
            return sig, state
        t += 15
    return None, state


class Rules(unittest.TestCase):
    def test_buy_when_the_ask_reaches_range_high_plus_ten_cents(self):
        sig, _ = run(build(), ny(3, 0), ny(3, 10), bid=2009.95)        # ask 2010.15 >= 2010.10
        self.assertEqual(sig['side'], 'BUY')
        self.assertAlmostEqual(sig['extra']['fill_price'], 2010.15)
        self.assertEqual(sig['initial_sl'], 2000.0)                     # opposite side of the range
        self.assertAlmostEqual(sig['initial_tp'], round(2010.15 + 1.5 * 10.15, 2))
        self.assertEqual(sig['entry_candle_end'], ny(11, 0))           # time exit 11:00 NY

    def test_sell_stop_is_range_high_plus_the_spread(self):
        sig, _ = run(build(), ny(3, 0), ny(3, 10), bid=1999.85)
        self.assertEqual(sig['side'], 'SELL')
        self.assertAlmostEqual(sig['initial_sl'], 2010.2)
        self.assertAlmostEqual(sig['initial_tp'], round(1999.85 - 1.5 * (2010.2 - 1999.85), 2))

    def test_no_trade_inside_the_range(self):
        sig, state = run(build(), ny(3, 0), ny(6, 5), bid=2005.0)
        self.assertIsNone(sig)
        self.assertIn('NO_BREAK', [e['reason'] for e in state['_emit']])

    def test_range_wider_than_twice_the_median_is_skipped(self):
        sig, state = run(build(today_hi=2030.0), ny(3, 0), ny(3, 10), bid=2031.0)
        self.assertIsNone(sig)
        self.assertEqual(state['_emit'][-1]['reason'], 'ASIA_RANGE_TOO_WIDE')

    def test_no_chase_when_armed_late_beyond_a_level(self):
        sig, state = run(build(), ny(3, 5), ny(3, 10), bid=2011.0)
        self.assertIsNone(sig)
        self.assertEqual(state['_emit'][-1]['reason'], 'ALREADY_BROKEN')

    def test_no_chase_when_a_closed_window_bar_touched_a_level(self):
        m = build(after=[(2012.0, 2004.0)])                              # 03:00 bar went above 2010.10
        sig, state = run(m, ny(3, 5), ny(3, 6), bid=2005.0)
        self.assertIsNone(sig)
        self.assertEqual(state['_emit'][-1]['reason'], 'ALREADY_BROKEN')

    def test_no_entry_after_six(self):
        sig, _ = run(build(), ny(6, 0), ny(6, 30), bid=2011.0)
        self.assertIsNone(sig)

    def test_one_trade_per_day(self):
        agent, m = AsiaBreak(), build()
        sig, state = run(m, ny(3, 0), ny(3, 1), bid=2011.0, agent=agent)
        self.assertTrue(sig)
        t = ny(3, 2)
        self.assertIsNone(agent.evaluate(t, q(1990.0, 1990.2, t), [], .01, state, market=m, symbol='XAUUSD'))

    def test_registered_paused_on_xauusd_only(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        eng = LiveTestEngine(Store(Path(tmp.name) / 'db.sqlite3'))
        ensure_default_agents(eng, {'symbols': ['XAUUSD', 'EURUSD']})
        ab = [la for la in eng.agents.values() if la.agent.strategy_id == 'ASIA_BREAK']
        self.assertEqual([(la.base_symbol, la.status) for la in ab], [('XAUUSD', 'PAUSED')])
        self.assertEqual(ab[0].agent.label(), 'Asia-range break (London) 1.5R')


if __name__ == '__main__':
    unittest.main()
