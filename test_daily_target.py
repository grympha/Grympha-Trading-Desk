"""Daily profit target: once today's bot P/L (closed today + open) reaches the target, every bot position
is closed, pending entries are cancelled and no new entry opens until MT5 server midnight. Fake MT5 only."""
import json
import unittest
from types import SimpleNamespace as N

import daily_target as dt
import test_demo_execution as demo_tests
from test_weekend_close import Broker, Executor as WeekendExecutor, server
from trade_controls import validate

MON_10, MON_23, TUE_00 = server(2026, 12, 14, 10), server(2026, 12, 14, 23, 59), server(2026, 12, 15, 0, 0)
MAGIC = 816002   # Confluence


def deal(ticket, profit, t, magic=MAGIC, commission=0.):
    return N(ticket=ticket, order=1, position_id=ticket, symbol='AUDUSD', magic=magic, entry=1, profit=profit,
             commission=commission, swap=0., fee=0., reason=3, price=1.1, time=t)


class Setting(unittest.TestCase):
    def test_target_is_off_by_default_and_validated(self):
        self.assertEqual(validate({})['daily_target'], 0)
        self.assertEqual(validate({'daily_target': 100})['daily_target'], 100.0)
        for bad in (-1, 'x', True, float('inf')):
            with self.assertRaises(ValueError):
                validate({'daily_target': bad})


    def test_daily_loss_is_off_by_default_and_validated(self):
        self.assertEqual(validate({})['daily_loss'], 0)
        self.assertEqual(validate({'daily_loss': 50})['daily_loss'], 50.0)
        for bad in (-1, 'x', True, float('inf')):
            with self.assertRaises(ValueError):
                validate({'daily_loss': bad})


    def test_breakeven_lock_is_on_by_default_and_validated(self):
        self.assertIs(validate({})['daily_target_breakeven'], True)
        self.assertIs(validate({'daily_target_breakeven': False})['daily_target_breakeven'], False)
        with self.assertRaises(ValueError):
            validate({'daily_target_breakeven': 1})

    def test_auto_increase_is_off_by_default_and_validated(self):
        self.assertEqual((validate({})['daily_target_step'], validate({})['daily_target_steps']), (0, 0))
        v = validate({'daily_target_step': 10, 'daily_target_steps': 5.0})
        self.assertEqual((v['daily_target_step'], v['daily_target_steps']), (10.0, 5))
        for bad in ({'daily_target_step': -1}, {'daily_target_step': True}, {'daily_target_steps': 2.5},
                    {'daily_target_steps': 101}, {'daily_target_steps': -1}):
            with self.assertRaises(ValueError):
                validate(bad)


