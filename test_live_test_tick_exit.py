"""Tick exit check: simulated stop/target hits decided on every tick between 15 s cycles."""
import unittest
from datetime import datetime, timezone

from live_test import Simulator, VALID, DATA_GAP
from lt_testkit import q, new_engine


def pos(side='BUY', entry=100.0, sl=99.0, tp=None, last=100, **kw):
    p = dict(trade_id='t1', agent_id='A|XAUUSD|c', symbol='XAUUSD', side=side, entry_price=entry,
             initial_sl=sl, initial_tp=tp, stop=sl, risk=abs(entry - sl), entry_time=last,
             last_sample_epoch=last, data_quality_status=VALID, mfe_r=0.0, mae_r=0.0, status='OPEN')
    p.update(kw)
    return p


class TickWalk(unittest.TestCase):
    def test_stop_touched_between_quotes_closes_at_stop_with_tick_time(self):
        p, closed = Simulator.monitor(pos(), q(100.50, 100.60, 115), 115, 300,
                                      ticks=[(103, 99.80, 99.90), (105, 98.90, 99.00), (110, 100.40, 100.50)])
        self.assertTrue(closed)
        self.assertEqual((p['exit_price'], p['exit_time'], p['exit_reason']), (99.0, 105, 'SL'))

    def test_target_touched_between_quotes_closes_at_target(self):
        p, closed = Simulator.monitor(pos(tp=102.0), q(100.50, 100.60, 115), 115, 300,
                                      ticks=[(107, 102.10, 102.20)])
        self.assertTrue(closed)
        self.assertEqual((p['exit_price'], p['exit_time'], p['exit_reason']), (102.0, 107, 'TP'))

    def test_first_touch_wins(self):
        p, _ = Simulator.monitor(pos(tp=102.0), q(100.5, 100.6, 115), 115, 300,
                                 ticks=[(104, 102.1, 102.2), (108, 98.9, 99.0)])
        self.assertEqual(p['exit_reason'], 'TP')
        p, _ = Simulator.monitor(pos(tp=102.0), q(100.5, 100.6, 115), 115, 300,
                                 ticks=[(104, 98.9, 99.0), (108, 102.1, 102.2)])
        self.assertEqual(p['exit_reason'], 'SL')

    def test_sell_uses_ask(self):
        p, closed = Simulator.monitor(pos(side='SELL', entry=100.0, sl=101.0), q(100.0, 100.1, 115), 115, 300,
                                      ticks=[(106, 100.95, 101.05)])
        self.assertTrue(closed)
        self.assertEqual((p['exit_price'], p['exit_reason']), (101.0, 'SL'))

    def test_moved_stop_label_kept(self):
        p, _ = Simulator.monitor(pos(stop=100.0, stop_moved_by='BREAK_EVEN'), q(100.5, 100.6, 115), 115, 300,
                                 ticks=[(106, 99.95, 100.05)])
        self.assertEqual((p['exit_price'], p['exit_reason']), (100.0, 'BREAK_EVEN'))

    def test_mfe_mae_from_ticks(self):
        p, closed = Simulator.monitor(pos(), q(100.1, 100.2, 115), 115, 300,
                                      ticks=[(104, 100.8, 100.9), (108, 99.4, 99.5)])
        self.assertFalse(closed)
        self.assertEqual((p['mfe_r'], p['mae_r']), (0.8, -0.6))

    def test_stop_moves_only_from_cycle_quote(self):
        trail = dict(trail_activation_r=1.0, trail_distance_r=1.0)
        p, _ = Simulator.monitor(pos(**trail), q(100.5, 100.6, 115), 115, 300, ticks=[(105, 101.5, 101.6)])
        self.assertEqual(p['stop'], 99.0)
        p, _ = Simulator.monitor(pos(**trail), q(101.5, 101.6, 115), 115, 300, ticks=[])
        self.assertEqual(p['stop'], 100.5)

    def test_first_tick_after_pause_fills_at_tick_price(self):
        fri = datetime(2026, 12, 4, 21, 58, tzinfo=timezone.utc).timestamp()
        sun = datetime(2026, 12, 6, 23, 5, tzinfo=timezone.utc).timestamp()
        p, closed = Simulator.monitor(pos(last=fri), q(98.0, 98.1, sun + 10), sun + 10, 300,
                                      ticks=[(sun, 98.5, 98.6), (sun + 5, 98.0, 98.1)])
        self.assertTrue(closed)
        self.assertEqual((p['exit_price'], p['exit_time'], p.get('gap_fill')), (98.5, sun, 'MARKET_PAUSE'))
        self.assertEqual(p['data_quality_status'], VALID)

    def test_covered_gap_stays_valid(self):
        p, closed = Simulator.monitor(pos(last=100), q(100.1, 100.2, 500), 500, 300,
                                      ticks=[(200, 100.2, 100.3), (450, 100.1, 100.2)])
        self.assertFalse(closed)
        self.assertEqual(p['data_quality_status'], VALID)

    def test_empty_ticks_quiet_market(self):
        p, _ = Simulator.monitor(pos(last=100), q(100.1, 100.2, 500), 500, 300, ticks=[])
        self.assertEqual(p['data_quality_status'], VALID)

    def test_no_ticks_is_unchanged(self):
        a, _ = Simulator.monitor(pos(last=100), q(100.1, 100.2, 500), 500, 300)
        b, _ = Simulator.monitor(pos(last=100), q(100.1, 100.2, 500), 500, 300, ticks=None)
        self.assertEqual(a, b)
        self.assertEqual(a['data_quality_status'], DATA_GAP)


