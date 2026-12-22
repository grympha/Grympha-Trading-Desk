"""User results report: built from MT5 (read-only), uploaded encrypted to Admin's private repo, read back by Admin."""
import base64
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

import licence as L
import licence_sync
import user_report as R

DAY = 86400
SERVER_NOW = 1_800_000_000 // DAY * DAY + 12 * 3600          # noon, server clock
SYNC = 'ab' * 32


def deal(t, profit, typ=0, entry=1, ticket=None, commission=0.0, pos=0, symbol='XAUUSD', volume=0.1, magic=816002,
         comment=''):
    return NS(ticket=ticket or t, time=t, time_msc=0, type=typ, entry=entry, profit=profit,
              commission=commission, swap=0.0, fee=0.0, position_id=pos, symbol=symbol, volume=volume, magic=magic,
              comment=comment)


class FakeMT5:
    def __init__(self, deals):
        self.deals = deals

    def account_info(self):
        return NS(balance=1000.0, equity=1012.5, currency='USD', login=6171)

    def history_deals_get(self, a, b):
        return self.deals

    def positions_get(self):
        return [NS(profit=10.0, swap=2.5)]


class Build(unittest.TestCase):
    def test_today_and_week_from_trading_deals_only(self):
        mt5 = FakeMT5([
            deal(SERVER_NOW - 3600, 20.0, commission=-1.0),           # closed today
            deal(SERVER_NOW - 7200, 0.0, entry=0, commission=-1.0),    # entry today: commission counts, not a trade
            deal(SERVER_NOW - 3 * DAY, -30.0),                         # this week
            deal(SERVER_NOW - 10 * DAY, 500.0),                        # older than 7 days
            deal(SERVER_NOW - 600, 1000.0, typ=2, entry=0),            # deposit: not a trade
        ])
        r = R.build(mt5, SERVER_NOW, agents_on=4, now=1234)
        self.assertEqual((r['balance'], r['equity'], r['currency']), (1000.0, 1012.5, 'USD'))
        self.assertEqual(r['today'], 18.0)
        self.assertEqual(r['trades_today'], 1)
        self.assertEqual(r['week'], -12.0)
        self.assertEqual(r['trades_week'], 2)
        self.assertEqual((r['open_positions'], r['floating']), (1, 12.5))
        self.assertEqual((r['agents_on'], r['sent']), (4, 1234))

    def test_trade_list_one_row_per_closed_position(self):
        mt5 = FakeMT5([
            deal(SERVER_NOW - 7200, 0.0, typ=1, entry=0, pos=7, symbol='BTCUSD', volume=0.2, magic=816004,
                 comment='LT CRT #a1', commission=-0.5),                                   # SELL entry
            deal(SERVER_NOW - 3600, 12.0, typ=0, entry=1, pos=7, symbol='BTCUSD', volume=0.2, magic=816004,
                 commission=-0.5),                                                         # its close
            deal(SERVER_NOW - 600, 0.0, entry=0, pos=8),                                   # still open: no row
            deal(SERVER_NOW - 10 * DAY, 5.0, pos=9),                                       # older than 7 days
            deal(SERVER_NOW - 300, 1000.0, typ=2, entry=0),                                # deposit
        ])
        rows = R.build(mt5, SERVER_NOW)['trades']
        self.assertEqual(rows, [dict(symbol='BTCUSD', side='SELL', lots=0.2, open=SERVER_NOW - 7200,
                                     close=SERVER_NOW - 3600, pl=11.0, magic=816004, comment='LT CRT #a1')])
        self.assertEqual(R.build(mt5, SERVER_NOW)['server_now'], SERVER_NOW)

    def test_missing_mt5_data_raises(self):
        mt5 = FakeMT5(None)
        with self.assertRaises(RuntimeError):
            R.build(mt5, SERVER_NOW)


class Http:
    """A tiny stand-in for GitHub's contents API."""
    def __init__(self):
        self.files, self.calls = {}, []

    def __call__(self, method, url, token, body=None):
        self.calls.append((method, url, token))
        path = url.split('/contents/', 1)[1]
        if method == 'GET':
            if path not in self.files:
                return 404, {}
            return 200, dict(sha='s1', content=base64.b64encode(self.files[path].encode()).decode())
        self.files[path] = base64.b64decode(body['content']).decode()
        return 200, {}


