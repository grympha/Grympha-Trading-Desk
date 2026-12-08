import json
import tempfile
import unittest
from pathlib import Path

import bot_desk
from dashboard_store import Store


class BotDeskTest(unittest.TestCase):
    def setUp(self):
        bot_desk._cache.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'd.sqlite3')
        with self.store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS demo_orders (key TEXT PRIMARY KEY, account_hash TEXT, setup_key TEXT, '
                       'strategy TEXT, symbol TEXT, created REAL, updated REAL, status TEXT, payload TEXT)')

    def tearDown(self):
        self.tmp.cleanup()

    def _order(self, key, status, payload, updated):
        with self.store.connect() as db:
            db.execute('INSERT INTO demo_orders VALUES (?,?,?,?,?,?,?,?,?)',
                       (key, 'a', key, 'CONFLUENCE', 'XAUUSD', updated, updated, status, json.dumps(payload)))

    def test_empty_desk_still_builds(self):
        d = bot_desk.build(self.store, now=1000.0)
        self.assertEqual(d['log'], [])
        self.assertEqual(d['orders']['open'], 0)
        self.assertIn('risk', d)

    def test_orders_become_trader_risk_and_gate_steps(self):
        self._order('o1', 'CLOSED', dict(tag='Conf #1', side='BUY', volume=0.01, submitted_epoch=100,
                                         exit_epoch=200, realised=-3.5), 200)
        self._order('o2', 'BLOCKED_NEWS', dict(tag='Conf #2', created=300), 300)
        self._order('o3', 'BLOCKED', dict(tag='Conf #3', created=400), 400)
        self._order('o4', 'OPEN', dict(tag='Conf #4', side='SELL', volume=0.02, submitted_epoch=500), 500)
        d = bot_desk.build(self.store, now=1000.0)
        self.assertEqual(d['orders']['open'], 1)
        self.assertEqual([e['who'] for e in d['log']], ['trader', 'gate', 'risk', 'trader', 'trader'])
        self.assertIn('news pause', d['log'][2]['text'])
        self.assertIn('-3.50 USD', d['log'][3]['text'])
        self.assertIn('USD · Conf', d['log'][3]['text'])          # whose trade closed, without the #id
        self.assertEqual(d['last_action']['trader'], 500)

    def test_close_time_moves_from_mt5_clock_to_real_time(self):
        self._order('o1', 'CLOSED', dict(side='BUY', volume=0.01, submitted_epoch=10000,
                                         exit_epoch=17200, realised=1.0), 100)
        d = bot_desk.build(self.store, now=20000.0, mt5_offset=2)
        self.assertEqual([e['t'] for e in d['log']], [10000, 10000])  # closed at once, MT5 wall time 2 h ahead

    def test_only_the_current_account_counts(self):
        self._order('old', 'OPEN', dict(side='BUY', volume=0.01, submitted_epoch=50), 50)
        with self.store.connect() as db:
            db.execute("UPDATE demo_orders SET account_hash='old' WHERE key='old'")
            db.execute("INSERT OR REPLACE INTO meta VALUES ('demo_scope', ?)", (json.dumps('a'),))
        self._order('new', 'OPEN', dict(side='SELL', volume=0.02, submitted_epoch=60), 60)
        d = bot_desk.build(self.store, now=1000.0)
        self.assertEqual(d['orders']['open'], 1)
        self.assertEqual(len(d['log']), 1)

    def test_build_is_cached_briefly(self):
        first = bot_desk.build(self.store, now=1000.0)
        self._order('o9', 'OPEN', dict(side='BUY', volume=0.01, submitted_epoch=900), 900)
        self.assertIs(bot_desk.build(self.store, now=1005.0), first)
        self.assertEqual(bot_desk.build(self.store, now=1000.0 + bot_desk.CACHE_SECONDS + 1)['orders']['open'], 1)

    def test_states_are_honest(self):
        now = 100000.0
        out = dict(scout=dict(ok=True, at=now - 3 * 3600, note=''),
                   scanner=dict(running=10, feed=0), grader=None, gate=dict(mode='shadow'),
                   quant=dict(at=now - 40 * 3600, job='FAILED'), review=dict(total=5, at=now - 60),
                   orders=dict(open=8), risk=dict(max_positions=8))
        last = dict(grader=now - 5 * 60, trader=now - 3 * 3600, risk=now - 10 * 60)
        s = bot_desk._states(out, last, now)
        self.assertEqual(s['scout']['state'], 'alert')
        self.assertIn('3 h old', s['scout']['why'])
        self.assertEqual(s['scanner']['state'], 'alert')
        self.assertEqual(s['grader']['state'], 'working')
        self.assertEqual(s['gate']['state'], 'idle')
        self.assertEqual(s['trader']['state'], 'working')                 # trades open
        self.assertEqual(s['risk']['state'], 'alert')                     # all 8 slots in use
        self.assertIn('8 of 8', s['risk']['why'])
        self.assertEqual(s['reviewer']['state'], 'working')
        self.assertEqual(s['quant']['state'], 'alert')
        quiet = bot_desk._states(dict(scout=dict(ok=True, at=now - 600, note=''), scanner=dict(running=10, feed=10),
                                      quant=dict(at=now - 40 * 3600, job='DONE'), orders=dict(open=0),
                                      risk=dict(max_positions=8), review=dict(total=5, at=now - 7200)), {}, now)
        self.assertEqual(quiet['scout']['state'], 'working')
        self.assertEqual(quiet['scanner']['state'], 'working')
        for bot in ('grader', 'gate', 'trader', 'risk', 'reviewer', 'quant'):
            self.assertEqual(quiet[bot]['state'], 'idle', bot)

    def test_log_folds_low_grades(self):
        feed = [dict(t=900 - i, label='Agent', symbol='XAUUSD', side='BUY', grade=g)
                for i, g in enumerate(['C', 'A', 'X', 'C', 'B'])]
        log = bot_desk._grade_steps(feed, now=1000.0)
        texts = [e['text'] for e in log]
        self.assertEqual(sum('grade A' in t for t in texts), 1)
        self.assertEqual(sum('grade B' in t for t in texts), 1)
        self.assertFalse(any('grade C' in t or 'grade X' in t for t in texts))
        self.assertIn('3 setups graded C or X in the last hour', texts)

    def test_today_scoreboard(self):
        off, day = 2, 86400 * 20                       # MT5 wall clock 2 h ahead; day 20 starts at `day` (MT5 wall)
        now = day - off * 3600 + 10 * 3600             # 10:00 MT5
        risk = lambda usd: dict(estimated_loss=usd)
        self._order('w', 'CLOSED', dict(agent_label='Alpha', realised=10.0, exit_epoch=day + 3600, risk=risk(5.0)), now - 100)
        self._order('l', 'CLOSED', dict(agent_label='Beta', realised=-4.0, exit_epoch=day + 7200, risk=risk(4.0)), now - 90)
        self._order('y', 'CLOSED', dict(agent_label='Old', realised=-50.0, exit_epoch=day - 60, risk=risk(5.0)), now - 80)
        self._order('o', 'OPEN', dict(agent_label='Gamma', profit=3.5, risk=risk(15.6)), now - 70)
        t = bot_desk.build(self.store, now=now, mt5_offset=off)['today']
        self.assertEqual((t['closed'], t['wins'], t['losses']), (2, 1, 1))
        self.assertAlmostEqual(t['net_usd'], 6.0)
        self.assertAlmostEqual(t['net_r'], 1.0)                      # +2R and -1R
        self.assertEqual((t['best']['name'], t['worst']['name']), ('Alpha', 'Beta'))
        self.assertEqual(t['open'], 1)
        self.assertAlmostEqual(t['open_risk_usd'], 15.6)
        self.assertAlmostEqual(t['floating_usd'], 3.5)

    def test_history_and_recap(self):
        now = 86400 * 20 + 12 * 3600
        for i in range(12):
            self._order(f'n{i}', 'BLOCKED_NEWS', dict(tag='Conf', created=now - 600 - i), now - 600 - i)
        d = bot_desk.build(self.store, now=now)
        self.assertEqual(len(d['history']['risk']), 10)
        self.assertEqual(d['history']['risk'][0]['t'], now - 600)       # newest first
        self.assertIn('Stopped 12 entries', d['recap']['risk'])
        self.assertIn('No trades closed', d['recap']['trader'])

    def test_day_strip_and_hourly_activity(self):
        day0 = 86400 * 20                              # 00:00 MT5 with offset 0
        now = day0 + 9 * 3600 + 600                    # 09:10
        self._order('w', 'CLOSED', dict(side='BUY', volume=0.01, submitted_epoch=day0 + 2 * 3600,
                                        exit_epoch=day0 + 3 * 3600, realised=4.0), now - 100)
        self._order('l', 'CLOSED', dict(side='BUY', volume=0.01, submitted_epoch=day0 + 3 * 3600,
                                        exit_epoch=day0 + 8 * 3600 + 60, realised=-2.0), now - 90)
        self._order('n', 'BLOCKED_NEWS', dict(created=day0 + 5 * 3600), now - 80)
        d = bot_desk.build(self.store, now=now)
        self.assertEqual(sorted((e['h'], e['kind']) for e in d['day']), [(3.0, 'win'), (round(8 + 1 / 60, 4), 'loss')])
        self.assertEqual([e.get('usd') for e in d['day']], [4.0, -2.0])   # the Trader screen draws today's P&L line
        self.assertEqual(len(d['activity']['trader']), 24)
        self.assertEqual([h for h, on in enumerate(d['activity']['trader']) if on], [2, 3, 8])
        self.assertEqual([h for h, on in enumerate(d['activity']['risk']) if on], [5])
        self.assertNotIn('scout', d['activity'])        # no hourly record for Scout: the card says so instead

    def test_read_only_module(self):
        src = Path(bot_desk.__file__).read_text(encoding='utf-8')
        for word in ('INSERT', 'UPDATE ', 'DELETE', 'order_send', 'agent_execution.save'):
            self.assertNotIn(word, src)


if __name__ == '__main__':
    unittest.main()
