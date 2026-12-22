"""MT5 connection watch: reconnect after a lost terminal link and say so on Telegram.

Each bot cycle `check()` asks the terminal whether it is connected to the broker. After `grace` seconds
down it sends ONE alert, then retries mt5.shutdown() + mt5.initialize() with growing waits (30 s .. 5 min);
when the link is back it sends ONE "back" alert. Never places, changes or closes an order.
"""
from __future__ import annotations
import logging
import time


class Link:
    def __init__(self, mt5, init_kwargs=None, alert=None, grace=120, max_wait=300):
        self.mt5, self.kw, self.alert = mt5, dict(init_kwargs or {}), alert or (lambda text: None)
        self.grace, self.max_wait = grace, max_wait
        self.down_since = None
        self.alerted = False
        self.tries = 0
        self.next_try = 0.0

    def connected(self) -> bool:
        try:
            info = self.mt5.terminal_info()
            return bool(info is not None and getattr(info, 'connected', False) and self.mt5.account_info() is not None)
        except Exception:
            return False

    def check(self, now: float | None = None) -> bool:
        """True when MT5 is connected now. Alerts / reconnects as described above."""
        now = time.time() if now is None else now
        if self.connected():
            if self.alerted:
                self.alert(f'\u2705 MT5 connection is back (down {int((now - self.down_since) // 60)} min). '
                           'The bot resumes normally.')
            self.down_since, self.alerted, self.tries, self.next_try = None, False, 0, 0.0
            return True
        if self.down_since is None:
            self.down_since = now
        if now - self.down_since < self.grace:
            return False
        if not self.alerted:
            self.alert('\u26A0 MT5 lost its broker connection (over 2 min). No new orders, trailing or live-agent '
                       'copies until it is back; broker SL/TP still protect open trades. The bot is reconnecting.')
            self.alerted = True
        if now >= self.next_try:
            self.tries += 1
            self.next_try = now + min(self.max_wait, 30 * 2 ** (self.tries - 1))
            try:
                self.mt5.shutdown()
                ok = self.mt5.initialize(**self.kw)
                logging.warning('MT5 reconnect attempt %d: %s', self.tries, 'ok' if ok else self.mt5.last_error())
            except Exception as exc:
                logging.warning('MT5 reconnect attempt %d failed: %s', self.tries, exc)
            if self.connected():
                return self.check(now)
        return False
