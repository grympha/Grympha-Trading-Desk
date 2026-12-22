"""Licences: Ed25519 (RFC 8032 vectors), signing, tamper / expiry checks, login, password change, access."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import ed25519
import licence as L

NOW = 1_800_000_000


class Ed25519Vectors(unittest.TestCase):
    def test_rfc8032_tests_1_and_2(self):
        sk = bytes.fromhex('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60')
        self.assertEqual(ed25519.public_key(sk).hex(), 'd75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a')
        sig = ed25519.sign(sk, b'')
        self.assertEqual(sig.hex(), 'e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b')
        self.assertTrue(ed25519.verify(ed25519.public_key(sk), b'', sig))
        sk2 = bytes.fromhex('4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb')
        self.assertEqual(ed25519.sign(sk2, b'\x72').hex(), '92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00')

    def test_tampered_message_or_signature_fails(self):
        sk = bytes(range(32))
        pub, sig = ed25519.public_key(sk), ed25519.sign(sk, b'licence')
        self.assertFalse(ed25519.verify(pub, b'licencE', sig))
        self.assertFalse(ed25519.verify(pub, b'licence', sig[:-1] + bytes([sig[-1] ^ 1])))
        self.assertFalse(ed25519.verify(pub, b'licence', b'x' * 10))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.admin = Path(tmp.name) / 'admin_pc'
        self.user = Path(tmp.name) / 'user_pc'
        self.admin.mkdir()
        self.user.mkdir()
        self.pub = L.init_admin(self.admin)
        shutil.copy(self.admin / 'licence_public_key.txt', self.user / 'licence_public_key.txt')   # shipped with the app

    def issue(self, **kw):
        args = dict(acct=12345678, name='Ali', password='Temp1234', agents=['IFVG|XAUUSD|x'],
                    agent_rules={'IFVG|XAUUSD|x': {'stop_points': 200.0}}, now=NOW, root=self.admin)
        lic = L.issue(**{**args, **kw})
        (self.user / f"grympha_licence_{lic['acct']}.json").write_text(json.dumps(lic), encoding='utf-8')
        return lic


class AdminKey(Base):
    def test_admin_detected_only_with_matching_key(self):
        self.assertTrue(L.is_admin(self.admin))
        self.assertFalse(L.is_admin(self.user))                    # public key only: a user PC
        self.assertEqual(L.access(self.admin)['role'], 'admin')
        with self.assertRaises(L.LicenceError):
            L.init_admin(self.admin)                               # never overwritten by accident

    def test_only_admin_can_issue(self):
        with self.assertRaises(L.LicenceError):
            L.issue(1, 'x', 'Temp1234', root=self.user)


class Licences(Base):
    def test_issue_verify_and_defaults(self):
        lic = self.issue()
        p = L.verify(lic, now=NOW + 10, root=self.user)
        self.assertEqual((p['acct'], p['tabs'], p['agents']), (12345678, list(L.DEFAULT_TABS), ['IFVG|XAUUSD|x']))
        self.assertEqual(p['expires'] - p['issued'], 30 * 86400)
        self.assertNotIn('Temp1234', json.dumps(lic))               # password only as a salted hash
        self.assertEqual(L.issued(self.admin)['12345678']['name'], 'Ali')

    def test_strategies_and_desk_settings_travel_signed(self):
        lic = self.issue(strategies=['CONFLUENCE', 'BBMA'], desk={'bbma_tp_mode': 'existing'})
        p = L.verify(lic, now=NOW, root=self.user)
        self.assertEqual((p['strategies'], p['desk']), (['BBMA', 'CONFLUENCE'], {'bbma_tp_mode': 'existing'}))
        self.assertEqual(L.access(self.user, now=NOW)['strategies'], ['BBMA', 'CONFLUENCE'])
        with self.assertRaises(L.LicenceError):
            L.verify({**lic, 'strategies': ['BBMA', 'CONFLUENCE', 'ORB']}, now=NOW, root=self.user)
        with self.assertRaises(L.LicenceError):
            self.issue(strategies=['NOPE'])

    def test_any_edit_breaks_the_signature(self):
        lic = self.issue()
        for change in (dict(tabs=list(L.ALL_TABS)), dict(acct=999), dict(expires=NOW * 2), dict(agents=['A|B|c'])):
            with self.assertRaises(L.LicenceError):
                L.verify({**lic, **change}, now=NOW, root=self.user)

    def test_a_licence_signed_with_another_key_is_refused(self):
        other = self.admin.parent / 'other'
        other.mkdir()
        L.init_admin(other)
        lic = L.issue(1, 'x', 'Temp1234', now=NOW, root=other)
        with self.assertRaises(L.LicenceError):
            L.verify(lic, now=NOW, root=self.user)

    def test_expiry(self):
        lic = self.issue(days=1)
        L.verify(lic, now=NOW + 3600, root=self.user)
        with self.assertRaises(L.LicenceError) as e:
            L.verify(lic, now=NOW + 86400 + 1, root=self.user)
        self.assertIn('expired', str(e.exception))

    def test_retired_research_lab_tab_is_dropped_not_refused(self):
        lic = self.issue(tabs=['overview', 'lab', 'review'])          # an older licence's tab list
        self.assertEqual(L.verify(lic, now=NOW, root=self.user)['tabs'], ['overview', 'review'])
        with self.assertRaises(L.LicenceError):
            self.issue(tabs=['lab'])                                  # nothing left: still refused

    def test_bad_inputs(self):
        for kw in (dict(acct='12a'), dict(name=''), dict(password='short1'), dict(password='lettersonly'),
                   dict(tabs=['nope']), dict(tabs=[]), dict(days=0), dict(days=400)):
            with self.assertRaises(L.LicenceError):
                self.issue(**kw)


class Login(Base):
    def test_login_then_forced_password_change(self):
        self.issue()
        p = L.login(12345678, 'Temp1234', root=self.user, now=NOW)
        self.assertTrue(p['must_change'])
        with self.assertRaises(L.LicenceError):
            L.change_password(12345678, 'Temp1234', 'Temp1234', root=self.user, now=NOW)   # must differ
        L.change_password(12345678, 'Temp1234', 'MyPass2026', root=self.user, now=NOW)
        self.assertFalse(L.login('12345678', 'MyPass2026', root=self.user, now=NOW)['must_change'])
        with self.assertRaises(L.LicenceError):
            L.login(12345678, 'Temp1234', root=self.user, now=NOW)                         # old one no longer works

    def test_wrong_account_or_password_or_no_file(self):
        with self.assertRaises(L.LicenceError) as e:
            L.login(12345678, 'Temp1234', root=self.user, now=NOW)
        self.assertIn('No licence file', str(e.exception))
        self.issue()
        for acct, pw in ((87654321, 'Temp1234'), (12345678, 'Wrong1234')):
            with self.assertRaises(L.LicenceError):
                L.login(acct, pw, root=self.user, now=NOW)

    def test_access_on_a_user_pc(self):
        self.assertEqual(L.access(self.user, now=NOW)['role'], 'none')
        self.issue()
        a = L.access(self.user, now=NOW)
        self.assertEqual((a['role'], a['acct'], a['agents']), ('user', 12345678, ['IFVG|XAUUSD|x']))
        self.assertEqual(a['agent_rules'], {'IFVG|XAUUSD|x': {'stop_points': 200.0}})
        self.assertEqual(L.access(self.user, now=NOW + 40 * 86400)['role'], 'none')      # expired


if __name__ == '__main__':
    unittest.main()
