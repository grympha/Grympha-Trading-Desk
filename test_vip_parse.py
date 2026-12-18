"""VIP signal post parser: the real post formats from the V.I.P TRADES channel."""
import unittest

from vip_parse import parse

SELL = """💰Gold  Sell @ 3700 - 3710

🔒Sl: 3717

🎯Take Profit Levels:

▪️Tp1: 3690
▪️Tp2: 3685
▪️Tp3: 3680

▪️Tp4: Open

⚠️ Ensure Disciplined Risk Management."""

BUY = """🇺🇸 XAUUSD BUY  NOW 🇺🇸

• 🛡Entry  : ⬇️3680 - 3670

❌• Stop Loss 3663

•Take Profit (TP): ✅TP1:3690

✅TP2:3696

✅TP3:3700

✅TP4:Open

Utilize risk management techniques
to protect your capital."""


class ParseTest(unittest.TestCase):
    def test_sell_post(self):
        self.assertEqual(parse(SELL), dict(side='SELL', lo=3700.0, hi=3710.0, sl=3717.0, tps=[3690.0, 3685.0, 3680.0]))

    def test_buy_post_zone_written_high_to_low(self):
        self.assertEqual(parse(BUY), dict(side='BUY', lo=3670.0, hi=3680.0, sl=3663.0, tps=[3690.0, 3696.0, 3700.0]))

    def test_tp4_numeric_is_kept_out(self):
        s = parse(BUY.replace('TP4:Open', 'TP4:3830'))
        self.assertEqual(s['tps'], [3690.0, 3696.0, 3700.0])

    def test_levels_against_the_side_are_rejected(self):
        self.assertIsNone(parse(SELL.replace('Sl: 3717', 'Sl: 3650')))
        self.assertIsNone(parse(BUY.replace('TP1:3690', 'TP1:3600')))

    def test_non_signal_posts(self):
        for t in ('Get Ready', 'Third take-profit hit 🎉 200+ pips locked in', 'TP3 ⚠️⚠️⚠️', '', None,
                  'EURUSD Sell @ 1.0800 - 1.0810\nSl: 1.0820\nTp1: 1.0790'):
            self.assertIsNone(parse(t), t)

    def test_single_entry_price_and_decimals(self):
        s = parse('Gold Buy @ 4167.85\nSL: 4160\nTP1: 4177.5\nTP2: 4182')
        self.assertEqual(s, dict(side='BUY', lo=4167.85, hi=4167.85, sl=4160.0, tps=[4177.5, 4182.0]))


if __name__ == '__main__':
    unittest.main()
