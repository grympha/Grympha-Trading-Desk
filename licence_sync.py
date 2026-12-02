"""Licence updates over GitHub: Admin saves a User's licence, every User PC picks it up by itself.

Admin PC: `publish(root, lic)` encrypts the signed licence and pushes it to the separate `licences`
branch of the Grympha repository (git plumbing: the working folder, `main` and any local commits are
never touched or pushed). The repository is public, so each file is encrypted with the licence's own
`sync` key and named by a hash of it: nobody can tell which account a file is for or read it.
User PC: `pull(root)` (launcher start, login and every update check) fetches that branch, opens the
file for the key in the User's current licence, checks the Admin signature and the account, and saves
it as grympha_licence_<account>.json when it is newer. The first licence file is still handed over by
Admin (it carries the key); every change after that arrives through the launcher.

Encryption (stdlib only): keys from HMAC-SHA256(sync, label); keystream HMAC-SHA256(enc, nonce||counter);
encrypt-then-MAC with HMAC-SHA256(mac, nonce||ciphertext). The licence inside is still Ed25519-signed,
so even someone holding the key cannot change what it allows.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

import licence

BRANCH = 'licences'
LOCAL_REF = 'refs/grympha/licences'
FORMAT = 1
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
# a neutral identity: the public branch must not carry anyone's name or email
_IDENTITY = {'GIT_AUTHOR_NAME': 'Grympha Admin', 'GIT_AUTHOR_EMAIL': 'admin@grympha.invalid',
             'GIT_COMMITTER_NAME': 'Grympha Admin', 'GIT_COMMITTER_EMAIL': 'admin@grympha.invalid'}


# ----------------------------------------------------------------------------- sealing
def _keys(sync: str):
    key = bytes.fromhex(sync)
    if len(key) != 32:
        raise licence.LicenceError('Invalid licence sync key')
    mk = lambda label: hmac.new(key, label, hashlib.sha256).digest()
    return mk(b'grympha-licence-enc'), mk(b'grympha-licence-mac'), mk(b'grympha-licence-name').hex()[:32]


def file_name(sync: str) -> str:
    return _keys(sync)[2] + '.lic'


def _stream(enc: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < n:
        out += hmac.new(enc, nonce + counter.to_bytes(8, 'big'), hashlib.sha256).digest()
        counter += 1
    return bytes(out[:n])


def seal(lic: dict, sync: str) -> str:
    enc, mac, _ = _keys(sync)
    nonce = secrets.token_bytes(16)
    plain = json.dumps(lic, sort_keys=True, separators=(',', ':')).encode()
    ct = bytes(a ^ b for a, b in zip(plain, _stream(enc, nonce, len(plain))))
    tag = hmac.new(mac, nonce + ct, hashlib.sha256).hexdigest()
    return json.dumps(dict(v=FORMAT, nonce=nonce.hex(), ct=ct.hex(), mac=tag))


def unseal(text: str, sync: str) -> dict:
    enc, mac, _ = _keys(sync)
    try:
        box = json.loads(text)
        nonce, ct = bytes.fromhex(box['nonce']), bytes.fromhex(box['ct'])
        ok = box.get('v') == FORMAT and hmac.compare_digest(hmac.new(mac, nonce + ct, hashlib.sha256).hexdigest(), box['mac'])
    except (ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise licence.LicenceError('The licence update could not be opened (damaged or not for this licence)')
    return json.loads(bytes(a ^ b for a, b in zip(ct, _stream(enc, nonce, len(ct)))))


# ----------------------------------------------------------------------------- git
def _git(root, *args, input=None, env=None, timeout=60):
    try:
        return subprocess.run(['git', *args], cwd=str(root), input=input, capture_output=True, timeout=timeout,
                              creationflags=_NO_WINDOW, env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', **(env or {})})
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, b'', f'git {args[0]} timed out after {timeout}s'.encode())
    except OSError as exc:
        return subprocess.CompletedProcess(args, 127, b'', str(exc).encode())


def _text(r) -> str:
    return (r.stdout or b'').decode('utf-8', 'replace').strip()


def _err(r) -> str:
    return ((r.stderr or b'') + (r.stdout or b'')).decode('utf-8', 'replace').strip()[-300:]


def _fetch(root, timeout=30):
    """Fetch the licences branch into a private ref. True = fetched, False = no branch yet; raises on errors."""
    r = _git(root, 'fetch', '--quiet', '--no-tags', 'origin', f'+refs/heads/{BRANCH}:{LOCAL_REF}', timeout=timeout)
    if r.returncode == 0:
        return True
    if "couldn't find remote ref" in _err(r).lower():
        return False
    raise licence.LicenceError('Could not reach GitHub for licence updates: ' + (_err(r) or f'git exit {r.returncode}'))


def publish(root: Path, lic: dict) -> dict:
    """Admin: push this licence (encrypted) to the licences branch. {'ok': bool, 'message': str}."""
    sync = lic.get('sync')
    if not sync:
        return dict(ok=False, message='This licence has no sync key (issued before online updates)')
    name, text = file_name(sync), seal(lic, sync)
    last = ''
    for _ in range(2):                                         # one retry if someone pushed in between
        try:
            has_branch = _fetch(root)
        except licence.LicenceError as exc:
            return dict(ok=False, message=str(exc))
        blob = _git(root, 'hash-object', '-w', '--stdin', input=text.encode())
        if blob.returncode:
            return dict(ok=False, message='git hash-object failed: ' + _err(blob))
        with tempfile.TemporaryDirectory() as tmp:
            env = {'GIT_INDEX_FILE': str(Path(tmp) / 'index')}
            if has_branch and _git(root, 'read-tree', LOCAL_REF, env=env).returncode:
                return dict(ok=False, message='git read-tree failed')
            r = _git(root, 'update-index', '--add', '--cacheinfo', f'100644,{_text(blob)},{name}', env=env)
            if r.returncode:
                return dict(ok=False, message='git update-index failed: ' + _err(r))
            tree = _git(root, 'write-tree', env=env)
        if tree.returncode:
            return dict(ok=False, message='git write-tree failed: ' + _err(tree))
        parent = ['-p', LOCAL_REF] if has_branch else []
        commit = _git(root, 'commit-tree', _text(tree), *parent, '-m', 'Licence update', env=_IDENTITY)
        if commit.returncode:
            return dict(ok=False, message='git commit-tree failed: ' + _err(commit))
        push = _git(root, 'push', '--quiet', 'origin', f'{_text(commit)}:refs/heads/{BRANCH}', timeout=90)
        if push.returncode == 0:
            _git(root, 'update-ref', LOCAL_REF, _text(commit))
            return dict(ok=True, message='Published to GitHub: the User\'s launcher picks it up at its next check')
        last = _err(push)
    return dict(ok=False, message='Push to GitHub failed: ' + last)


def pull(root: Path = licence.ROOT, now=None) -> dict:
    """User PC: fetch this licence's update from GitHub. {'state', 'message'}; state is one of
    'updated', 'current', 'none' (no licence here), 'no_sync' (old licence file), 'error'."""
    if licence.is_admin(root):
        return dict(state='current', message='Admin PC')
    cur, path = licence.latest(root)
    if cur is None:
        return dict(state='none', message='No licence file on this PC yet')
    if not cur.get('sync'):
        return dict(state='no_sync', message='This licence file cannot update itself: ask Admin for a new file once')
    try:
        if not _fetch(root):
            return dict(state='current', message='No licence updates published')
        shown = _git(root, 'show', f'{LOCAL_REF}:{file_name(cur["sync"])}')
        if shown.returncode:
            return dict(state='current', message='Licence is up to date')
        lic = unseal(shown.stdout.decode('utf-8'), cur['sync'])
        new = licence.verify(lic, now=now, root=root, check_expiry=False)
    except (licence.LicenceError, UnicodeDecodeError, ValueError) as exc:
        return dict(state='error', message=str(exc))
    if new['acct'] != cur['acct'] or new.get('sync') != cur['sync']:
        return dict(state='error', message='Licence update is for another account: ignored')
    if new['issued'] <= cur['issued']:
        return dict(state='current', message='Licence is up to date')
    target = root / f"grympha_licence_{new['acct']}.json"
    tmp = target.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(lic, indent=1), encoding='utf-8')
    tmp.replace(target)
    return dict(state='updated', message='Licence updated by Admin: valid until '
                + time.strftime('%Y-%m-%d', time.localtime(new['expires'])) + f" · {len(new['agents'])} agent(s), "
                + (', '.join(new.get('strategies') or []) or 'no strategy'), licence=new)