T0 = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc).timestamp()   # a Wednesday, market open


class StubAgent:
    strategy_id, version, timeframe = 'STUB', 'stub@1', 'M5'

    def __init__(self, cid='c1', signal=None):
        self.config_id, self.config, self.signal = cid, {}, signal

    def label(self):
        return 'Stub'

    def evaluate(self, now, quote, candles, point, state):
        s, self.signal = self.signal, None
        return s


def signal(sl=99.0):
    return dict(side='BUY', initial_sl=sl, initial_tp=None, signal_time=T0, signal_reason='stub',
                trigger_price=100.0, timeframe='M5')


class FakeMarket:
    """Read-only market stand-in: scripted quotes and ticks per symbol, counts tick fetches."""

    def __init__(self, ticks=None, fail=()):
        self.rows, self.fail, self.calls, self.quotes = ticks or {}, set(fail), [], {}

    def resolve_symbol(self, base):
        return base

    def quote(self, symbol, now=None):
        return self.quotes[symbol]

    def is_fresh(self, q):
        return True

    def candles(self, *a, **k):
        return []

    def ticks(self, symbol, start, end):
        self.calls.append((symbol, start, end))
        if symbol in self.fail:
            raise ValueError(f'No ticks for {symbol}')
        return [x for x in self.rows.get(symbol, []) if start < x[0] <= end]


class NoTickMarket(FakeMarket):
    ticks = None


