"""Quant replay clock: the broker server is UTC+2 in winter and UTC+3 during US summer time (New York + 7 h)."""
import types
import unittest
from datetime import datetime, timezone

import quant_agent as qa
from test_quant_agent import EveryTenMinutes, m1_bars

CFG = {'tick_timestamp_offset_hours': 2, 'bar_timestamp_offset_hours': 2}


def utc(*a):
    return int(datetime(*a, tzinfo=timezone.utc).timestamp())


SPRING, AUTUMN = utc(2026, 3, 8, 7), utc(2026, 11, 1, 6)      # New York clock changes


class FakeMt5:
    """History stamped in server wall time, one M1 candle and one tick per minute of true UTC."""
    TIMEFRAME_M1, COPY_TICKS_INFO = 'M1', 1

    def __init__(self, start, end):
        self.rows = [(t, t + 3600 * (3 if SPRING <= t < AUTUMN else 2)) for t in range(start, end, 60)]

    def symbol_select(self, *_):
        return True

    def symbol_info(self, _):
        return types.SimpleNamespace(point=0.01, digits=2, trade_tick_size=0.01)

    def copy_rates_range(self, _s, _tf, a, b):
        a, b = a.timestamp(), b.timestamp()
        one = {s: t for t, s in self.rows if a <= s <= b}                    # MT5 keeps one candle per server time
        return [dict(time=s, open=t, high=t, low=t, close=t, spread=1) for s, t in sorted(one.items())]   # price = true UTC

    def copy_ticks_range(self, _s, a, b, _f):
        return [dict(time_msc=s * 1000, bid=t, ask=t) for t, s in self.rows if a <= s <= b]


class Clock(unittest.TestCase):
    def test_offset_follows_new_york(self):
        at = lambda t, base=2: qa.server_offset(t, base)
        self.assertEqual([at(SPRING - 1), at(SPRING), at(AUTUMN - 1), at(AUTUMN)], [2, 3, 3, 2])
        self.assertEqual([at(utc(2025, 3, 9, 6, 59)), at(utc(2025, 3, 9, 7)), at(utc(2025, 11, 2, 6))], [2, 3, 2])
        self.assertEqual([at(SPRING, 3), at(AUTUMN, 3)], [3, 2])       # config already measured in summer: same history
        self.assertEqual([at(SPRING, 0), at(SPRING, 5.5)], [0, 5.5])   # another broker clock: fixed, as configured

    def test_bars_and_ticks_are_true_utc_all_year(self):
        for change in (SPRING, AUTUMN):
            start, end = change - 5 * 3600, change + 5 * 3600
            mt5 = FakeMt5(start - 86400, end + 86400)
            bars = qa.load_history(mt5, 'XAUUSD', start, end, ('M1',), CFG)[0]['M1']
            times = [b[0] for b in bars]
            self.assertEqual(times, sorted(set(times)))
            clean = [b for b in bars if abs(b[0] - change) > 3600]       # the hour the server clock repeats is ambiguous
            self.assertTrue(clean and all(b[0] == b[1] for b in clean))
            ticks = [x for part in qa.load_ticks(mt5, 'XAUUSD', start, end, CFG) for x in part]
            clean = [x for x in ticks if abs(x[0] - change) > 3600]
            self.assertTrue(clean and all(x[0] == x[1] for x in clean))
            self.assertEqual((ticks[0][0], ticks[-1][0]), (start, end - 60))

    def test_server_hour_rules_move_with_the_server(self):
        """Pair hours, variant hours and a promoted agent's hours are server hours; UTC rules stay put."""
        seen = []

        class Probe(EveryTenMinutes):
            def __init__(self, server):
                super().__init__()
                self.server_hours = server
                self.config = dict(self.config, entry_hours_utc=[180, 960], n=server)
                self.config_id = f'p{server}'

            def evaluate(self, now, quote, candles, point, state):
                seen.append((now >= SPRING, self.server_hours, tuple(self.config['entry_hours_utc']),
                             eng.rules_cfg['tick_timestamp_offset_hours'], eng.management.offset_hours))

        n = 240
        bars = {'M1': m1_bars(n, start=SPRING - n * 30), 'M5': []}
        market = qa.HistoricalMarket('BTCUSD', bars, point=0.001, digits=3)
        management = lambda *_: {}
        management.offset_hours = 2
        eng = qa.ReplayEngine(rules_cfg=CFG, management=management)
        agents = [Probe(True), Probe(False)]
        eng.replay_many(agents, market, SPRING - n * 30, SPRING + n * 30)
        self.assertEqual(set(seen), {(False, True, (180, 960), 2, 2), (False, False, (180, 960), 2, 2),
                                     (True, True, (120, 900), 3, 3), (True, False, (180, 960), 3, 3)})
        self.assertEqual([a.config['entry_hours_utc'] for a in agents], [[180, 960]] * 2)     # put back afterwards
        self.assertEqual((CFG['tick_timestamp_offset_hours'], management.offset_hours), (2, 2))

    def test_which_agents_use_server_hours(self):
        from live_test_bbma import LiveBBMA
        from live_test_confluence import ConfluenceRsi, ConfluenceWide, LiveConfluence
        self.assertEqual([c.server_hours for c in (LiveBBMA, LiveConfluence, ConfluenceRsi, ConfluenceWide)],
                         [True, True, True, False])


if __name__ == '__main__':
    unittest.main()
