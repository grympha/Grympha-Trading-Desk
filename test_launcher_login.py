"""Launcher login: wrong-password lockout and the login attempt (the window itself is plain tkinter)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import launcher_login as ll
import licence as L


class Lockout(unittest.TestCase):
    def test_five_wrong_tries_lock_for_15_minutes(self):
        t = [1000.0]
        lock = ll.Lockout(clock=lambda: t[0])
        for _ in range(4):
            lock.failed()
        lock.check()                                   # 4 wrong: still allowed
        lock.failed()
        with self.assertRaises(L.LicenceError):
            lock.check()
        t[0] += 15 * 60 + 1
        lock.check()                                   # unlocked again

    def test_attempt_counts_wrong_passwords_only(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        admin, user = Path(tmp.name) / 'a', Path(tmp.name) / 'u'
        admin.mkdir()
        user.mkdir()
        L.init_admin(admin)
        shutil.copy(admin / 'licence_public_key.txt', user / 'licence_public_key.txt')
        lic = L.issue(111, 'Ali', 'Temp1234', root=admin)
        (user / 'grympha_licence_111.json').write_text(json.dumps(lic), encoding='utf-8')
        lock = ll.Lockout()
        with self.assertRaises(L.LicenceError):
            ll.attempt(111, 'Wrong999', lock, root=user)
        self.assertEqual(lock.fails, 1)
        self.assertEqual(ll.attempt('111', 'Temp1234', lock, root=user)['acct'], 111)
        self.assertEqual(lock.fails, 0)


if __name__ == '__main__':
    unittest.main()