class Upload(unittest.TestCase):
    def test_upload_is_encrypted_and_admin_reads_it_back(self):
        http = Http()
        target = dict(repo='me/reports', token='t0k')
        self.assertTrue(R.upload(target, SYNC, dict(balance=1.0), http=http)['ok'])
        name = licence_sync.file_name(SYNC)
        self.assertIn(name, http.files)
        self.assertNotIn('balance', http.files[name])                  # sealed, not plain
        R.upload(target, SYNC, dict(balance=2.0), http=http)               # second upload updates (sha sent)
        self.assertEqual(http.calls[-1][0], 'PUT')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            L.init_admin(root)
            L.issue(6171, 'Faridzul', 'Temp1234', days=30, root=root)
            sync = L.current(6171, root)['sync']
            R.upload(target, sync, dict(balance=3.0), http=http)
            got = R.fetch_all(target, root=root, http=http)
        self.assertEqual(got['6171']['balance'], 3.0)

    def test_no_target_means_nothing_sent(self):
        self.assertFalse(R.upload(None, SYNC, {}, http=Http())['ok'])


class LicenceCarriesTarget(unittest.TestCase):
    def test_issue_adds_admin_target_and_access_returns_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            L.init_admin(root)
            self.assertNotIn('report', L.issue(1, 'A', 'Temp1234', root=root))
            (root / 'admin' / 'report.json').write_text(json.dumps(dict(repo='me/r', token='x')), encoding='utf-8')
            self.assertEqual(L.issue(2, 'B', 'Temp1234', root=root)['report'], dict(repo='me/r', token='x'))


if __name__ == '__main__':
    unittest.main()


def row(t, side='BUY', symbol='XAUUSD', magic=816002, lots=0.1, pl=10.0, comment=''):
    return dict(symbol=symbol, side=side, lots=lots, open=t, close=t + 600, pl=pl, magic=magic, comment=comment)


class Compare(unittest.TestCase):
    def test_matches_same_trade_within_five_minutes(self):
        mine = [row(1000), row(5000, side='SELL'), row(9000, symbol='BTCUSD'), row(20000)]
        theirs = [row(1040, lots=0.3, pl=30.0), row(5000, side='BUY'), row(9500, symbol='BTCUSD')]
        c = R.compare(dict(trades=mine, server_now=30000), dict(trades=theirs, server_now=30000))
        self.assertEqual((c['same'], c['mine_only'], c['theirs_only']), (1, 3, 2))
        same = [x for x in c['rows'] if x['status'] == 'same'][0]
        self.assertEqual((same['delay'], same['mine']['lots'], same['theirs']['lots']), (40, 0.1, 0.3))
        self.assertEqual(c['lots_ratio'], 3.0)
        self.assertEqual([x['status'] for x in c['rows']][:1], ['mine_only'])         # newest first

    def test_trades_after_the_older_report_are_left_out(self):
        c = R.compare(dict(trades=[row(1000), row(9000)], server_now=10000), dict(trades=[row(1000)], server_now=9200))
        self.assertEqual((c['same'], c['mine_only'], c['theirs_only']), (1, 0, 0))   # 9000 is after their report

    def test_old_report_without_trade_list(self):
        self.assertIsNone(R.compare(dict(trades=[row(1000)], server_now=5000), dict(today=1.0)))


class AdminFiles(unittest.TestCase):
    def test_comparisons_read_own_and_user_reports(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); (root / 'admin').mkdir()
            R.save_own(dict(trades=[row(1000)], server_now=5000), root)
            (root / 'admin' / 'reports.json').write_text(json.dumps({'1': dict(trades=[row(1010)], server_now=5000),
                                                                      '2': dict(today=0.0)}), encoding='utf-8')
            c = R.comparisons(root)
            self.assertEqual(c['1']['same'], 1)
            self.assertIsNone(c['2'])