class DayResult(unittest.TestCase):
    def test_closed_today_plus_open_bot_positions_only(self):
        m = demo_tests.FakeMT5()
        m.deals = [deal(1, 25., MON_10, commission=-1.),               # today: +24
                   deal(2, 50., MON_10 - 11 * 3600),                   # yesterday (Sunday 23:00): not counted
                   deal(3, 40., MON_10, magic=0),                      # manual trade / balance: not counted
                   N(ticket=4, magic=MAGIC, profit=9.)]                # no time: skipped
        m.positions = [N(magic=MAGIC, profit=30., swap=-.5), N(magic=816004, profit=20., swap=0.),
                       N(magic=123, profit=500., swap=0.)]             # a manual position is ignored
        self.assertEqual(dt.day_result(m, {}, MON_10), (24.0, 49.5))

    def test_bot_trade_closed_by_phone_is_counted(self):
        def leg(ticket, pid, entry, profit, t, magic):
            return N(**{**deal(ticket, profit, t, magic=magic).__dict__, 'position_id': pid, 'entry': entry})
        m = demo_tests.FakeMT5()
        m.deals = [leg(1, 50, 0, 0., MON_10 - 3600, MAGIC), leg(2, 50, 1, -30.4, MON_10, 0),       # phone close: magic 0
                   leg(3, 51, 0, 0., MON_10 - 20 * 86400, MAGIC), leg(4, 51, 1, 9., MON_10, 0),    # opened weeks ago
                   leg(5, 60, 0, 0., MON_10 - 3600, 0), leg(6, 60, 1, 500., MON_10, 0),            # the user's own trade
                   leg(7, 77, 0, 0., MON_10 - 3600, 816004), leg(8, 77, 1, 80., MON_10, 0),        # B6, closed by phone
                   leg(9, 0, 0, 0., MON_10 - 3600, MAGIC), leg(10, 0, 0, 1000., MON_10, 0)]        # deposit: no position
        asked = []
        real = m.history_deals_get
        m.history_deals_get = lambda a, b, **k: asked.append((a, b)) or real(a, b, **k)
        realised, _ = dt.day_result(m, {}, MON_10, skip={77})
        self.assertAlmostEqual(realised, -21.4)
        self.assertLessEqual(asked[0][0].timestamp(), MON_10 - 45 * 86400)       # far enough back to see the opening deal

    def test_b6_positions_are_left_out(self):
        m = demo_tests.FakeMT5()
        m.deals = [deal(1, 25., MON_10), N(**{**deal(2, 60., MON_10).__dict__, 'position_id': 77})]   # 77 = a B6 trade
        m.positions = [N(magic=MAGIC, identifier=5, profit=30., swap=0.), N(magic=816004, identifier=77, profit=50., swap=0.)]
        self.assertEqual(dt.day_result(m, {}, MON_10, skip={77}), (25.0, 30.0))

    def test_floating_of_trades_opened_before_today_is_not_counted(self):
        m = demo_tests.FakeMT5()
        m.positions = [N(magic=MAGIC, profit=128., swap=0., time=MON_10 - 11 * 3600),   # opened yesterday
                       N(magic=MAGIC, profit=7., swap=0., time=MON_10 - 3600)]          # opened today
        self.assertEqual(dt.day_result(m, {}, MON_10), (0.0, 7.0))

    def test_day_resets_at_server_midnight(self):
        self.assertEqual(dt.day_window(MON_23)[0], dt.day_window(MON_10)[0])
        self.assertEqual(dt.day_window(TUE_00)[0], dt.day_window(MON_10)[0] + 86400)


