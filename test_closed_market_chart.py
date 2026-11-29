"""While a market is closed the scanners still send the last closed candles for the dashboard chart."""
import unittest

import numpy as np

import scanner
from scanner import closed_market_charts


class FakeMT5:
    TIMEFRAME_H1, TIMEFRAME_M15, TIMEFRAME_M5 = 1, 2, 3

    def __init__(self, n=120):
        self.n, self.calls = n, 0

    def copy_rates_from_pos(self, symbol, tf, start, count):
        self.calls += 1
        if self.n is None:
            raise RuntimeError('terminal busy')
        t = np.arange(self.n) * 300 + 1_800_000_000
        close = 100 + np.sin(np.arange(self.n) / 5)
        return np.rec.fromarrays([t, close, close + 1, close - 1, close],
                                 names='time,open,high,low,close')


class ClosedCharts(unittest.TestCase):
    def setUp(self):
        scanner._closed_cache.clear()

    def test_candles_with_bands_and_cache(self):
        mt5 = FakeMT5()
        c = closed_market_charts(mt5, 'XAUUSD', {'bar_timestamp_offset_hours': 2}, ('H1', 'M5'), now=1000)
        self.assertEqual(set(c), {'H1', 'M5'})
        self.assertEqual(len(c['M5']), 80)
        self.assertEqual(c['M5'][-1]['time'], 1_800_000_000 + 119 * 300 - 7200)   # broker offset removed
        self.assertIsNotNone(c['M5'][-1]['upper'])
        closed_market_charts(mt5, 'XAUUSD', {}, ('H1', 'M5'), now=1100)           # within 5 minutes: cached
        self.assertEqual(mt5.calls, 2)
        closed_market_charts(mt5, 'XAUUSD', {}, ('H1', 'M5'), now=1400)
        self.assertEqual(mt5.calls, 4)

    def test_never_raises(self):
        self.assertEqual(closed_market_charts(FakeMT5(None), 'XAUUSD', {}, ('H1',), now=1), {})
        self.assertEqual(closed_market_charts(FakeMT5(10), 'EURUSD', {}, ('H1',), now=1), {})   # too little history


if __name__ == '__main__':
    unittest.main()
