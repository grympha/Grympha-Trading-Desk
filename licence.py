"""Grympha user licences: Admin-signed files that say who may run the bot and what they may see.

Admin PC (this desk): `python licence.py --init-admin` once creates the Ed25519 signing key in
admin/signing_key.json (gitignored, never shared) and writes its PUBLIC key to licence_public_key.txt
(committed, so every user's copy can check signatures). Admin then registers users in the dashboard's
Users tab: each gets a signed licence file grympha_licence_<account>.json and a temporary password.

User PC: the licence file sits in the Grympha folder. The launcher asks for the account number and
password; the bot only starts when the file's signature is valid, it has not expired, the password
matches and the MT5 terminal is logged in to that account number. The licence lists the dashboard tabs
and the live agents (with their exit rules) Admin chose; the dashboard server enforces them.

Contents (signed as canonical JSON): v, licence_id, acct, name, role ('user'), tabs, agents,
agent_rules, strategies (live BBMA / CONFLUENCE / ORB), desk (Admin's strategy settings, see
licence_apply.py), issued, expires, must_change, sync (the key for updates over GitHub, see
licence_sync.py), pw {salt, hash, iter} (PBKDF2-SHA256 of the temporary
password). A user's own password (after the first-login change) is stored locally in
licence_local.json as another salted hash; it only guards the local login, the signed file still
decides what the user may do.

Limits (told to the Admin): without the signing key nobody can create or alter a licence, but Grympha
is Python source, so a skilled programmer could remove the checks from their own copy.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

import ed25519

ROOT = Path(__file__).resolve().parent
ADMIN_DIR = ROOT / 'admin'
KEY_FILE = ADMIN_DIR / 'signing_key.json'
ISSUED_FILE = ADMIN_DIR / 'issued.json'
LICENCE_OUT = ADMIN_DIR / 'licences'
PUBLIC_FILE = ROOT / 'licence_public_key.txt'
LOCAL_FILE = ROOT / 'licence_local.json'
LICENCE_GLOB = 'grympha_licence*.json'

ALL_TABS = ('overview', 'positions', 'ledger', 'trades', 'history', 'review', 'livetest',
            'scout', 'quant', 'botdesk', 'monitor', 'settings', 'home')
TAB_NAMES = {'overview': 'Overview', 'positions': 'Positions', 'ledger': 'Execution Ledger',
             'trades': 'Trading History', 'history': 'Signal Journal', 'review': 'Trade Review',
             'livetest': 'Live Test', 'scout': 'Market Scout', 'quant': 'Quant Agent',
             'botdesk': 'Bot Desk', 'monitor': 'System Health', 'settings': 'Settings',
             'home': 'Home (command center)'}
RETIRED_TABS = ('lab',)   # Research Lab removed 22 Dec 2026: older licences may still list it
DEFAULT_TABS = ('overview', 'positions', 'ledger', 'trades', 'review', 'scout', 'monitor', 'settings')
DEFAULT_DAYS = 30
LIVE_STRATEGIES = ('BBMA', 'CONFLUENCE', 'ORB')
ITERATIONS = 200_000
MIN_PASSWORD = 8
VERSION = 1


class LicenceError(ValueError):
    pass


# ----------------------------------------------------------------------------- helpers
def canonical(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


def hash_password(password: str, salt: bytes | None = None, iterations: int = ITERATIONS) -> dict:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, iterations)
    return dict(salt=salt.hex(), hash=digest.hex(), iter=iterations)


def password_matches(password: str, stored: dict) -> bool:
    try:
        digest = hashlib.pbkdf2_hmac('sha256', str(password).encode(), bytes.fromhex(stored['salt']), int(stored['iter']))
        return hmac.compare_digest(digest.hex(), stored['hash'])
    except Exception:
        return False


def validate_password(password) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD or len(password) > 128:
        raise LicenceError(f'Password must be {MIN_PASSWORD} to 128 characters')
    if not (re.search(r'[A-Za-z]', password) and re.search(r'\d', password)):
        raise LicenceError('Password needs at least one letter and one number')
    return password


def account_number(value) -> int:
    try:
        acct = int(str(value).strip())
    except (TypeError, ValueError):
        raise LicenceError('Account number must be digits only') from None
    if not 1 <= acct < 10 ** 12:
        raise LicenceError('Account number out of range')
    return acct


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return default


def _write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, indent=1), encoding='utf-8')
    tmp.replace(path)


# ----------------------------------------------------------------------------- admin key
def public_key(root: Path = ROOT) -> bytes | None:
    try:
        raw = bytes.fromhex((root / PUBLIC_FILE.name).read_text(encoding='utf-8').strip())
        return raw if len(raw) == 32 else None
    except Exception:
        return None


def _secret(admin_dir: Path = ADMIN_DIR) -> bytes | None:
    value = _read_json(admin_dir / KEY_FILE.name, {}) or {}
    try:
        raw = bytes.fromhex(value.get('secret', ''))
        return raw if len(raw) == 32 else None
    except ValueError:
        return None


def is_admin(root: Path = ROOT, admin_dir: Path | None = None) -> bool:
    """True on the Admin PC: the signing key is present and matches the committed public key."""
    secret = _secret(admin_dir or root / 'admin')
    pub = public_key(root)
    return bool(secret and pub and ed25519.public_key(secret) == pub)


def init_admin(root: Path = ROOT, force: bool = False) -> str:
    """Create the signing key (Admin PC only) and write the public key file. Returns the public key hex."""
    admin_dir = root / 'admin'
    if _secret(admin_dir) and not force:
        raise LicenceError('Admin signing key already exists (licences signed with it would stop working)')
    secret = secrets.token_bytes(32)
    _write_json(admin_dir / KEY_FILE.name, dict(secret=secret.hex(), created=time.time(),
                                               note='Grympha licence signing key. Never share or commit.'))
    pub = ed25519.public_key(secret).hex()
    (root / PUBLIC_FILE.name).write_text(pub + '\n', encoding='utf-8')
    return pub


# ----------------------------------------------------------------------------- issue / verify
def current(acct, root: Path = ROOT):
    """Admin: the last licence issued to this account (signature checked, expiry ignored), else None."""
    path = root / 'admin' / LICENCE_OUT.name / f'grympha_licence_{account_number(acct)}.json'
    try:
        return verify(_read_json(path), root=root, check_expiry=False)
    except LicenceError:
        return None


def report_target(root: Path = ROOT):
    """Admin's results-report target from admin/report.json {repo, token}, else None (user_report.py)."""
    t = _read_json(root / 'admin' / 'report.json', None)
    if isinstance(t, dict) and t.get('repo') and t.get('token'):
        return dict(repo=str(t['repo']), token=str(t['token']))
    return None


