import unittest

import configure_20_pairs as c


class Configure20Pairs(unittest.TestCase):
    def test_moves_the_live_test_pairs_onto_the_desk_once(self):
        cfg = {'symbols': ['XAUUSD', 'EURUSD'], 'confluence': {'symbols': ['XAUUSD']},
               'live_test_extra_symbols': ['EURJPY', 'XAUEUR', 'USDSGD']}
        self.assertEqual(c.apply(cfg), c.ADDED)
        self.assertEqual(cfg['symbols'], ['XAUUSD', 'EURUSD'] + c.ADDED)
        self.assertEqual(cfg['confluence']['symbols'], ['XAUUSD'] + c.ADDED)
        self.assertEqual(cfg['live_test_extra_symbols'], ['USDSGD'])        # other extras stay Live Test only
        self.assertEqual(c.apply(cfg), [])                                  # running again changes nothing
        self.assertEqual(len(cfg['symbols']), 10)


if __name__ == '__main__':
    unittest.main()
