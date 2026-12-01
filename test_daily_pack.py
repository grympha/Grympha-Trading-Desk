"""Daily data pack for outside AI agents: content, money hiding, schedule, and read-only guard."""
import json
import re
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

import daily_pack as dp
from dashboard_store import Store

NOW = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc).timestamp()      # 08:00 MYT


class Pack(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = Store(self.dir / 'db.sqlite3')
        from demo_execution import DemoExecutor   # noqa: F401  (creates the demo_orders schema on import paths)
        with self.store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS demo_orders (key TEXT PRIMARY KEY, account_hash TEXT, setup_key TEXT, '
                       'strategy TEXT, symbol TEXT, created REAL, updated REAL, status TEXT, payload TEXT)')
            meta = {'demo_scope': 'acct', 'mt5_account': {'account_type': 'REAL', 'currency': 'USD', 'equity': 3000.0,
                                                          'balance': 3100.0, 'server': 'SecretServer'},
                    'agent_execution': {'IFVG|XAUUSD|c': {'label': 'IFVG', 'symbol': 'XAUUSD', 'ledger': 'AGENT:abc'}},
                    'trade_controls': {'risk_enabled': False, 'max_positions': 8, 'pair_lots': {'XAUUSD': 0.04}}}
            for k, v in meta.items():
                db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (k, json.dumps(v)))
            rows = [  # key, strategy, symbol, status, closed (UTC), realised, risk $, risk %, side
                ('a', 'CONFLUENCE', 'XAUUSD', 'CLOSED', NOW - 3600, -60.0, 60.0, 2.0, 'SELL'),
                ('b', 'CONFLUENCE', 'XAUUSD', 'CLOSED', NOW - 7200, 90.0, 60.0, 2.0, 'SELL'),
                ('c', 'AGENT:abc', 'XAUUSD', 'CLOSED', NOW - 3 * 86400, -8.0, 8.0, 0.25, 'BUY'),
                ('d', 'BBMA', 'XAGUSD', 'OPEN', None, None, 40.0, 1.3, 'BUY'),
                ('e', 'CONFLUENCE', 'XAUUSD', 'OPEN', None, None, 30.0, 1.0, 'BUY'),
                ('x', 'BBMA', 'XAUUSD', 'CLOSED', NOW - 3600, 50.0, 10.0, 0.3, 'BUY')]
            for key, strat, sym, status, closed, realised, risk, pct, side in rows:
                p = dict(side=side, risk=dict(estimated_loss=risk, risk_percent=pct), close_reason=4)
                if closed:
                    p.update(realised=realised, exit_epoch=closed + 7200)                  # ledger exit = server time
                acct = 'other' if key == 'x' else 'acct'
                db.execute('INSERT INTO demo_orders VALUES (?,?,?,?,?,?,?,?,?)',
                           (key, acct, key, strat, sym, NOW - 86400 * 2, closed or NOW, status, json.dumps(p)))
        self.cfg = {'tick_timestamp_offset_hours': 2}

    def test_trades_risk_and_totals(self):
        p = dp.build(self.store, self.cfg, NOW)
        self.assertEqual(p['totals']['last_24h']['trades'], 2)                    # other account's trade excluded
        self.assertEqual(p['totals']['since_start']['trades'], 3)
        self.assertEqual(p['totals']['last_24h']['net_r'], 0.5)                     # -1R + 1.5R
        self.assertEqual(p['totals']['last_24h']['usd'], 30.0)
        names = {r['strategy'] for r in p['performance']}
        self.assertIn('Agent · IFVG', names)                                         # ledger -> promoted label
        self.assertEqual(len(p['open_positions']), 2)
        self.assertTrue(any(r['strategy'] == 'CONFLUENCE' and r['flag'] for r in p['risk']['per_strategy_pair']))
        self.assertEqual(p['risk']['same_direction_clusters'][0]['symbols'], ['XAGUSD', 'XAUUSD'])
        self.assertEqual(p['trades_last_24h'][0]['exit'], 'stop loss')
        json.dumps(p, allow_nan=False)
        md = dp.render_md(p)
        self.assertIn('Totals', md)
        self.assertIn('⚠', md)

    def test_money_can_be_hidden_and_secrets_never_appear(self):
        p = dp.build(self.store, dict(self.cfg, daily_pack={'hide_money': True}), NOW)
        text = json.dumps(p) + dp.render_md(p)
        self.assertNotIn('"usd"', text)
        self.assertNotIn('3000', text)
        shown = json.dumps(dp.build(self.store, self.cfg, NOW))
        self.assertNotIn('SecretServer', shown)                                      # server name never copied

    def test_written_once_a_day_after_the_hour(self):
        out = self.dir / 'pack'
        early = datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc).timestamp()      # 05:00 MYT
        self.assertIsNone(dp.maybe_write(self.store, self.cfg, early, out))
        paths = dp.maybe_write(self.store, self.cfg, NOW, out)
        self.assertTrue(paths and paths[0].name == '2026-12-02.json' and (out / 'latest.md').exists())
        self.assertIsNone(dp.maybe_write(self.store, self.cfg, NOW + 3600, out))  # already written today
        self.assertIsNone(dp.maybe_write(self.store, dict(self.cfg, daily_pack={'enabled': False}), NOW + 86400, out))

    def test_experiments_file_is_valid(self):
        items = json.loads(dp.EXPERIMENTS.read_text(encoding='utf-8'))
        for e in items:
            self.assertTrue({'name', 'start', 'review', 'change', 'success'} <= set(e))
            datetime.fromisoformat(e['start']); datetime.fromisoformat(e['review'])


class ReadOnly(unittest.TestCase):
    def test_no_order_mt5_or_settings_calls(self):
        src = Path(dp.__file__).read_text(encoding='utf-8')
        for token in ('order_send', 'order_check', 'MetaTrader5', 'mt5.', 'demo_execution', 'save_', 'meta VALUES',
                      'UPDATE ', 'INSERT', 'DELETE'):
            self.assertNotIn(token, src, token)
        for module in ('agent_execution', 'trade_management', 'risk_check', 'strategy_execution'):   # never imported
            self.assertFalse(re.search(rf'^\s*(import|from)\s+{module}\b', src, re.M), module)
        self.assertFalse(re.search(r'config\.json["\']?\)\.read', src.split("if __name__")[0]))


if __name__ == '__main__':
    unittest.main()