def issue(acct, name, password, tabs=None, agents=None, agent_rules=None, days=DEFAULT_DAYS, now=None,
          root: Path = ROOT, save: bool = True, strategies=None, desk=None, keep: bool = False,
          expires=None) -> dict:
    """Admin only: a signed user licence. The temporary password is stored only as a salted hash.

    keep=True (Save changes / Renew): the account's existing licence id, password and sync key are kept,
    so the User's own password still works and the launcher can fetch the new file from GitHub
    (licence_sync.py). keep=True with a password = Reset password: a new temporary password and licence
    id, same sync key. `expires` (epoch) overrides `days`; Save changes passes the old expiry."""
    secret = _secret(root / 'admin')
    if not secret or not is_admin(root):
        raise LicenceError('Only the Admin PC (with the signing key) can issue licences')
    now = time.time() if now is None else now
    acct = account_number(acct)
    name = str(name or '').strip()[:80]
    if not name:
        raise LicenceError('Name is required')
    old = current(acct, root) if keep else None
    if keep and old is None:
        raise LicenceError('No licence issued to this account yet: use Create licence')
    reset = old is None or bool(password)                 # keep + a password = Reset password (same sync key)
    if reset:
        validate_password(password)
    tabs = [t for t in (DEFAULT_TABS if tabs is None else tabs) if t not in RETIRED_TABS]
    if not tabs or any(t not in ALL_TABS for t in tabs):
        raise LicenceError('Unknown tab in the tab list')
    agents = sorted(set(agents or []))
    if any(not isinstance(a, str) or not a or len(a) > 300 for a in agents):
        raise LicenceError('Invalid agent id')
    rules = {a: r for a, r in (agent_rules or {}).items() if a in agents}
    if set(strategies or []) - set(LIVE_STRATEGIES):
        raise LicenceError('Unknown live strategy')
    strategies = [s for s in LIVE_STRATEGIES if s in set(strategies or [])]
    if desk is not None and not isinstance(desk, dict):
        raise LicenceError('Invalid strategy settings')
    days = int(days)
    if not 1 <= days <= 366:
        raise LicenceError('Licence length must be 1 to 366 days')
    end = int(now + days * 86400) if expires is None else int(expires)
    if not now < end <= now + 366 * 86400:
        raise LicenceError('Licence end date must be in the next 366 days')
    issued_at = int(now)
    if old is not None and issued_at <= old['issued']:
        issued_at = old['issued'] + 1                      # always newer, so every PC takes the update
    payload = dict(v=VERSION, licence_id=secrets.token_hex(8) if reset else old['licence_id'], acct=acct, name=name,
                   role='user', tabs=[t for t in ALL_TABS if t in tabs], agents=agents, agent_rules=rules,
                   strategies=strategies, desk=desk or {},
                   issued=issued_at, expires=end, must_change=True if reset else old['must_change'],
                   pw=hash_password(password) if reset else old['pw'],
                   sync=(old or {}).get('sync') or secrets.token_hex(32))
    target = report_target(root)
    if target:
        payload['report'] = target                         # where the User's bot sends its results (user_report.py)
    lic = dict(payload, sig=ed25519.sign(secret, canonical(payload)).hex())
    if save:
        out = root / 'admin' / LICENCE_OUT.name / f'grympha_licence_{acct}.json'
        _write_json(out, lic)
        issued = _read_json(root / 'admin' / ISSUED_FILE.name, {}) or {}
        issued[str(acct)] = dict(name=name, licence_id=payload['licence_id'], tabs=payload['tabs'], agents=agents,
                                 strategies=strategies, online=True, follow_admin=(desk or {}).get('follow_admin', True) is not False,
                                 agent_rules=rules, issued=payload['issued'], expires=payload['expires'], file=out.name)
        _write_json(root / 'admin' / ISSUED_FILE.name, issued)
    return lic


