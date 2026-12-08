"""Loss reason labels (Trade Review): one descriptive label per losing trade from the M1 price around it.
Read-only: it may only read candles, never send orders or change settings."""
import json
import re
import tempfile
import unittest
from pathlib import Path

import loss_reason as lr
from dashboard_store import Store

T0 = 1_800_000_000            # entry time (server epoch)
E, SL = 100.0, 99.0           # BUY, risk 1.0


def bars(path, start=T0 - 3600, flat_before=100.0, rng=0.4):
    """M1 candles: an hour of quiet candles before entry, then `path` = [(close_low, close_high)] per minute."""
    out = [(start + 60 * i, flat_before, flat_before + rng / 2, flat_before - rng / 2, flat_before) for i in range(60)]
    for i, (lo, hi) in enumerate(path):
        out.append((T0 + 60 * i, (lo + hi) / 2, hi, lo, (lo + hi) / 2))
    return out


def trade(exit_min, exit_price=SL, reason='Stop loss', tp1=103.0):
    return dict(side='BUY', entry=E, sl=SL, tp1=tp1, entry_epoch=T0, exit_epoch=T0 + 60 * exit_min,
                exit_price=exit_price, exit_reason=reason)


class Classify(unittest.TestCase):
    def test_noise_stop(self):
        path = [(99.8, 100.2), (98.9, 100.0)] + [(100.0, 101.2)] * 30      # stopped in 2 min, +1.2R soon after
        r = lr.classify(trade(1), bars(path, rng=2.0))
        self.assertEqual(r['reason'], 'NOISE_STOP')
        self.assertLessEqual(r['metrics']['min_to_1r'], 60)

    def test_wrong_direction(self):
        path = [(99.5, 100.1)] * 20 + [(98.9, 99.5)] + [(96.0, 99.2)] * 240
        self.assertEqual(lr.classify(trade(20), bars(path))['reason'], 'WRONG_DIRECTION')

    def test_gave_back(self):
        path = [(100.0, 102.6)] * 10 + [(98.9, 100.0)] + [(98.0, 99.5)] * 240   # +2.6R of a 3R TP1, then loss
        self.assertEqual(lr.classify(trade(10), bars(path))['reason'], 'GAVE_BACK')

    def test_early_entry_after_a_chase(self):
        before = [(T0 - 3600 + 60 * i, 98.5 + i * 0.025, 98.6 + i * 0.025, 98.4 + i * 0.025, 98.5 + i * 0.025) for i in range(60)]
        path = [(99.6, 100.1)] * 30 + [(98.9, 99.6)] + [(99.0, 99.8)] * 90 + [(100.0, 101.3)] * 60
        b = before + [(T0 + 60 * i, (lo + hi) / 2, hi, lo, (lo + hi) / 2) for i, (lo, hi) in enumerate(path)]
        r = lr.classify(trade(30), b)
        self.assertEqual(r['reason'], 'EARLY_ENTRY')
        self.assertGreaterEqual(r['metrics']['pre_move_r'], 1.0)

    def test_wrong_timing(self):
        path = [(99.6, 100.1)] * 30 + [(98.9, 99.6)] + [(99.0, 99.8)] * 90 + [(100.0, 101.3)] * 60
        self.assertEqual(lr.classify(trade(30), bars(path))['reason'], 'WRONG_TIMING')

    def test_choppy_when_price_ran_a_wider_stop_before_plus_1r(self):
        # stopped, then price fell to -2.2R (a stop twice as wide is hit too) before reaching +1.3R
        path = [(99.6, 100.1)] * 30 + [(98.9, 99.6)] + [(97.8, 99.0)] * 30 + [(99.0, 99.8)] * 60 + [(100.0, 101.3)] * 60
        r = lr.classify(trade(30), bars(path))
        self.assertEqual(r['reason'], 'CHOPPY')
        self.assertEqual(r['label'], 'Choppy, no clear direction')
        self.assertEqual(r['metrics']['worst_before_1r'], -2.2)
        self.assertIn('-2.2R', r['detail'])

    def test_early_exit_saved(self):
        path = [(99.4, 100.1)] * 20 + [(97.5, 99.4)] * 120                # closed at -0.5R, price fell to -2.5R
        r = lr.classify(trade(20, exit_price=99.5, reason='Expert / algorithm'), bars(path))
        self.assertEqual(r['reason'], 'EARLY_EXIT_SAVED')

    def test_no_data(self):
        self.assertEqual(lr.classify(trade(5), [])['reason'], 'NO_DATA')
        self.assertEqual(lr.classify(dict(side='BUY'), [])['reason'], 'NO_DATA')


