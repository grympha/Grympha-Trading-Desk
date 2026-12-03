"""Launcher login window (stdlib tkinter): account number + password from the Admin-issued licence, a
forced password change on first login, and a lock after repeated wrong passwords. See licence.py."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk

import licence

MAX_TRIES = 5
LOCK_SECONDS = 15 * 60


class Lockout:
    """Wrong-password counter for this launcher session (5 tries, then 15 minutes locked)."""
    def __init__(self, clock=time.time):
        self.clock, self.fails, self.until = clock, 0, 0.0

    def check(self):
        left = self.until - self.clock()
        if left > 0:
            raise licence.LicenceError(f'Too many wrong passwords. Try again in {int(left // 60) + 1} min.')

    def failed(self):
        self.fails += 1
        if self.fails >= MAX_TRIES:
            self.until, self.fails = self.clock() + LOCK_SECONDS, 0

    def passed(self):
        self.fails = 0


def attempt(acct, password, lockout: Lockout, root=licence.ROOT):
    """One login try: the licence payload, or LicenceError (counted when it is a wrong password)."""
    lockout.check()
    try:
        payload = licence.login(acct, password, root)
    except licence.LicenceError as exc:
        if 'password' in str(exc).lower() or 'account number has no licence' in str(exc):
            lockout.failed()
        raise
    lockout.passed()
    return payload


def finish(payload, keep: bool, root=licence.ROOT, protect=None):
    """After a good login: store (keep) or delete the remembered login. Returns the payload with
    `remembered` True/False and `remember_note` when Windows refused to store it."""
    out = dict(payload, remembered=False)
    try:
        if keep:
            licence.remember(payload, root, protect=protect)
            out['remembered'] = True
        else:
            licence.forget(root)
    except Exception as exc:
        out['remember_note'] = f'Could not remember the login on this PC: {exc}'
    return out


def ask(parent, lockout: Lockout, root=licence.ROOT):
    """Modal login (and first-login password change). Returns the licence payload or None if cancelled."""
    win = tk.Toplevel(parent)
    win.title('Grympha login')
    win.resizable(False, False)
    win.transient(parent)
    win.grab_set()
    result = {}
    acct, pw, new1, new2 = tk.StringVar(), tk.StringVar(), tk.StringVar(), tk.StringVar()
    msg = tk.StringVar(value='Log in with your MT5 account number and the password from Admin.')
    body = ttk.Frame(win, padding=16)
    body.pack(fill='both')
    ttk.Label(body, text='Grympha Trading Desk', font=('Segoe UI', 13, 'bold')).grid(row=0, column=0, columnspan=2, sticky='w')
    ttk.Label(body, textvariable=msg, wraplength=360, foreground='#5b6b7d').grid(row=1, column=0, columnspan=2, sticky='w', pady=(4, 10))
    ttk.Label(body, text='Account number').grid(row=2, column=0, sticky='w')
    e_acct = ttk.Entry(body, textvariable=acct, width=24)
    e_acct.grid(row=2, column=1, pady=3)
    ttk.Label(body, text='Password').grid(row=3, column=0, sticky='w')
    ttk.Entry(body, textvariable=pw, show='•', width=24).grid(row=3, column=1, pady=3)
    change = ttk.Frame(body)
    ttk.Label(change, text='New password').grid(row=0, column=0, sticky='w')
    ttk.Entry(change, textvariable=new1, show='•', width=24).grid(row=0, column=1, pady=3)
    ttk.Label(change, text='Repeat new password').grid(row=1, column=0, sticky='w')
    ttk.Entry(change, textvariable=new2, show='•', width=24).grid(row=1, column=1, pady=3)
    keep = tk.BooleanVar(value=False)
    ttk.Checkbutton(body, text='Remember me on this PC (auto-start after a restart)',
                    variable=keep).grid(row=6, column=0, columnspan=2, sticky='w', pady=(10, 0))
    buttons = ttk.Frame(body)
    buttons.grid(row=7, column=0, columnspan=2, sticky='e', pady=(12, 0))

    def done(payload):
        result['payload'] = finish(payload, keep.get(), root)
        win.destroy()

    def submit(_e=None):
        try:
            if change.winfo_ismapped():
                if new1.get() != new2.get():
                    raise licence.LicenceError('The new passwords do not match')
                licence.change_password(acct.get(), pw.get(), new1.get(), root)
                done(licence.login(acct.get(), new1.get(), root))
                return
            payload = attempt(acct.get(), pw.get(), lockout, root)
            if payload.get('must_change'):
                change.grid(row=4, column=0, columnspan=2, sticky='w', pady=(8, 0))
                msg.set('First login: choose your own password (at least 8 characters, letters and numbers).')
                return
            done(payload)
        except licence.LicenceError as exc:
            msg.set(str(exc))

    ttk.Button(buttons, text='Cancel', command=win.destroy).pack(side='right', padx=4)
    ttk.Button(buttons, text='Log in', command=submit).pack(side='right')
    win.bind('<Return>', submit)
    e_acct.focus_set()
    parent.wait_window(win)
    return result.get('payload')
