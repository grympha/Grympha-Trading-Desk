"""Unit tests for the BOE Scalp Live Test agent (4H bias, 15m zone, read-only guard)."""
import re
import unittest
from pathlib import Path

from market_data import Bar
from live_test_boe import BoeScalp

T0 = 1_700_000_000


class H4Bias(unittest.TestCase):
    def test_sell_rejection_sweeps_prior_high_and_closes_below(self):
        prev = Bar(T0, 100, 105, 99, 104)
        last = Bar(T0 + 14400, 104, 110, 103, 103.5)      # wick 6 of range 7
        self.assertEqual(BoeScalp()._h4_bias([prev, last])[0], 'SELL')

    def test_buy_rejection_mirrors(self):
        prev = Bar(T0, 104, 105, 100, 101)
        last = Bar(T0 + 14400, 101, 102, 94, 101.5)
        self.assertEqual(BoeScalp()._h4_bias([prev, last])[0], 'BUY')

    def test_close_above_prior_high_is_no_bias(self):
        prev = Bar(T0, 100, 105, 99, 104)
        last = Bar(T0 + 14400, 104, 110, 103, 106)
        self.assertIsNone(BoeScalp()._h4_bias([prev, last]))

    def test_small_wick_is_no_bias(self):
        prev = Bar(T0, 100, 105, 99, 104)
        last = Bar(T0 + 14400, 110, 110.5, 103, 104.5)    # big body, small wick
        self.assertIsNone(BoeScalp()._h4_bias([prev, last]))


class M15Zone(unittest.TestCase):
    def _bars(self, extra=()):
        b = [Bar(T0 + i * 900, *v) for i, v in enumerate([(10, 10.5, 9.5, 10), (10, 10.2, 9.0, 9.1),
                                                          (9.1, 9.2, 8.0, 8.1), (8.1, 8.8, 7.5, 7.6)])]
        return b + [Bar(T0 + (4 + i) * 900, *v) for i, v in enumerate(extra)]

    def test_bearish_fvg_after_bias(self):
        # c1 = bar1 (low 9.0), c3 = bar3 (high 8.8) -> zone [8.8, 9.0]
        self.assertEqual(BoeScalp._m15_zone(self._bars(), 'SELL', T0 + 900), (8.8, 9.0, T0 + 3 * 900))

    def test_fvg_before_bias_ignored(self):
        self.assertIsNone(BoeScalp._m15_zone(self._bars(), 'SELL', T0 + 2 * 900))

    def test_zone_closed_through_is_dropped(self):
        self.assertIsNone(BoeScalp._m15_zone(self._bars([(7.6, 9.3, 7.5, 9.2)]), 'SELL', T0 + 900))


class ReadOnly(unittest.TestCase):
    def test_no_order_api(self):
        src = Path(__file__).with_name('live_test_boe.py').read_text(encoding='utf-8')
        code = re.sub(r'""".*?"""', '', src, flags=re.S)
        for word in ('order_send', 'order_check', 'positions_get', 'agent_execution', 'demo_execution'):
            self.assertNotIn(word, code)


if __name__ == '__main__':
    unittest.main()
