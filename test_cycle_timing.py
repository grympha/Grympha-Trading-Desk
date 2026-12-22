"""bbma_bot.next_wake: fixed clock slots 2 s after each poll mark, so candle closes are seen 2 s later."""
import unittest

from bbma_bot import next_wake


class NextWake(unittest.TestCase):
    def test_slots_two_seconds_after_each_mark(self):
        base = 1_000_000_020                                   # a whole minute (divisible by 60)
        self.assertEqual(next_wake(base + 3, 15), base + 17)
        self.assertEqual(next_wake(base + 16.9, 15), base + 17)
        self.assertEqual(next_wake(base + 17, 15), base + 32)   # exactly on a slot: the next one
        self.assertEqual(next_wake(base + 50, 15), base + 62)   # minute close + 2 s

    def test_long_cycle_skips_to_the_next_free_slot(self):
        base = 1_000_000_020
        self.assertEqual(next_wake(base + 40, 15), base + 47)
        self.assertEqual(next_wake(base + 33, 30), base + 62)


if __name__ == '__main__':
    unittest.main()
