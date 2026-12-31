"""Gold Lab v2 lanes 6 and 7, XAUUSD paper agents (28 Dec 2026). Both ride the H4 trend (EMA50 vs EMA200) and share
the entry, trail and cooldown code of live_test_h1_donchian.

XAU_H4_WEEKLY_BRK   H4 close beyond the 30 candles before it, H4 ADX14 >= 18. Stop 2 ATR, trail 3.5 ATR from +1R,
                    out after 48 H4 candles, 8 hours off after any exit. Any hour.
                    2017-2026 M1 replay: +47.6R / 214, max drop 18R, 6 of 10 years up, +8R without the best 5 trades.
XAU_H1_SESSION_MOM  H1 EMA21 on the trend side of EMA50 and H4 efficiency ratio(12) >= 0.15; the candle reaches within
                    0.6 ATR of EMA21, then closes beyond it in its own colour. Signal candles open 07:00-15:59 London time
                    (version 2, 31 Dec 2026), inside the house session filter; version 1 used 08:00-16:00 server.
                    Stop 1.8 ATR, trail 2.5 ATR from +1R, out after 36 H1 candles, 3 hours off after any exit.
                    Same replay, version 1: +92.7R / 901, max drop 40R, 7 of 10 years up; 0.10R a trade against 0.09R for
                    entering on any trend candle.
SELL mirrors BUY; nearly all profit came from buys. Held over weekends. Not taken from the guide: the news pause and
the half-size days. READ-ONLY: never an order API.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from live_test import config_id
from live_test_chandelier import house_open
from live_test_d1pb import ema, wilder_atr
from live_test_h1_donchian import H1, H1Donchian, H4


def efficiency(closes, n):
    """Kaufman efficiency ratio: net move / path length over the last n candles."""
    c = closes[-n - 1:]
    path = sum(abs(b - a) for a, b in zip(c, c[1:]))
    return abs(c[-1] - c[0]) / path if path else 0.0


class TimedSwing(H1Donchian):
    """H1Donchian's engine with a time stop, a cooldown after every exit, and entries at the market's reopening."""

    def _needs_cooldown(self, closed):
        return True

    def _late(self, market, symbol, opened, now):
        # Late = traded minutes since the close, so the first look after the nightly break or weekend still counts.
        minutes = self.config['max_late_seconds'] // 60
        return (super()._late(market, symbol, opened, now) and
                sum(b.time >= opened for b in market.candles(symbol, 'M1', minutes + 5, now=now)) > minutes)

    def manage_position(self, pos, market, symbol, now):
        super().manage_position(pos, market, symbol, now)
        start = pos.get('entry_bar')
        if start and not pos.get('entry_candle_end') and \
                sum(b.time >= start for b in self._bars(market, symbol, now)) >= self.config['max_hold_bars']:
            pos['entry_candle_end'] = now                 # closes at market on this check (CANDLE_END)


class H4WeeklyBreakout(TimedSwing):
    strategy_id = 'XAU_H4_WEEKLY_BRK'
    version = 'xau_h4_weekly_brk@1'
    bar_seconds = H4

    DEFAULTS = dict(entry_timeframe='H4', breakout_bars=30, h4_fast=50, h4_slow=200, adx_min=18, sl_atr=2.0,
                    trail_start_r=1.0, trail_atr=3.5, max_hold_bars=48, first_hour=0, last_hour=24,
                    friday_last_hour=24, cooldown_hours=8, h4_bars=600, max_late_seconds=900, max_gap_seconds=1800,
                    max_positions=1)

    def label(self):
        c = self.config
        return f"H4 weekly breakout {c['breakout_bars']} · {c['sl_atr']:g} ATR stop · {c['trail_atr']:g} ATR trail"

    def _reason(self, d):
        return f"H4 close beyond the {self.config['breakout_bars']}-candle {'high' if d > 0 else 'low'} with the H4 trend"


class H1SessionMomentum(TimedSwing):
    strategy_id = 'XAU_H1_SESSION_MOM'
    version = 'xau_h1_session_mom@2'

    # session hours: the hour the signal candle opens in, London time
    DEFAULTS = dict(entry_timeframe='H1', h1_fast=21, h1_slow=50, h4_fast=50, h4_slow=200, er_bars=12, er_min=0.15,
                    touch_atr=0.6, sl_atr=1.8, trail_start_r=1.0, trail_atr=2.5, max_hold_bars=36,
                    session_tz='Europe/London', session_from=7, session_to=15, cooldown_hours=3, h1_bars=400, h4_bars=600,
                    max_late_seconds=900, max_gap_seconds=1800, max_positions=1)

    def __init__(self, config=None):
        super().__init__(config)
        if config and 'entry_timeframe' in config and 'session_tz' not in config:   # stored version 1: same rules and id
            self.config, self.version = dict(config), 'xau_h1_session_mom@1'
            self.config_id = config_id(self.config)

    def _hours(self, opened):
        c = self.config
        if 'session_tz' not in c:
            return super()._hours(opened)
        hour = datetime.fromtimestamp(opened - H1, ZoneInfo(c['session_tz'])).hour
        return c['session_from'] <= hour <= c['session_to'] and house_open(opened)

    def label(self):
        c = self.config
        return f"H1 session momentum EMA{c['h1_fast']} · {c['sl_atr']:g} ATR stop · {c['trail_atr']:g} ATR trail"

    def _reason(self, d):
        return f"H1 {'dip' if d > 0 else 'bounce'} to EMA{self.config['h1_fast']} closed back with the H1 and H4 trend"

    def _setup(self, bars, h4):
        c = self.config
        h4c, h1c = [b.close for b in h4], [b.close for b in bars]
        fast = ema(h1c, c['h1_fast'])[-1]
        d = 1 if ema(h4c, c['h4_fast'])[-1] > ema(h4c, c['h4_slow'])[-1] else -1
        atr, b = wilder_atr(bars)[-1], bars[-1]
        reach = b.low if d > 0 else b.high
        if (d * (fast - ema(h1c, c['h1_slow'])[-1]) <= 0 or efficiency(h4c, c['er_bars']) < c['er_min']
                or d * (reach - fast) > c['touch_atr'] * atr or d * (b.close - fast) <= 0 or d * (b.close - b.open) <= 0):
            return None
        return d, atr