class Executor(unittest.TestCase):
    setUp = demo_tests.Demo.setUp
    tearDown = demo_tests.Demo.tearDown
    result = demo_tests.Demo.result
    submit = demo_tests.Demo.submit
    latest = demo_tests.Demo.latest
    executor = WeekendExecutor.executor
    run_at = WeekendExecutor.run_at
    open_position = WeekendExecutor.open_position

    def set_target(self, usd):
        with self.store.connect() as db:                                # change only the target
            cur = json.loads(db.execute("SELECT value FROM meta WHERE key='trade_controls'").fetchone()['value'])
            db.execute("INSERT OR REPLACE INTO meta VALUES ('trade_controls',?)", (json.dumps({**cur, 'daily_target': usd}),))

    def state(self):
        with self.store.connect() as db:
            return json.loads(db.execute("SELECT value FROM meta WHERE key=?", (dt.STATE_KEY,)).fetchone()['value'])

    def test_target_reached_closes_open_trades(self):
        self.set_target(100)
        ex = self.open_position(MON_10)                                  # open position floating +4.56
        self.mt5.deals.append(deal(9, 96., MON_10))                      # closed earlier today: +96
        with self.run_at(MON_10):
            ex.refresh()
        close = self.mt5.sent[-1]
        self.assertEqual((close['action'], close['position']), (1, 701))
        self.assertIn('daily target', close['comment'])
        self.assertEqual(self.latest()['daily_target_close']['status'], 'ACCEPTED')
        s = self.state()
        self.assertTrue(s['hit'])
        self.assertAlmostEqual(s['hit_total'], 96 + 4.56 - .02, places=6)   # fake entry deal has no time
        with self.run_at(MON_10 + 15):
            ex.refresh()                                                 # never sent twice
        self.assertEqual(sum(1 for r in self.mt5.sent if r.get('position') == 701), 1)

    def test_b6_guide_trade_stays_open_when_target_is_hit(self):
        self.set_target(100)
        ex = self.open_position(MON_10)
        with self.store.connect() as db:                                 # the open trade belongs to a B6 Guide agent
            for key, payload in db.execute('SELECT key,payload FROM demo_orders').fetchall():
                db.execute('UPDATE demo_orders SET payload=? WHERE key=?',
                           (json.dumps({**json.loads(payload), 'agent_id': 'B6_GUIDE|AUDUSD|x'}), key))
        self.mt5.deals.append(deal(9, 120., MON_10))                     # other trades alone reach the target
        with self.run_at(MON_10):
            ex.refresh()
        self.assertTrue(self.state()['hit'])
        self.assertFalse(any(r.get('position') == 701 for r in self.mt5.sent))   # not closed
        self.assertNotIn('daily_target_close', self.latest())

    def test_b6_profit_does_not_count_towards_the_target(self):
        self.set_target(100)
        ex = self.open_position(MON_10)                                  # floating +4.56, B6 Guide trade
        with self.store.connect() as db:
            for key, payload in db.execute('SELECT key,payload FROM demo_orders').fetchall():
                db.execute('UPDATE demo_orders SET payload=? WHERE key=?',
                           (json.dumps({**json.loads(payload), 'agent_id': 'B6_GUIDE|AUDUSD|x'}), key))
        self.mt5.deals.append(deal(9, 96., MON_10))                      # 96 + B6's 4.56 would reach 100
        with self.run_at(MON_10):
            ex.refresh()
        self.assertFalse(self.state()['hit'])
        self.assertEqual(self.state()['total'], 96.0)

    def set_loss(self, usd):
        with self.store.connect() as db:
            cur = json.loads(db.execute("SELECT value FROM meta WHERE key='trade_controls'").fetchone()['value'])
            db.execute("INSERT OR REPLACE INTO meta VALUES ('trade_controls',?)", (json.dumps({**cur, 'daily_loss': usd}),))

    def test_daily_loss_reached_closes_open_trades(self):
        self.set_loss(50)
        ex = self.open_position(MON_10)                                  # open position floating +4.56
        self.mt5.deals.append(deal(9, -60., MON_10))                     # lost 60 earlier today
        with self.run_at(MON_10):
            ex.refresh()
        close = self.mt5.sent[-1]
        self.assertEqual((close['action'], close['position']), (1, 701))
        self.assertIn('daily loss', close['comment'])
        s = self.state()
        self.assertTrue(s['hit']);self.assertEqual(s['reason'], 'loss')
        self.assertIn('Daily loss limit reached', dt.describe(s))   # same hit flag as the target: entries stop

    def test_loss_under_the_limit_keeps_trading(self):
        self.set_loss(50)
        ex = self.open_position(MON_10)
        self.mt5.deals.append(deal(9, -40., MON_10))                     # -40 + 4.56: above -50
        with self.run_at(MON_10):
            ex.refresh()
        self.assertFalse(self.state()['hit'])

    def test_under_target_keeps_trading(self):
        self.set_target(100)
        ex = self.open_position(MON_10)
        self.mt5.deals.append(deal(9, 90., MON_10))
        with self.run_at(MON_10):
            ex.refresh()
        self.assertFalse(any(r.get('position') for r in self.mt5.sent))
        self.assertFalse(self.state()['hit'])

    def test_off_when_zero(self):
        ex = self.open_position(MON_10)
        self.mt5.deals.append(deal(9, 5000., MON_10))
        with self.run_at(MON_10):
            ex.refresh()
        self.assertFalse(any(r.get('position') for r in self.mt5.sent))

    def test_new_server_day_trades_again(self):
        self.set_target(100)
        ex = self.executor(MON_10)
        self.mt5.deals = [deal(9, 150., MON_10)]
        with self.run_at(MON_10):
            ex.refresh()
        self.assertTrue(self.state()['hit'])
        self.mt5.clock = TUE_00
        with self.run_at(TUE_00):
            ex.refresh()
            self.submit(ex, self.result(key='c'))
        self.assertFalse(self.state()['hit'])
        self.assertEqual(self.mt5.sent[-1]['action'], 1)                 # Tuesday's entry is sent

    def test_no_hit_in_the_first_15_minutes_after_server_midnight(self):
        self.set_target(100)
        ex = self.executor(TUE_00)
        self.mt5.clock = TUE_00
        self.mt5.deals = [deal(9, 150., TUE_00 + 30)]
        with self.run_at(TUE_00 + 60):                                  # rollover spreads: no target close yet
            ex.refresh()
        self.assertFalse(self.state()['hit'])
        self.mt5.clock = TUE_00 + 15 * 60
        with self.run_at(TUE_00 + 15 * 60):
            ex.refresh()
        self.assertTrue(self.state()['hit'])

    def test_hit_stays_for_the_day_after_the_close(self):
        self.set_target(100)
        ex = self.executor(MON_10)
        self.mt5.deals = [deal(9, 150., MON_10)]
        with self.run_at(MON_10):
            ex.refresh()
        self.mt5.deals = [deal(9, 150., MON_10), deal(10, -80., MON_10 + 30)]   # later loss today: still stopped
        with self.run_at(MON_10 + 60):
            ex.refresh()
            self.submit(ex, self.result(key='d'))
        self.assertEqual(self.latest()['status'], 'SKIPPED_DAILY_TARGET')

    def set_steps(self, usd, times):
        with self.store.connect() as db:
            cur = json.loads(db.execute("SELECT value FROM meta WHERE key='trade_controls'").fetchone()['value'])
            db.execute("INSERT OR REPLACE INTO meta VALUES ('trade_controls',?)",
                       (json.dumps({**cur, 'daily_target_step': usd, 'daily_target_steps': times}),))

    def test_auto_increase_resumes_with_a_higher_target_then_stops_after_the_last_step(self):
        self.set_target(100)
        self.set_steps(10, 2)
        ex = self.executor(MON_10)
        self.mt5.deals = [deal(9, 150., MON_10)]
        with self.run_at(MON_10):
            ex.refresh()                                                 # 150 >= 100: stop and close
        self.assertTrue(self.state()['hit'])
        self.assertIn('next target 160', dt.describe(self.state()))
        with self.run_at(MON_10 + 15):
            ex.refresh()                                                 # nothing open any more: resume
        s = self.state()
        self.assertFalse(s['hit'])
        self.assertEqual((s['goal'], s['steps_done']), (160.0, 1))
        self.mt5.clock = MON_10 + 30                                     # fresh quote for the entry
        with self.run_at(MON_10 + 30):
            self.submit(ex, self.result(key='e'))
        self.assertEqual(self.mt5.sent[-1]['action'], 1)                 # trading again
        self.mt5.positions = []                                          # that trade closed: +12, 162 >= 160
        self.mt5.deals = [deal(9, 150., MON_10), deal(10, 12., MON_10 + 40)]
        with self.run_at(MON_10 + 45):
            ex.refresh()
        self.assertTrue(self.state()['hit'])
        with self.run_at(MON_10 + 60):
            ex.refresh()
        self.assertEqual((self.state()['goal'], self.state()['steps_done']), (170.0, 2))
        self.mt5.deals.append(deal(11, 15., MON_10 + 70))                # 177 >= 170: last step reached
        with self.run_at(MON_10 + 75):
            ex.refresh()
        with self.run_at(MON_10 + 90):
            ex.refresh()                                                 # no more increases: stopped for the day
        s = self.state()
        self.assertTrue(s['hit'])
        self.assertEqual(s['steps_done'], 2)
        self.assertIn('until MT5 server midnight', dt.describe(s))

    def climb(self, ex, totals, t=MON_10):
        """Book each day total as closed P/L and refresh twice (hit, then resume). Returns the next time."""
        for i, tot in enumerate(totals):
            self.mt5.deals = [deal(9, tot, t)]
            with self.run_at(t + 1):
                ex.refresh()
            with self.run_at(t + 2):
                ex.refresh()
            t += 10
        return t

    def test_after_a_loss_the_target_steps_back_to_the_ladder_level_above_the_day(self):
        self.set_target(150)
        self.set_steps(10, 5)
        ex = self.executor(MON_10)
        t = self.climb(ex, [150., 160., 170.])                           # reached 150, 160 and 170
        self.assertEqual(self.state()['goal'], 180.0)
        self.mt5.deals = [deal(9, 145., t)]                              # lost 25: day 145
        with self.run_at(t + 1):
            ex.refresh()
        self.assertEqual(self.state()['goal'], 150.0)                    # win back to 150 first
        self.assertFalse(self.state()['hit'])
        self.mt5.deals = [deal(9, 151., t)]                              # 151: target 150 reached again
        with self.run_at(t + 2):
            ex.refresh()
        self.assertTrue(self.state()['hit'])
        with self.run_at(t + 3):
            ex.refresh()
        self.assertEqual(self.state()['goal'], 160.0)                    # then the increases carry on
        self.mt5.deals = [deal(9, 155., t)]                              # (another day) 155: next is 160
        with self.run_at(t + 4):
            ex.refresh()
        self.assertEqual(self.state()['goal'], 160.0)

    def test_an_open_trade_dip_does_not_step_the_target_back(self):
        self.set_target(150)
        self.set_steps(10, 5)
        ex = self.executor(MON_10)
        t = self.climb(ex, [150.])                                       # reached 150: next 160
        self.mt5.positions = [N(ticket=7, identifier=7, magic=MAGIC, profit=-15., swap=0., time=t)]
        with self.run_at(t + 1):
            ex.refresh()                                                 # day 135, but only while open
        self.assertEqual(self.state()['goal'], 160.0)
        self.mt5.positions = [N(ticket=7, identifier=7, magic=MAGIC, profit=3., swap=0., time=t)]
        with self.run_at(t + 2):
            ex.refresh()                                                 # 153: no close at 150
        self.assertFalse(self.state()['hit'])
        self.mt5.positions = []
        self.mt5.deals = [deal(9, 150., MON_10), deal(10, -15., t + 3)]  # the dip closed: balance 135
        with self.run_at(t + 4):
            ex.refresh()
        self.assertEqual(self.state()['goal'], 150.0)

    def test_the_top_of_the_ladder_stops_the_day(self):
        self.set_target(150)
        self.set_steps(10, 2)                                            # 150, 160, 170: then stop
        ex = self.executor(MON_10)
        self.climb(ex, [150., 160., 171.])
        s = self.state()
        self.assertTrue(s['hit'])
        self.assertIn('until MT5 server midnight', dt.describe(s))

    def test_auto_increase_waits_until_the_trades_are_closed(self):
        self.set_target(100)
        self.set_steps(10, 5)
        ex = self.open_position(MON_10)                                  # stays open in the fake broker
        self.mt5.deals.append(deal(9, 120., MON_10))
        with self.run_at(MON_10):
            ex.refresh()
        self.mt5.positions = [N(ticket=702, identifier=702, symbol='AUDUSD', magic=MAGIC, comment='x', profit=1.,
                                swap=0., price_open=1.1, price_current=1.1, volume=.01, sl=1.09, tp=1.2)]
        with self.run_at(MON_10 + 15):
            ex.refresh()
        self.assertTrue(self.state()['hit'])                            # a bot trade still open: no resume yet
        self.mt5.positions = []
        with self.run_at(MON_10 + 30):
            ex.refresh()
        self.assertFalse(self.state()['hit'])

    def test_after_the_target_the_loss_limit_moves_to_breakeven(self):
        self.set_target(150)
        self.set_loss(250)
        self.set_steps(10, 5)
        ex = self.executor(MON_10)
        self.mt5.deals = [deal(9, 150., MON_10)]
        with self.run_at(MON_10):
            ex.refresh()                                                 # 150: target, close
        with self.run_at(MON_10 + 15):
            ex.refresh()                                                 # resumed, next target 160
        self.assertFalse(self.state()['hit'])
        self.mt5.deals = [deal(9, 150., MON_10), deal(10, -100., MON_10 + 20)]   # 50: still in profit
        with self.run_at(MON_10 + 30):
            ex.refresh()
        self.assertFalse(self.state()['hit'])
        self.mt5.deals.append(deal(11, -50., MON_10 + 40))               # back to 0: breakeven, stop (not -250)
        with self.run_at(MON_10 + 45):
            ex.refresh()
        with self.run_at(MON_10 + 60):
            ex.refresh()
        s = self.state()
        self.assertTrue(s['hit'])
        self.assertEqual(s['reason'], 'loss')
        self.assertIn('breakeven', dt.describe(s))

    def test_breakeven_lock_can_be_turned_off(self):
        self.set_target(150)
        self.set_loss(250)
        self.set_steps(10, 5)
        with self.store.connect() as db:
            cur = json.loads(db.execute("SELECT value FROM meta WHERE key='trade_controls'").fetchone()['value'])
            db.execute("INSERT OR REPLACE INTO meta VALUES ('trade_controls',?)",
                       (json.dumps({**cur, 'daily_target_breakeven': False}),))
        ex = self.executor(MON_10)
        self.mt5.deals = [deal(9, 150., MON_10)]
        with self.run_at(MON_10):
            ex.refresh()
        with self.run_at(MON_10 + 15):
            ex.refresh()                                                 # resumed
        self.mt5.deals.append(deal(10, -160., MON_10 + 20))              # -10: below breakeven, above -250
        with self.run_at(MON_10 + 30):
            ex.refresh()
        self.assertFalse(self.state()['hit'])
        self.mt5.deals.append(deal(11, -240., MON_10 + 40))              # -250: the normal loss limit
        with self.run_at(MON_10 + 45):
            ex.refresh()
        self.assertTrue(self.state()['hit'])

    def test_loss_limit_never_resumes(self):
        self.set_loss(50)
        self.set_steps(10, 5)
        ex = self.executor(MON_10)
        self.mt5.deals = [deal(9, -60., MON_10)]
        with self.run_at(MON_10):
            ex.refresh()
        with self.run_at(MON_10 + 15):
            ex.refresh()
        self.assertTrue(self.state()['hit'])

    def test_raising_the_target_rearms(self):
        self.set_target(100)
        ex = self.executor(MON_10)
        self.mt5.deals = [deal(9, 150., MON_10)]
        with self.run_at(MON_10):
            ex.refresh()
        self.set_target(200)
        with self.run_at(MON_10 + 60):
            ex.refresh()
        self.assertFalse(self.state()['hit'])

    def test_pending_entry_is_cancelled(self):
        self.set_target(100)
        ex = self.executor(MON_10)
        with self.run_at(MON_10):
            self.submit(ex, self.result('BBMA', 'p'))                    # BUY STOP pending
        self.assertEqual(self.mt5.sent[0]['action'], 5)
        self.mt5.deals.append(deal(9, 120., MON_10))
        with self.run_at(MON_10 + 15):
            ex.refresh()
        self.assertEqual(self.mt5.sent[-1]['action'], 8)
        self.assertEqual(self.latest()['status'], 'CANCELLED')
        self.assertIn('Daily target', self.latest()['note'])


if __name__ == '__main__':
    unittest.main()
