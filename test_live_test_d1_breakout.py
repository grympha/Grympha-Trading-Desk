"""D1_BREAKOUT (55/20 daily breakout, BTCUSD + ETHUSD) paper agent. Hand-made daily candles, no MT5."""
import tempfile
import unittest
from pathlib import Path

from market_data import Bar
from live_test import LiveTestEngine, build_agent, ensure_default_agents
from dashboard_store import Store
from lt_testkit import q

D1 = 86400
T0 = 1_700_006_400 // D1 * D1


def flat(n=80):
    """n quiet candles: high 101, low 99, close 100 -> 55-day range 99..101, ATR20 = 2."""
    return [Bar(T0 + i * D1, 100.0, 101.0, 99.0, 100.0) for i in range(n)]


def add(bars, close, high=None, low=None):
    o = bars[-1].close
    return bars + [Bar(bars[-1].time + D1, o, high or max(o, close), low or min(o, close), close)]


class Market:
    def __init__(self, bars):
        self.bars = bars

    def candles(self, symbol, tf, n, now=None):
        assert tf == 'D1'
        return [b for b in self.bars if b.time + D1 <= now][-n:]


def signal(bars, late=5, spread=0.1):
    a, st, m = build_agent('D1_BREAKOUT', {}), {}, Market(bars)
    end = bars[-1].time + D1
    a.evaluate(end - D1 + 5, q(100, 100 + spread, end - D1 + 5), [], .01, st, market=m, symbol='BTCUSD')   # warm-up
    px = bars[-1].close
    return a.evaluate(end + late, q(px, px + spread, end + late), [], .01, st, market=m, symbol='BTCUSD')


class D1BreakoutTest(unittest.TestCase):
    def test_close_above_55_day_high_buys_with_3_atr_stop_and_no_target(self):
        s = signal(add(flat(), 103.0))
        atr = (19 * 2 + 3) / 20                              # breakout candle 100 -> 103
        self.assertEqual((s['side'], s['initial_tp']), ('BUY', None))
        self.assertAlmostEqual(s['initial_sl'], 103.1 - 3 * atr, places=2)

    def test_close_below_55_day_low_sells(self):
        s = signal(add(flat(), 97.0))
        self.assertEqual(s['side'], 'SELL')
        self.assertAlmostEqual(s['initial_sl'], 97.0 + 3 * (19 * 2 + 3) / 20, places=2)

    def test_wick_alone_or_a_close_on_the_level_is_no_signal(self):
        self.assertIsNone(signal(add(flat(), 100.5, high=105.0)))
        self.assertIsNone(signal(add(flat(), 101.0)))

    def test_no_trade_on_an_old_candle(self):
        self.assertIsNone(signal(add(flat(), 103.0), late=2 * 3600))

    def test_restart_never_trades_the_first_candle_seen(self):
        bars = add(flat(), 103.0)
        now = bars[-1].time + D1 + 5
        a = build_agent('D1_BREAKOUT', {})
        self.assertIsNone(a.evaluate(now, q(103, 103.1, now), [], .01, {}, market=Market(bars), symbol='BTCUSD'))

    def test_exit_on_close_beyond_the_20_day_opposite_extreme(self):
        a = build_agent('D1_BREAKOUT', {})
        bars = add(flat(), 103.0)
        start = bars[-1].time + D1
        pos = dict(side='BUY', entry_price=103.0, stop=90.0, entry_bar=start)
        bars = add(bars, 99.5, low=98.5)                     # wick below the 20-day low, close above it
        a.manage_position(pos, Market(bars), 'BTCUSD', start + D1 + 5)
        self.assertNotIn('entry_candle_end', pos)
        bars = add(bars, 98.0)                               # closes below 98.5
        a.manage_position(pos, Market(bars), 'BTCUSD', start + 2 * D1 + 5)
        self.assertEqual(pos['entry_candle_end'], start + 2 * D1 + 5)
        self.assertEqual(pos['stop'], 90.0)                  # the stop never moves

    def test_sell_exit_and_an_exit_missed_while_the_bot_was_off(self):
        a = build_agent('D1_BREAKOUT', {})
        bars = add(flat(), 97.0)
        start = bars[-1].time + D1
        bars = add(add(bars, 101.5), 100.0)                  # exit close, then one more candle
        pos = dict(side='SELL', entry_price=97.0, stop=110.0, entry_bar=start)
        a.manage_position(pos, Market(bars), 'BTCUSD', start + 2 * D1 + 5)
        self.assertEqual(pos['entry_candle_end'], start + 2 * D1 + 5)

    def test_registered_paused_on_btc_and_eth_only(self):
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 't.sqlite3'))
            ensure_default_agents(eng, {'symbols': ['XAUUSD', 'BTCUSD', 'ETHUSD']})
            got = sorted((la.symbol, la.status) for la in eng.agents.values() if la.agent.strategy_id == 'D1_BREAKOUT')
        self.assertEqual(got, [('BTCUSD', 'PAUSED'), ('ETHUSD', 'PAUSED')])


if __name__ == '__main__':
    unittest.main()