class EngineTicks(unittest.TestCase):
    def setUp(self):
        self.engine, _ = new_engine(self)

    def agent(self, cid='c1', symbol='XAUUSD', status='RUNNING', sig=None, open_pos=None):
        la = self.engine.register(StubAgent(cid, sig), symbol, status)
        if open_pos is not None:
            open_pos.update(agent_id=la.id, symbol=symbol)
            la.open_positions.append(open_pos)
        return la

    def test_one_fetch_per_symbol_per_cycle(self):
        for c in ('c1', 'c2', 'c3'):
            self.agent(c, open_pos=pos(last=T0))
        m = FakeMarket({'XAUUSD': [(T0 + 5, 100.2, 100.3)]})
        m.quotes['XAUUSD'] = q(100.2, 100.3, T0 + 15)
        self.engine.run(m, now=T0 + 15)
        self.assertEqual(len(m.calls), 1)

    def test_no_fetch_without_open_positions(self):
        self.agent()
        m = FakeMarket()
        m.quotes['XAUUSD'] = q(100.2, 100.3, T0 + 15)
        self.engine.run(m, now=T0 + 15)
        self.assertEqual(m.calls, [])

    def test_stop_between_cycles_closes_live_test_trade(self):
        la = self.agent(open_pos=pos(last=T0, exit_check='tick'))
        m = FakeMarket({'XAUUSD': [(T0 + 5, 98.9, 99.0), (T0 + 10, 100.4, 100.5)]})
        m.quotes['XAUUSD'] = q(100.5, 100.6, T0 + 15)
        self.engine.run(m, now=T0 + 15)
        self.assertEqual(la.open_positions, [])
        t = self.engine.trades(la.id)[0]
        self.assertEqual((t['exit_time'], t['exit_price'], t['exit_check']), (T0 + 5, 99.0, 'tick'))

    def test_new_position_ignores_ticks_before_entry(self):
        la = self.agent(sig=signal())
        m = FakeMarket({'XAUUSD': [(T0 - 5, 98.0, 98.1)]})
        m.quotes['XAUUSD'] = q(100.0, 100.1, T0)
        self.engine.run(m, now=T0)
        self.assertEqual(len(la.open_positions), 1)
        m.quotes['XAUUSD'] = q(100.2, 100.3, T0 + 15)
        self.engine.run(m, now=T0 + 15)
        self.assertEqual(len(la.open_positions), 1)

    def test_new_trade_tagged_tick(self):
        la = self.agent(sig=signal())
        m = FakeMarket()
        m.quotes['XAUUSD'] = q(100.0, 100.1, T0)
        self.engine.run(m, now=T0)
        self.assertEqual(la.open_positions[0]['exit_check'], 'tick')

    def test_market_without_ticks_leaves_trade_untagged(self):
        la = self.agent(sig=signal())
        m = NoTickMarket()
        m.quotes['XAUUSD'] = q(100.0, 100.1, T0)
        self.engine.run(m, now=T0)
        self.assertNotIn('exit_check', la.open_positions[0])

    def test_failed_fetch_falls_back_and_tags_sample(self):
        gold = self.agent('c1', 'XAUUSD', open_pos=pos(last=T0, exit_check='tick'))
        eur = self.agent('c2', 'EURUSD', open_pos=pos(last=T0, exit_check='tick'))
        m = FakeMarket({'XAUUSD': [(T0 + 5, 98.0, 98.1)], 'EURUSD': [(T0 + 5, 100.2, 100.3)]}, fail={'XAUUSD'})
        m.quotes.update(XAUUSD=q(100.2, 100.3, T0 + 15), EURUSD=q(100.2, 100.3, T0 + 15, 'EURUSD'))
        self.engine.run(m, now=T0 + 15)
        self.assertEqual(len(gold.open_positions), 1)                 # the dip was never seen: quote decides
        self.assertEqual(gold.open_positions[0]['exit_check'], 'sample')
        self.assertEqual(eur.open_positions[0]['exit_check'], 'tick')

    def test_sample_trade_never_fetches_ticks_again(self):
        la = self.agent(open_pos=pos(last=T0, exit_check='sample'))
        m = FakeMarket({'XAUUSD': [(T0 + 5, 98.0, 98.1)]})
        m.quotes['XAUUSD'] = q(100.2, 100.3, T0 + 15)
        self.engine.run(m, now=T0 + 15)
        self.assertEqual(m.calls, [])
        self.assertEqual(len(la.open_positions), 1)                   # the dip was never seen: quote decides

    def test_gap_over_cap_tags_sample(self):
        la = self.agent(open_pos=pos(last=T0 - 1200, exit_check='tick'))
        m = FakeMarket()
        m.quotes['XAUUSD'] = q(100.2, 100.3, T0)
        self.engine.run(m, now=T0)
        self.assertEqual(m.calls, [])
        self.assertEqual(la.open_positions[0]['exit_check'], 'sample')

    def test_old_untagged_position_stays_untagged(self):
        la = self.agent(open_pos=pos(last=T0))
        m = FakeMarket()
        m.quotes['XAUUSD'] = q(100.2, 100.3, T0 + 15)
        self.engine.run(m, now=T0 + 15)
        self.assertNotIn('exit_check', la.open_positions[0])

    def test_report_has_tick_checked_subset(self):
        la = self.agent()
        for i, tag in enumerate(('tick', 'tick', None, 'sample')):
            t = dict(pos(last=T0), trade_id=f't{i}', agent_id=la.id, status='CLOSED', exit_time=T0 + i, pnl_r=1.0)
            if tag:
                t['exit_check'] = tag
            self.engine._save_position(t)
        row = next(a for a in self.engine.report(now=T0 + 60)['agents'] if a['id'] == la.id)
        self.assertEqual(row['stats']['total_trades'], 4)
        self.assertEqual(row['stats_tick']['total_trades'], 2)

    def test_report_date_range_limits_stats_and_trades(self):
        la = self.agent()
        for i in range(4):
            self.engine._save_position(dict(pos(last=T0), trade_id=f'd{i}', agent_id=la.id, status='CLOSED',
                                            exit_time=T0 + i * 100, pnl_r=1.0))
        rep = self.engine.report(now=T0 + 999, since=T0 + 100, until=T0 + 300)
        row = next(a for a in rep['agents'] if a['id'] == la.id)
        self.assertEqual(row['stats']['total_trades'], 2)            # 100 and 200; 300 is excluded
        self.assertEqual(len(rep['recent_trades']), 2)

    def test_history_returns_every_trade_in_the_range(self):
        la = self.agent()
        for i in range(1005):
            self.engine._save_position(dict(pos(last=T0), trade_id=f'h{i}', agent_id=la.id, status='CLOSED',
                                            exit_time=T0 + i, pnl_r=1.0, config_snapshot={'big': 1}))
        rows = self.engine.history(since=T0 + 1, until=T0 + 1004)
        self.assertEqual(len(rows), 1003)                            # not cut at 1,000; `until` is excluded
        self.assertEqual((rows[0]['trade_id'], rows[-1]['trade_id']), ('h1003', 'h1'))   # newest first
        self.assertEqual(rows[0]['agent_id'], la.id)
        self.assertNotIn('config_snapshot', rows[0])
        self.assertEqual(len(self.engine.history()), 1005)

    def test_rollover_does_not_count_toward_catch_up_cap(self):
        before = datetime(2026, 12, 9, 21, 59, 50, tzinfo=timezone.utc).timestamp()
        reopen = datetime(2026, 12, 9, 23, 5, 10, tzinfo=timezone.utc).timestamp()
        la = self.agent(open_pos=pos(last=before, exit_check='tick'))
        m = FakeMarket({'XAUUSD': [(reopen, 98.5, 98.6), (reopen + 3, 100.2, 100.3)]})
        m.quotes['XAUUSD'] = q(100.2, 100.3, reopen + 5)
        self.engine.run(m, now=reopen + 5)
        self.assertEqual(la.open_positions, [])
        t = self.engine.trades(la.id)[0]
        self.assertEqual((t['exit_price'], t['gap_fill'], t['exit_check']), (98.5, 'MARKET_PAUSE', 'tick'))

    def test_tick_arriving_after_the_cycle_is_still_walked(self):
        la = self.agent(open_pos=pos(last=T0, exit_check='tick'))
        m = FakeMarket({'XAUUSD': [(T0 + 5, 100.2, 100.3)]})
        m.quotes['XAUUSD'] = q(100.2, 100.3, T0 + 5)
        self.engine.run(m, now=T0 + 15)
        self.assertEqual(len(la.open_positions), 1)
        m.rows['XAUUSD'].append((T0 + 14, 98.9, 99.0))     # stamped before cycle 1, delivered after it
        m.rows['XAUUSD'].append((T0 + 20, 100.2, 100.3))
        m.quotes['XAUUSD'] = q(100.2, 100.3, T0 + 20)
        self.engine.run(m, now=T0 + 30)
        self.assertEqual(la.open_positions, [])
        self.assertEqual(self.engine.trades(la.id)[0]['exit_time'], T0 + 14)

    def test_paused_agent_positions_also_tick_checked(self):
        la = self.agent(status='PAUSED', open_pos=pos(last=T0, exit_check='tick'))
        m = FakeMarket({'XAUUSD': [(T0 + 5, 98.9, 99.0)]})
        m.quotes['XAUUSD'] = q(100.5, 100.6, T0 + 15)
        self.engine.run(m, now=T0 + 15)
        self.assertEqual(la.open_positions, [])


if __name__ == '__main__':
    unittest.main()
