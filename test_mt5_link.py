"""mt5_link.Link: alert once after 2 min down, reconnect with growing waits, alert once when back."""
import unittest
from types import SimpleNamespace

from mt5_link import Link


class FakeMT5:
    def __init__(self):
        self.up, self.inits, self.shutdowns, self.fix_on_init = True, 0, 0, False

    def terminal_info(self):
        return SimpleNamespace(connected=self.up)

    def account_info(self):
        return SimpleNamespace(login=1) if self.up else None

    def shutdown(self):
        self.shutdowns += 1

    def initialize(self, **kw):
        self.inits += 1
        if self.fix_on_init:
            self.up = True
        return self.up

    def last_error(self):
        return (-1, 'x')


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.m, self.sent = FakeMT5(), []
        self.link = Link(self.m, {}, alert=self.sent.append)

    def test_connected_does_nothing(self):
        self.assertTrue(self.link.check(0))
        self.assertEqual((self.sent, self.m.inits), ([], 0))

    def test_short_blip_is_silent(self):
        self.m.up = False
        self.assertFalse(self.link.check(0)); self.assertFalse(self.link.check(100))
        self.m.up = True
        self.assertTrue(self.link.check(110))
        self.assertEqual((self.sent, self.m.inits), ([], 0))

    def test_alerts_once_retries_with_backoff_then_says_back(self):
        self.m.up = False
        self.link.check(0)
        for t in (120, 135, 150, 165):
            self.link.check(t)
        self.assertEqual(len(self.sent), 1)
        self.assertIn('lost its broker connection', self.sent[0])
        self.assertEqual(self.m.inits, 2)                     # at 120 and 150 (wait 30 s), not every cycle
        self.link.check(200); self.assertEqual(self.m.inits, 2)   # next wait is 60 s -> 210
        self.link.check(211); self.assertEqual(self.m.inits, 3)
        self.m.up = True
        self.assertTrue(self.link.check(400))
        self.assertIn('connection is back', self.sent[-1])
        self.assertEqual(len(self.sent), 2)

    def test_reconnect_that_works_reports_back_at_once(self):
        self.m.up, self.m.fix_on_init = False, True
        self.link.check(0)
        self.assertTrue(self.link.check(121))
        self.assertEqual(self.m.shutdowns, 1)
        self.assertEqual(len(self.sent), 2)


if __name__ == '__main__':
    unittest.main()
