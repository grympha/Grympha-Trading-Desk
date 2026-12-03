"""'Remember me on this PC': a DPAPI-encrypted token lets the launcher start the bot after a PC restart without
the password. It must stop working after a password change, an Admin reset, another account or expiry."""
import os
import unittest

import launcher_login
import licence as L
from test_licence import Base, NOW

FAKE = dict(protect=lambda d: b'X' + d[::-1], unprotect=lambda d: d[1:][::-1])   # stands in for DPAPI


class Remember(Base):
    def setUp(self):
        super().setUp()
        self.issue()
        L.change_password(12345678, 'Temp1234', 'Mine5678', root=self.user, now=NOW)
        self.payload = L.login(12345678, 'Mine5678', root=self.user, now=NOW)

    def kept(self, now=NOW):
        return L.remembered(self.user, now=now, unprotect=FAKE['unprotect'])

    def test_nothing_remembered_by_default(self):
        self.assertIsNone(self.kept())

    def test_remembered_login_works_without_password(self):
        L.remember(self.payload, self.user, protect=FAKE['protect'])
        self.assertEqual(self.kept()['acct'], 12345678)
        self.assertNotIn(b'Mine5678', (self.user / L.REMEMBER_FILE.name).read_bytes())

    def test_forget_and_untick_remove_it(self):
        L.remember(self.payload, self.user, protect=FAKE['protect'])
        L.forget(self.user)
        self.assertIsNone(self.kept())
        L.remember(self.payload, self.user, protect=FAKE['protect'])
        out = launcher_login.finish(self.payload, False, self.user)
        self.assertFalse(out['remembered'])
        self.assertIsNone(self.kept())

    def test_finish_tick_remembers(self):
        out = launcher_login.finish(self.payload, True, self.user, protect=FAKE['protect'])
        self.assertTrue(out['remembered'])
        self.assertIsNotNone(self.kept())

    def test_password_change_ends_it(self):
        L.remember(self.payload, self.user, protect=FAKE['protect'])
        L.change_password(12345678, 'Mine5678', 'Other999x', root=self.user, now=NOW)
        self.assertIsNone(self.kept())

    def test_admin_reset_ends_it_but_save_changes_keeps_it(self):
        L.remember(self.payload, self.user, protect=FAKE['protect'])
        self.issue(password=None, keep=True, tabs=['overview'], now=NOW + 10)          # Save changes
        self.assertIsNotNone(self.kept())
        self.issue(password='Reset123', keep=True, now=NOW + 20)                        # Reset password
        self.assertIsNone(self.kept())

    def test_expired_licence_ends_it(self):
        L.remember(self.payload, self.user, protect=FAKE['protect'])
        self.assertIsNone(self.kept(now=NOW + 400 * 86400))

    def test_tampered_or_foreign_token_rejected(self):
        L.remember(dict(self.payload, acct=999), self.user, protect=FAKE['protect'])
        self.assertIsNone(self.kept())
        (self.user / L.REMEMBER_FILE.name).write_bytes(b'garbage')
        self.assertIsNone(self.kept())

    def test_temporary_password_never_remembered(self):
        self.issue(password='Reset123', keep=True, now=NOW + 20)
        p = L.login(12345678, 'Reset123', root=self.user, now=NOW + 30)
        L.remember(p, self.user, protect=FAKE['protect'])
        self.assertIsNone(self.kept(now=NOW + 30))                       # first-login change still due

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI')
    def test_real_dpapi_round_trip(self):
        L.remember(self.payload, self.user)
        self.assertEqual(L.remembered(self.user, now=NOW)['acct'], 12345678)


if __name__ == '__main__':
    unittest.main()