def verify(lic, now=None, root: Path = ROOT, check_expiry: bool = True) -> dict:
    """The licence payload when the signature is valid and it has not expired, else LicenceError."""
    now = time.time() if now is None else now
    if not isinstance(lic, dict) or 'sig' not in lic:
        raise LicenceError('Not a Grympha licence file')
    pub = public_key(root)
    if pub is None:
        raise LicenceError('This copy has no licence public key; update Grympha')
    payload = {k: v for k, v in lic.items() if k != 'sig'}
    try:
        ok = ed25519.verify(pub, canonical(payload), bytes.fromhex(lic['sig']))
    except (ValueError, TypeError):
        ok = False
    if not ok:
        raise LicenceError('Licence signature is not valid (the file was changed or not issued by Admin)')
    if payload.get('v') != VERSION or payload.get('role') != 'user':
        raise LicenceError('Unsupported licence version')
    if check_expiry and now >= payload.get('expires', 0):
        raise LicenceError('Licence expired on ' + time.strftime('%Y-%m-%d', time.localtime(payload['expires']))
                           + '. Ask Admin for a renewed licence file.')
    return payload


def find(root: Path = ROOT, now=None):
    """(payload, path) of the newest valid licence file in the folder, else (None, reason)."""
    reason = 'No licence file found. Put the grympha_licence_<account>.json file from Admin in the Grympha folder.'
    best = None
    for path in sorted(root.glob(LICENCE_GLOB)):
        try:
            payload = verify(_read_json(path), now=now, root=root)
        except LicenceError as exc:
            reason = f'{path.name}: {exc}'
            continue
        if best is None or payload['issued'] > best[0]['issued']:
            best = (payload, path)
    return best if best else (None, reason)


def latest(root: Path = ROOT):
    """(payload, path) of the newest correctly signed licence in the folder, even if expired, else (None, None).
    licence_sync uses it to fetch a renewal for an expired licence."""
    best = (None, None)
    for path in sorted(root.glob(LICENCE_GLOB)):
        try:
            payload = verify(_read_json(path), root=root, check_expiry=False)
        except LicenceError:
            continue
        if best[0] is None or payload['issued'] > best[0]['issued']:
            best = (payload, path)
    return best


# ----------------------------------------------------------------------------- login
def _local(root: Path) -> dict:
    return _read_json(root / LOCAL_FILE.name, {}) or {}


def login(acct, password, root: Path = ROOT, now=None) -> dict:
    """Check the launcher login. Returns the payload (with `must_change`) or raises LicenceError."""
    payload, why = find(root, now)
    if payload is None:
        raise LicenceError(why)
    if account_number(acct) != payload['acct']:
        raise LicenceError('This account number has no licence on this PC')
    stored = _local(root).get(payload['licence_id']) or payload['pw']
    if not password_matches(password, stored):
        raise LicenceError('Wrong password')
    return dict(payload, must_change=payload['licence_id'] not in _local(root) and payload.get('must_change', True))


def change_password(acct, old, new, root: Path = ROOT, now=None) -> None:
    payload = login(acct, old, root, now)
    validate_password(new)
    if new == old:
        raise LicenceError('Choose a new password, different from the temporary one')
    local = _local(root)
    local[payload['licence_id']] = hash_password(new)
    _write_json(root / LOCAL_FILE.name, local)


