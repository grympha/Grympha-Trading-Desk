"""The Live Test simulation follows the live account's own rules, so its record only holds trades the
live account could take and hold: the Friday weekend close and the 25%-of-stop spread limit."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from dashboard_store import Store
from live_test import LiveTestEngine
from market_data import Quote

FRI_1900 = datetime(2026, 11, 27, 19, 0, tzinfo=timezone.utc).timestamp()   # MT5 server clock
FRI_2005 = FRI_1900 + 65 * 60
ON = {'weekend_close': {'enabled': True}}   # explicit: test_demo_execution turns the default off


class Stub:
    strategy_id, version, config_id, timeframe = 'STUB', 'stub@1', 'c1', 'M5'
    config = {'max_positions': 1, 'max_gap_seconds': 7200}

    def label(self):
        return 'Stub'

    def evaluate(self, now, quote, candles, point, state):
        return state.pop('next', None)


class Market:
    def __init__(self, symbol):
        self.symbol, self.q = symbol, None

    def set(self, bid, ask, t):
        self.q = Quote(self.symbol, bid, ask, t, 0.0, 0.01, 2)

    def quote(self, symbol, now=None):
        return self.q

    def is_fresh(self, q):
        return True

    def candles(self, *a, **k):
        return []


def signal(side='BUY', sl=95.0, tp=120.0):
    return dict(side=side, signal_reason='test', signal_time=0, trigger_price=100.0, initial_sl=sl,
                initial_tp=tp, timeframe='M5', entry_candle_end=None)


class LiveRulesParity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / 'db.sqlite3')

    def agent(self, symbol='XAUUSD', rules_cfg=ON):
        eng = LiveTestEngine(self.store, rules_cfg=rules_cfg)
        return eng, eng.register(Stub(), symbol, 'RUNNING'), Market(symbol)

    def test_open_trade_is_closed_on_friday_evening_like_live(self):
        eng, la, m = self.agent()
        m.set(100.0, 100.2, FRI_1900); la.state['next'] = signal()
        eng._run_agent(la, m, FRI_1900)
        self.assertEqual(len(la.open_positions), 1)
        m.set(101.0, 101.2, FRI_2005)
        eng._run_agent(la, m, FRI_2005)
        self.assertEqual(la.open_positions, [])
        trade = eng.trades(la.id)[0]
        self.assertEqual((trade['exit_reason'], trade['exit_price']), ('WEEKEND_CLOSE', 101.0))

    def test_no_new_entry_after_friday_close(self):
        eng, la, m = self.agent()
        m.set(100.0, 100.2, FRI_2005); la.state['next'] = signal()
        eng._run_agent(la, m, FRI_2005)
        self.assertEqual(la.open_positions, [])
        self.assertEqual(eng.signals(la.id)[0]['reason'], 'WEEKEND_RULE')

    def test_crypto_keeps_its_trade_over_the_weekend(self):
        eng, la, m = self.agent('BTCUSD')
        m.set(100.0, 100.2, FRI_1900); la.state['next'] = signal()
        eng._run_agent(la, m, FRI_1900)
        m.set(101.0, 101.2, FRI_2005)
        eng._run_agent(la, m, FRI_2005)
        self.assertEqual(len(la.open_positions), 1)

    def test_b6_holds_and_enters_over_the_weekend_like_live(self):
        eng, la, m = self.agent()
        la.agent.strategy_id = 'B6_GUIDE'
        m.set(100.0, 100.2, FRI_1900); la.state['next'] = signal()
        eng._run_agent(la, m, FRI_1900)
        m.set(101.0, 101.2, FRI_2005)
        eng._run_agent(la, m, FRI_2005)
        self.assertEqual(len(la.open_positions), 1)

    def test_weekend_rule_switched_off_in_config_is_followed(self):
        eng, la, m = self.agent(rules_cfg={'weekend_close': {'enabled': False}})
        m.set(100.0, 100.2, FRI_1900); la.state['next'] = signal()
        eng._run_agent(la, m, FRI_1900)
        m.set(101.0, 101.2, FRI_2005)
        eng._run_agent(la, m, FRI_2005)
        self.assertEqual(len(la.open_positions), 1)

    def test_entry_live_would_refuse_for_spread_is_skipped(self):
        eng, la, m = self.agent()
        # stop 1.0 from the 100.2 ask: a 0.3 spread is over 25% of it -> live blocks, so the sim does too
        m.set(99.9, 100.2, FRI_1900); la.state['next'] = signal(sl=99.2)
        eng._run_agent(la, m, FRI_1900)
        self.assertEqual(la.open_positions, [])
        self.assertEqual(eng.signals(la.id)[0]['reason'], 'SPREAD_OVER_25PCT_OF_STOP')
        m.set(100.0, 100.2, FRI_1900 + 60); la.state['next'] = signal(sl=99.2)   # 0.2 <= 0.25
        eng._run_agent(la, m, FRI_1900 + 60)
        self.assertEqual(len(la.open_positions), 1)


if __name__ == '__main__':
    unittest.main()
