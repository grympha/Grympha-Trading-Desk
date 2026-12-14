"""London Opening Range Breakout + Retest (XAUUSD) test agent: deterministic fixtures, no MT5."""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from market_data import Bar
from live_test_london_orb import LondonOrb
from lt_testkit import q

LDN = ZoneInfo('Europe/London')
M5, M15 = 300, 900


def ldn(h, mi, d=14, mo=1):          # 14 Jan 2026 (winter: London = UTC)
    return datetime(2026, mo, d, h, mi, tzinfo=LDN).timestamp()


class Market:
    """Closed bars only, like ReadOnlyMarketData.candles."""
    def __init__(self, m5, m15):
        self.bars = {'M5': m5, 'M15': m15}

    def candles(self, symbol, tf, n, now=None):
        dur = M5 if tf == 'M5' else M15
        return [b for b in self.bars[tf] if b.time + dur <= now][-n:]


def build(after, d=14, mo=1):
    """40 quiet M5 bars (range 2/bar -> ATR ~2) before 08:00, the 08:00-08:30 range 2000-2006,
    then `after` = [(high, low, close), ...] from 08:30. M15 bars with ATR ~6."""
    start = ldn(8, 0, d, mo)
    m5 = [Bar(int(start - (40 - i) * M5), 2003, 2004, 2002, 2003) for i in range(40)]
    m5 += [Bar(int(start + i * M5), 2003, 2006, 2000, 2003) for i in range(6)]
    m5 += [Bar(int(start + (6 + i) * M5), 0, h, l, c) for i, (h, l, c) in enumerate(after)]
    m15 = [Bar(int(start - (30 - i) * M15), 2003, 2006, 2000, 2003) for i in range(30 + 12)]
    return Market(m5, m15)


def run(market, until, agent=None, bid=2007.0):
    """Evaluate every 15 s from 08:30 to `until` at a fixed quote; returns (signal, state)."""
    agent = agent or LondonOrb()
    state, t = {}, ldn(8, 30)
    while t <= until:
        sig = agent.evaluate(t, q(bid, bid + .2, t), market.candles('XAUUSD', 'M5', 80, now=t), .01, state,
                             market=market, symbol='XAUUSD')
        if sig:
            return sig, state
        t += 15
    return None, state