class FakeMT5:
    TIMEFRAME_M1 = 1

    def __init__(self, candles):
        self.candles, self.calls = candles, []

    def copy_rates_range(self, symbol, tf, a, b):
        self.calls.append((symbol, a.timestamp(), b.timestamp()))
        lo, hi = a.timestamp(), b.timestamp()
        return [dict(time=t, open=o, high=h, low=l, close=c) for t, o, h, l, c in self.candles if lo <= t <= hi]


class UpdateAndAlerts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'db.sqlite3')
        from trade_review import SCHEMA
        with self.store.connect() as db:
            db.executescript(SCHEMA)
            for key, outcome, exit_min in (('L1', 'LOSS', 1), ('W1', 'WIN', 3)):
                rep = dict(key=key, outcome=outcome, side='BUY', entry=E, sl=SL, tp1=103.0, setup='S',
                           entry_epoch=T0, exit_epoch=T0 + 60 * exit_min, exit_price=SL, exit_reason='Stop loss',
                           realised=-12.5, currency='USD')
                db.execute('INSERT INTO trade_reviews VALUES (?,?,?,?,?,?,?)',
                           (key, 'acct', 'CONFLUENCE', 'XAUUSD', 1.0, T0 + 60 * exit_min, json.dumps(rep)))
        path = [(99.8, 100.2), (98.9, 100.0)] + [(100.0, 101.2)] * 300
        self.mt5 = FakeMT5(bars(path, rng=2.0))

    def test_waits_four_hours_then_labels_losses_only(self):
        with self.store.connect() as db:
            self.assertEqual(lr.update(db, self.mt5, 'acct', T0 + 3600), 0)        # too early
            self.assertEqual(self.mt5.calls, [])
            self.assertEqual(lr.update(db, self.mt5, 'acct', T0 + 5 * 3600), 1)    # the loss only
            self.assertEqual(lr.update(db, self.mt5, 'acct', T0 + 6 * 3600), 0)    # once
            got = lr.load(db, 'acct')
        self.assertEqual(list(got), ['L1'])
        self.assertEqual(got['L1']['reason'], 'NOISE_STOP')
        self.assertEqual(self.mt5.calls[0][1], T0 - 3700)                          # epochs passed unchanged (server time)

    def test_alert_once_and_not_for_backfilled_history(self):
        with self.store.connect() as db:
            lr.update(db, self.mt5, 'acct', T0 + 5 * 3600)
        msgs = lr.telegram_messages(self.store)
        self.assertEqual(len(msgs), 1)
        self.assertIn('Stop too tight', msgs[0])
        self.assertIn('-12.50 USD', msgs[0])
        self.assertEqual(lr.telegram_messages(self.store), [])
        with self.store.connect() as db:                                             # labelled 2 days late: silent
            db.execute('DELETE FROM trade_loss_reasons')
            lr.update(db, self.mt5, 'acct', T0 + 2 * 86400)
        self.assertEqual(lr.telegram_messages(self.store), [])

    def test_weekly_counts(self):
        reasons = {'a': dict(strategy='BBMA', reason='NOISE_STOP', exit_epoch=T0),
                   'b': dict(strategy='BBMA', reason='NOISE_STOP', exit_epoch=T0),
                   'c': dict(strategy='BBMA', reason='WRONG_DIRECTION', exit_epoch=T0),
                   'd': dict(strategy='ORB', reason='GAVE_BACK', exit_epoch=T0 - 30 * 86400)}
        w = lr.weekly(reasons, T0 + 3600)
        self.assertEqual(len(w), 1)
        self.assertEqual((w[0]['strategy'], w[0]['losses'], w[0]['top'], w[0]['top_share']), ('BBMA', 3, 'NOISE_STOP', 0.67))


class ReadOnly(unittest.TestCase):
    def test_no_order_or_settings_calls(self):
        src = Path(lr.__file__).read_text(encoding='utf-8')
        for token in ('order_send', 'order_check', 'positions_get', 'demo_execution', 'trade_management',
                      'agent_execution', 'save_', 'meta VALUES'):
            self.assertNotIn(token, src, token)
        self.assertTrue(re.search(r'copy_rates_range', src))


if __name__ == '__main__':
    unittest.main()
