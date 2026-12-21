"""XAU_M5_IMPULSE_PB (user SOP XAU_M5_IMPULSE_PB_V1) paper agent: a real XAUUSD M5 long setup as fixture, no MT5."""
import json
import unittest
from pathlib import Path

from market_data import Bar
from live_test_impulse_pb import ImpulsePullback, setup
from live_test_d1pb import wilder_atr
from lt_testkit import q

SRV = 7200                                   # fixture = raw MT5 server times (Dec, UTC+2); the bot's candles are UTC
FIX = json.loads(Path(__file__).with_name('test_impulse_pb_fixture.json').read_text())
M5B, M15B, H1B = ([Bar(b[0] - SRV, *b[1:]) for b in FIX[k]] for k in ('m5', 'm15', 'h1'))
OPEN = M5B[-1].time + 300                    # entry candle opens Mon 22 Dec 2025 09:25 server


class Market:
    def __init__(self, m5=M5B):
        self.m5 = m5

    def candles(self, symbol, tf, n, now=None):
        src, sec = {'M5': (self.m5, 300), 'M15': (M15B, 900), 'H1': (H1B, 3600)}[tf]
        return [b for b in src if b.time + sec <= now][-n:]


def armed(agent=None, spread=0.2):
    a, st = agent or ImpulsePullback(), {}
    a.evaluate(OPEN - 295, q(4400.0, 4400.2, OPEN - 295), [], .01, st, market=Market(), symbol='XAUUSD')
    return a.evaluate(OPEN + 5, q(4400.0, 4400.0 + spread, OPEN + 5), [], .01, st, market=Market(), symbol='XAUUSD')


class ImpulsePullbackTest(unittest.TestCase):
    def test_setup_is_a_long_on_the_real_candle(self):
        self.assertEqual(setup(M5B, M15B, H1B, ImpulsePullback().config), FIX['d'])
        self.assertEqual(FIX['d'], 1)

    def test_buy_at_ask_2_atr_stop_2r_target_2_hour_exit(self):
        s = armed()
        risk = 2 * wilder_atr(M5B)[-1]
        self.assertEqual((s['side'], s['trigger_price'], s['entry_candle_end']), ('BUY', 4400.2, OPEN + 24 * 300))
        self.assertAlmostEqual(s['initial_sl'], 4400.2 - risk, places=2)
        self.assertAlmostEqual(s['initial_tp'], 4400.2 + 2 * risk, places=2)

    def test_spread_guard_and_session_window(self):
        self.assertIsNone(armed(spread=0.2 * wilder_atr(M5B)[-1] + 0.05))        # > 10% of the 2 ATR stop
        self.assertIsNone(armed(ImpulsePullback({'sessions': [[930, 1110]]})))  # 09:20 server is London only

    def test_registered_paused(self):
        import tempfile
        from dashboard_store import Store
        from live_test import LiveTestEngine, ensure_default_agents
        with tempfile.TemporaryDirectory() as d:
            eng = LiveTestEngine(Store(Path(d) / 't.sqlite3'))
            ensure_default_agents(eng, {})
            got = [la for la in eng.agents.values() if la.agent.strategy_id == 'XAU_M5_IMPULSE_PB']
            self.assertEqual([(la.symbol, la.status) for la in got], [('XAUUSD', 'PAUSED')])


if __name__ == '__main__':
    unittest.main()