class Rules(unittest.TestCase):
    def test_buy_after_break_and_retest_enters_next_open(self):
        m = build([(2009, 2005, 2008), (2008.5, 2005.5, 2007.5)])      # 08:30 breaks up, 08:35 retests 2006
        sig, _ = run(m, ldn(9, 0))
        self.assertEqual(sig['side'], 'BUY')
        self.assertEqual(sig['signal_time'], ldn(8, 35))
        self.assertGreaterEqual(sig['extra']['fill_price'], 2007.0)
        entry = 2007.2                                                  # ask at 08:40:00
        self.assertAlmostEqual(sig['initial_sl'], 1999.99)
        self.assertAlmostEqual(sig['initial_tp'], round(entry + 1.5 * (entry - 1999.99), 2))
        self.assertEqual(sig['entry_candle_end'], ldn(8, 40) + 7200)     # 2-hour time exit

    def test_sell_mirror(self):
        m = build([(2001, 1997, 1998), (2000.5, 1997.5, 1999)])
        sig, _ = run(m, ldn(9, 0), bid=1998.8)
        self.assertEqual(sig['side'], 'SELL')
        self.assertAlmostEqual(sig['initial_sl'], 2006.01)

    def test_no_retest_no_trade(self):
        m = build([(2009, 2005, 2008)] + [(2012, 2007, 2011)] * 7)      # never comes back to 2006
        sig, state = run(m, ldn(10, 0))
        self.assertIsNone(sig)
        self.assertIn('RETEST_TIMEOUT', [e['reason'] for e in state['_emit']])

    def test_retest_after_30_minutes_is_too_late(self):
        m = build([(2009, 2005, 2008)] + [(2012, 2007, 2011)] * 6 + [(2008, 2005.5, 2007)])
        self.assertIsNone(run(m, ldn(10, 0))[0])

    def test_range_too_small_vs_m5_atr_is_skipped(self):
        m = build([(2006, 2002, 2005), (2005.5, 2002.5, 2004.5)])
        m.bars['M5'] = [Bar(b.time, b.open, 2003.5, 2003.0, b.close) if ldn(8, 0) <= b.time < ldn(8, 30) else b
                        for b in m.bars['M5']]                          # 0.5 range, ATR ~1.4
        sig, state = run(m, ldn(9, 0))
        self.assertIsNone(sig)
        self.assertIn('RANGE_SIZE', [e['reason'] for e in state['_emit']])

    def test_range_too_large_vs_m5_atr_is_skipped(self):
        m = build([(2009, 2005, 2008), (2008.5, 2005.5, 2007.5)])      # range 6, ATR ~3.7 -> 1.6x
        sig, state = run(m, ldn(9, 0), LondonOrb({'max_range_atr': 1.0}))
        self.assertIsNone(sig)
        self.assertIn('RANGE_SIZE', [e['reason'] for e in state['_emit']])

    def test_time_exit_can_be_switched_off(self):
        m = build([(2009, 2005, 2008), (2008.5, 2005.5, 2007.5)])
        sig, _ = run(m, ldn(9, 0), LondonOrb({'time_exit_minutes': None}))
        self.assertIsNone(sig['entry_candle_end'])

    def test_side_agent_sits_out_the_other_breakout(self):
        m = build([(2009, 2005, 2008), (2008.5, 2005.5, 2007.5)])      # BUY day
        sig, state = run(m, ldn(9, 0), LondonOrb({'side': 'SELL'}))
        self.assertIsNone(sig)
        self.assertIn('OTHER_SIDE', [e['reason'] for e in state['_emit']])
        self.assertEqual(run(m, ldn(9, 0), LondonOrb({'side': 'BUY'}))[0]['side'], 'BUY')

    def test_registered_paused_as_buy_and_sell_paper_agents_without_time_exit(self):
        import tempfile
        from pathlib import Path
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 'x.sqlite3'), None)
            ensure_default_agents(eng, {})
            got = {la.agent.config['side']: la for la in eng.agents.values() if la.agent.strategy_id == 'LONDON_ORB'}
            self.assertEqual(set(got), {'BUY', 'SELL'})
            for la in got.values():
                self.assertEqual(la.base_symbol, 'XAUUSD')
                self.assertEqual(la.status, 'PAUSED')
                self.assertIsNone(la.agent.config['time_exit_minutes'])

    def test_one_trade_per_day(self):
        m = build([(2009, 2005, 2008), (2008.5, 2005.5, 2007.5)])
        agent, state, n = LondonOrb(), {}, 0
        t = ldn(8, 30)
        while t <= ldn(10, 0):
            if agent.evaluate(t, q(2007, 2007.2, t), m.candles('XAUUSD', 'M5', 80, now=t), .01, state,
                              market=m, symbol='XAUUSD'):
                n += 1
            t += 15
        self.assertEqual(n, 1)

    def test_summer_time_follows_london(self):
        m = build([(2009, 2005, 2008), (2008.5, 2005.5, 2007.5)], d=15, mo=7)   # BST: 08:00 London = 07:00 UTC
        agent, state, t, sig = LondonOrb(), {}, ldn(8, 30, 15, 7), None
        while t <= ldn(9, 0, 15, 7) and not sig:
            sig = agent.evaluate(t, q(2007, 2007.2, t), m.candles('XAUUSD', 'M5', 80, now=t), .01, state,
                                 market=m, symbol='XAUUSD')
            t += 15
        self.assertEqual(sig['side'], 'BUY')

    def test_stop_cap_and_spread(self):
        m = build([(2009, 2005, 2008), (2008.5, 2005.5, 2007.5)])
        sig, state = run(m, ldn(9, 0), LondonOrb({'max_sl_m15_atr': 0.5}))  # stop ~7.2 > 0.5 x ~6
        self.assertIsNone(sig)
        self.assertIn('STOP_TOO_WIDE', [e['reason'] for e in state['_emit']])


if __name__ == '__main__':
    unittest.main()
