"""Broker holidays for metals (Christmas 2026, New Year 2027): flat before the early stop, no new entries,
and quotes that stop are reported as a closed market. Pure clock rules, no MT5."""
import unittest
from datetime import datetime, timezone

import market_hours as mh
import weekend_close as wc

ON = {'weekend_close': {'enabled': True}}


def server(y, mo, d, h, mi=0):
    return int(datetime(y, mo, d, h, mi, tzinfo=timezone.utc).timestamp())


def utc(*a):
    return server(*a) - 2 * 3600          # broker winter clock: UTC+2


class MetalHolidays(unittest.TestCase):
    def closing(self, symbol, *a, cfg=ON, strategy=None):
        return wc.closing_time(symbol, server(*a), cfg, strategy)

    def test_metals_are_flat_half_an_hour_before_the_early_stop(self):
        for sym in ('XAUUSD', 'XAGUSD', 'XAUEUR'):
            self.assertFalse(self.closing(sym, 2026, 12, 24, 20, 9), sym)
            self.assertTrue(self.closing(sym, 2026, 12, 24, 20, 10), sym)
            self.assertFalse(self.closing(sym, 2026, 12, 31, 20, 29), sym)
            self.assertTrue(self.closing(sym, 2026, 12, 31, 20, 30), sym)

    def test_no_metal_entries_until_monday(self):
        for day in ((2026, 12, 25, 10), (2026, 12, 27, 23), (2027, 1, 1, 3), (2027, 1, 3, 12)):
            self.assertTrue(self.closing('XAUUSD', *day), day)
        self.assertFalse(self.closing('XAUUSD', 2026, 12, 28, 1))
        self.assertFalse(self.closing('XAUUSD', 2027, 1, 4, 1))

    def test_other_pairs_and_exempt_strategies_are_untouched(self):
        for sym in ('GBPJPY', 'BTCUSD'):
            self.assertFalse(self.closing(sym, 2026, 12, 24, 21), sym)
        self.assertFalse(self.closing('XAUUSD', 2026, 12, 24, 21, strategy='B6_GUIDE'))
        self.assertFalse(self.closing('XAUUSD', 2026, 12, 24, 21, cfg={'weekend_close': {'enabled': False}}))

    def test_market_reads_closed_from_the_stop_until_monday(self):
        self.assertEqual(mh.status(utc(2026, 12, 24, 20, 39), 'XAUUSD')[0], 'open')
        for t in ((2026, 12, 24, 20, 40), (2026, 12, 25, 12), (2026, 12, 31, 21), (2027, 1, 1, 12)):
            self.assertEqual(mh.status(utc(*t), 'XAUUSD')[0], 'holiday', t)
        self.assertEqual(mh.status(utc(2026, 12, 25, 12), 'XAUUSD')[1], utc(2026, 12, 28, 0))
        self.assertEqual(mh.status(utc(2026, 12, 28, 2), 'XAUUSD')[0], 'open')
        self.assertEqual(mh.status(utc(2026, 12, 25, 12), 'GBPJPY')[0], 'open')
        self.assertIn('holiday', mh.describe(utc(2026, 12, 25, 12), 'XAUUSD'))

    def test_holiday_is_not_a_data_gap(self):
        self.assertEqual(mh.unexplained_gap_seconds(utc(2026, 12, 24, 20, 40), utc(2026, 12, 28, 0), 'XAUUSD', 600), 0)


if __name__ == '__main__':
    unittest.main()