# ----------------------------------------------------------------------------- remember me
# "Remember me on this PC": after a good login the launcher may store a token so a PC restart can start the
# bot without typing the password again. The token is encrypted with Windows DPAPI (only the same Windows
# user on the same PC can read it) and never holds the password. It names the licence_id and a fingerprint
# of the password hash in use, so a password change, an Admin password reset (new licence_id), another
# MT5 account or an expired licence all make it stop working.
REMEMBER_FILE = ROOT / 'licence_remember.bin'
_REMEMBER_TAG = b'grympha-remember-v1'


def _dpapi(data: bytes, protect: bool) -> bytes:
    if os.name != 'nt':
        raise LicenceError('Remember me needs Windows')
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src, out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    entropy = ctypes.create_string_buffer(_REMEMBER_TAG, len(_REMEMBER_TAG))
    ent = Blob(len(_REMEMBER_TAG), ctypes.cast(entropy, ctypes.POINTER(ctypes.c_char)))
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    args = (ctypes.byref(src), (ctypes.c_wchar_p('Grympha login') if protect else None), ctypes.byref(ent),
            None, None, 0x01, ctypes.byref(out))          # 0x01 = CRYPTPROTECT_UI_FORBIDDEN
    if not fn(*args):
        raise LicenceError('Windows could not read the remembered login')
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _pw_fingerprint(payload: dict, root: Path) -> str:
    stored = _local(root).get(payload['licence_id']) or payload['pw']
    return hashlib.sha256(str(stored.get('hash', '')).encode()).hexdigest()[:32]


def remember(payload: dict, root: Path = ROOT, protect=None) -> None:
    """Store the remembered login for this licence (call only after a successful login)."""
    token = dict(acct=payload['acct'], licence_id=payload['licence_id'], pw=_pw_fingerprint(payload, root))
    blob = (protect or (lambda d: _dpapi(d, True)))(canonical(token))
    tmp = root / (REMEMBER_FILE.name + '.tmp')
    tmp.write_bytes(blob)
    tmp.replace(root / REMEMBER_FILE.name)


def forget(root: Path = ROOT) -> None:
    try:
        (root / REMEMBER_FILE.name).unlink()
    except FileNotFoundError:
        pass


def remembered(root: Path = ROOT, now=None, unprotect=None) -> dict | None:
    """The licence payload when a remembered login still matches the current licence and password, else None."""
    path = root / REMEMBER_FILE.name
    if not path.exists():
        return None
    payload, _why = find(root, now)
    try:
        token = json.loads((unprotect or (lambda d: _dpapi(d, False)))(path.read_bytes()))
        ok = (payload is not None and token.get('acct') == payload['acct']
              and token.get('licence_id') == payload['licence_id']
              and payload['licence_id'] in _local(root)                     # first-login password change done
              and hmac.compare_digest(str(token.get('pw')), _pw_fingerprint(payload, root)))
    except Exception:
        ok = False
    return payload if ok else None


# ----------------------------------------------------------------------------- access
def access(root: Path = ROOT, now=None) -> dict:
    """What this PC may do: Admin (signing key present) -> everything; a valid licence -> its tabs and
    agents; neither -> role 'none' (the bot must not start)."""
    if is_admin(root):
        return dict(role='admin', tabs=list(ALL_TABS), agents=None, agent_rules=None, name='Admin')
    payload, why = find(root, now)
    if payload is None:
        return dict(role='none', reason=why, tabs=[], agents=[], agent_rules={})
    return dict(role='user', acct=payload['acct'], name=payload['name'], tabs=payload['tabs'],
                agents=payload['agents'], agent_rules=payload.get('agent_rules') or {},
                strategies=payload.get('strategies') or [], desk=payload.get('desk') or {},
                expires=payload['expires'], licence_id=payload['licence_id'], issued=payload['issued'],
                sync=payload.get('sync'), report=payload.get('report'))


def issued(root: Path = ROOT) -> dict:
    return _read_json(root / 'admin' / ISSUED_FILE.name, {}) or {}


def mark_published(acct, result: dict, root: Path = ROOT, now=None) -> None:
    """Admin: remember whether the last licence for this account reached GitHub (Users tab shows it)."""
    reg = issued(root)
    if str(acct) in reg:
        reg[str(acct)].update(published=bool(result.get('ok')), publish_message=str(result.get('message', ''))[:300],
                              published_at=int(time.time() if now is None else now))
        _write_json(root / 'admin' / ISSUED_FILE.name, reg)


if __name__ == '__main__':
    if '--init-admin' in sys.argv:
        try:
            print('Admin signing key created. Public key:', init_admin(force='--force' in sys.argv))
            print('Commit licence_public_key.txt so user copies can check licences. Keep the admin folder private.')
        except LicenceError as exc:
            raise SystemExit(str(exc))
    else:
        print(json.dumps(access(), indent=1, default=str))
