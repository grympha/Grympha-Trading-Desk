"""Save changes / Renew / Reset password keep or replace the right parts of a licence, and the licence
travels encrypted through a git remote (a local bare repo here) to the User PC's launcher."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import licence as L
import licence_sync as S

NOW = 1_800_000_000


def git(cwd, *args):
    subprocess.run(['git', *args], cwd=str(cwd), check=True, capture_output=True)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.admin, self.user, self.remote = base / 'admin_pc', base / 'user_pc', base / 'remote.git'
        self.admin.mkdir()
        self.user.mkdir()
        L.init_admin(self.admin)
        shutil.copy(self.admin / 'licence_public_key.txt', self.user / 'licence_public_key.txt')

    def issue(self, **kw):
        args = dict(acct=12345678, name='Ali', password='Temp1234', agents=['A|XAUUSD|1'], now=NOW, root=self.admin)
        return L.issue(**{**args, **kw})

    def hand_over(self, lic):
        (self.user / f"grympha_licence_{lic['acct']}.json").write_text(json.dumps(lic), encoding='utf-8')


class KeepAndReset(Base):
    def test_save_keeps_id_password_and_sync(self):
        first = self.issue()
        saved = self.issue(password=None, keep=True, agents=['A|XAUUSD|1', 'B|BTCUSD|2'], expires=first['expires'], now=NOW + 60)
        for k in ('licence_id', 'pw', 'sync', 'expires', 'must_change'):
            self.assertEqual(saved[k], first[k], k)
        self.assertGreater(saved['issued'], first['issued'])
        self.assertEqual(saved['agents'], ['A|XAUUSD|1', 'B|BTCUSD|2'])

    def test_own_password_still_works_after_save(self):
        first = self.issue()
        self.hand_over(first)
        L.change_password(12345678, 'Temp1234', 'MyPass2026', root=self.user, now=NOW)
        self.hand_over(self.issue(password=None, keep=True, expires=first['expires'], now=NOW + 60))
        self.assertFalse(L.login(12345678, 'MyPass2026', root=self.user, now=NOW + 120)['must_change'])

    def test_reset_password_gives_new_id_same_sync(self):
        first = self.issue()
        reset = self.issue(password='Fresh5678', keep=True, now=NOW + 60)
        self.assertNotEqual(reset['licence_id'], first['licence_id'])
        self.assertEqual(reset['sync'], first['sync'])
        self.assertTrue(reset['must_change'])

    def test_keep_needs_an_earlier_licence(self):
        with self.assertRaises(L.LicenceError):
            self.issue(password=None, keep=True)


class Sealing(unittest.TestCase):
    def test_roundtrip_and_tamper(self):
        key = 'ab' * 32
        text = S.seal({'acct': 1, 'x': 'y'}, key)
        self.assertNotIn('acct', text)
        self.assertEqual(S.unseal(text, key), {'acct': 1, 'x': 'y'})
        box = json.loads(text)
        box['ct'] = ('0' if box['ct'][0] != '0' else '1') + box['ct'][1:]
        with self.assertRaises(L.LicenceError):
            S.unseal(json.dumps(box), key)
        with self.assertRaises(L.LicenceError):
            S.unseal(text, 'cd' * 32)
        self.assertNotEqual(S.file_name(key), S.file_name('cd' * 32))


@unittest.skipUnless(shutil.which('git'), 'git not installed')
class OverGit(Base):
    def setUp(self):
        super().setUp()
        git(self.remote.parent, 'init', '--bare', '-q', str(self.remote))
        for pc in (self.admin, self.user):
            git(pc, 'init', '-q')
            git(pc, 'remote', 'add', 'origin', str(self.remote))

    def test_admin_save_reaches_the_user_pc(self):
        first = self.issue()
        self.hand_over(first)                                   # the one file handed over
        self.assertEqual(S.pull(self.user, now=NOW)['state'], 'current')     # nothing published yet
        self.assertTrue(S.publish(self.admin, first)['ok'])
        self.assertEqual(S.pull(self.user, now=NOW)['state'], 'current')     # same licence
        saved = self.issue(password=None, keep=True, agents=['B|BTCUSD|2'], strategies=['BBMA'],
                           expires=first['expires'], now=NOW + 60)
        self.assertTrue(S.publish(self.admin, saved)['ok'])
        other = self.issue(acct=87654321, name='Bob')           # a second user's file on the same branch
        self.assertTrue(S.publish(self.admin, other)['ok'])
        out = S.pull(self.user, now=NOW + 120)
        self.assertEqual(out['state'], 'updated', out)
        a = L.access(self.user, now=NOW + 120)
        self.assertEqual((a['acct'], a['agents'], a['strategies']), (12345678, ['B|BTCUSD|2'], ['BBMA']))
        self.assertEqual(S.pull(self.user, now=NOW + 120)['state'], 'current')

    def test_expired_licence_is_renewed_over_git(self):
        first = self.issue(days=1)
        self.hand_over(first)
        later = NOW + 3 * 86400
        self.assertEqual(L.access(self.user, now=later)['role'], 'none')
        renewed = self.issue(password=None, keep=True, expires=later + 30 * 86400, now=later)
        self.assertTrue(S.publish(self.admin, renewed)['ok'])
        self.assertEqual(S.pull(self.user, now=later)['state'], 'updated')
        self.assertEqual(L.access(self.user, now=later)['role'], 'user')

    def test_branch_files_reveal_nothing(self):
        lic = self.issue()
        S.publish(self.admin, lic)
        listing = subprocess.run(['git', 'ls-tree', '-r', 'licences'], cwd=str(self.remote), capture_output=True, text=True).stdout
        self.assertNotIn('12345678', listing)
        blob = subprocess.run(['git', 'show', f'licences:{S.file_name(lic["sync"])}'], cwd=str(self.remote), capture_output=True, text=True).stdout
        self.assertNotIn('12345678', blob)
        self.assertNotIn('Ali', blob)
        author = subprocess.run(['git', 'log', '-1', '--format=%an <%ae>', 'licences'], cwd=str(self.remote), capture_output=True, text=True).stdout
        self.assertIn('grympha.invalid', author)

    def test_old_file_without_sync_key(self):
        lic = self.issue()
        legacy = {k: v for k, v in lic.items() if k not in ('sync', 'sig')}
        import ed25519
        secret = bytes.fromhex(json.loads((self.admin / 'admin' / 'signing_key.json').read_text())['secret'])
        self.hand_over(dict(legacy, sig=ed25519.sign(secret, L.canonical(legacy)).hex()))
        self.assertEqual(S.pull(self.user, now=NOW)['state'], 'no_sync')


if __name__ == '__main__':
    unittest.main()
