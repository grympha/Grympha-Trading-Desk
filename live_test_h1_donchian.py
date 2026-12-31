"""XAU_H1_DONCHIAN — lane 4 "H1 Donchian Swing" of the Gold Lab v2 guide, XAUUSD paper agent (28 Dec 2026).

On each closed H1 candle (BUY; SELL mirrors), entering at market as the next candle opens:
  Breakout  close above the highest high of the 36 candles before it.
  Trend     H4 EMA50 > EMA200, and H1 ADX14 >= 18.
  Stop      2.5 x H1 ATR14 from entry. No take-profit.
  Trail     from +1R: 3.5 x ATR14 of the last closed H1 candle behind the best price; only tightens.
  Hours     entries 02:00-22:00 server, Friday until 18:00. Held overnight and over weekends.
  Cooldown  2 hours after a stop-out at a loss. One position.
Not taken from the guide: the news pause, the spread cap and the half-size days (a paper trade counts in R).
XAUUSD 2017-2026 M1 replay with spread and swap: +95.1R / 528, max drop 26R, 7 of 10 years up. Buys +102R, sells
-7R: mostly a bet on gold's uptrend. READ-ONLY: never an order API.
"""
from __future__ import annotations
import hashlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from live_test import config_id
from live_test_d1pb import ema, wilder_atr

H1, H4 = 3600, 14400


def adx(bars, n=14):
    """Wilder ADX of the last bar."""
    def smooth(xs):
        out = [sum(xs[:n]) / n]
        for x in xs[n:]:
            out.append(out[-1] + (x - out[-1]) / n)
        return out
    up, dn = [0.0], [0.0]
    for p, b in zip(bars, bars[1:]):
        u, d = b.high - p.high, p.low - b.low
        up.append(u if u > d and u > 0 else 0.0)
        dn.append(d if d > u and d > 0 else 0.0)
    dx = [100 * abs(p - m) / (p + m) if p + m else 0.0 for p, m in zip(smooth(up), smooth(dn))]
    return smooth(dx)[-1]


def setup(h1, h4, c):
    """(1 / -1, ATR) when the last closed H1 bar breaks out with the H4 trend and enough ADX, else None."""
    last, prior = h1[-1], h1[-1 - c['breakout_bars']:-1]
    d = 1 if last.close > max(b.high for b in prior) else -1 if last.close < min(b.low for b in prior) else 0
    if not d:
        return None
    closes = [b.close for b in h4]
    if d * (ema(closes, c['h4_fast'])[-1] - ema(closes, c['h4_slow'])[-1]) <= 0 or adx(h1) < c['adx_min']:
        return None
    return d, wilder_atr(h1)[-1]


class H1Donchian:
    strategy_id = 'XAU_H1_DONCHIAN'
    version = 'xau_h1_donchian@1'
    needs_market = True
    bar_seconds = H1

    DEFAULTS = dict(entry_timeframe='H1', breakout_bars=36, h4_fast=50, h4_slow=200, adx_min=18, sl_atr=2.5,
                    trail_start_r=1.0, trail_atr=3.5, first_hour=2, last_hour=22, friday_last_hour=18,
                    cooldown_hours=2, h1_bars=400, h4_bars=600, max_late_seconds=900, max_gap_seconds=1800,
                    max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']
        self._pos = None

    def label(self):
        c = self.config
        return f"H1 Donchian swing {c['breakout_bars']} · {c['sl_atr']:g} ATR stop · {c['trail_atr']:g} ATR trail"

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        last, self._pos = self._pos, None                 # the trade managed until now, closed since
        if last and last.get('status') == 'CLOSED' and self._needs_cooldown(last):
            state['cooldown_until'] = last['exit_time'] + c['cooldown_hours'] * H1
        if market is None:
            return None
        symbol = symbol or quote.symbol
        bars = self._bars(market, symbol, now)
        if len(bars) < 100 or bars[-1].time == state.get('last_bar'):
            return None
        first = state.get('last_bar') is None
        state['last_bar'] = bars[-1].time
        opened = bars[-1].time + self.bar_seconds
        if first or self._late(market, symbol, opened, now) or opened < state.get('cooldown_until', 0):
            return None                                   # warm-up / restart: never trade an old candle
        if not self._hours(opened):
            return None
        h4 = market.candles(symbol, 'H4', c['h4_bars'], now=now)
        s = self._setup(bars, h4) if len(h4) >= 2 * c['h4_slow'] else None
        if s is None:
            return None
        d, atr = s
        side, entry, dg = ('BUY', quote.ask, quote.digits) if d > 0 else ('SELL', quote.bid, quote.digits)
        return dict(side=side, signal_reason=f'{self._reason(d)}, ATR {atr:.2f}',
                    signal_time=opened, trigger_price=entry, initial_sl=round(entry - d * c['sl_atr'] * atr, dg),
                    initial_tp=None, session=None, timeframe=self.timeframe, entry_candle_end=None,
                    config_snapshot=dict(c),
                    extra=dict(signal_id=hashlib.sha1(f'{symbol}:{self.strategy_id}:{int(bars[-1].time)}'.encode()).hexdigest()[:16],
                               setup=self.strategy_id, entry_bar=int(opened), atr=round(atr, dg)))

    def _hours(self, opened):
        # The broker's clock is New York + 7 h all year (it follows the US summer dates, not Europe's).
        c = self.config
        srv = datetime.fromtimestamp(opened, ZoneInfo('America/New_York')).replace(tzinfo=None) + timedelta(hours=7)
        return c['first_hour'] <= srv.hour < (c['friday_last_hour'] if srv.weekday() == 4 else c['last_hour'])

    def _bars(self, market, symbol, now):
        return market.candles(symbol, self.timeframe, self.config[f'{self.timeframe.lower()}_bars'], now=now)

    def _needs_cooldown(self, closed):
        return closed['exit_reason'] in ('SL', 'TRAIL_STOP') and (closed.get('pnl_r') or 0) < 0

    def _late(self, market, symbol, opened, now):
        return now - opened > self.config['max_late_seconds']

    def _setup(self, bars, h4):
        return setup(bars, h4, self.config)

    def _reason(self, d):
        return f"H1 close beyond the {self.config['breakout_bars']}-hour {'high' if d > 0 else 'low'} with the H4 trend"

    def manage_position(self, pos, market, symbol, now):
        """From +1R, keep the stop `trail_atr` ATR behind the best price seen (tighten only)."""
        c = self.config
        self._pos = pos                                   # evaluate() reads how it closed, for the cooldown
        best = pos.get('mfe_r') or 0.0
        if best < c['trail_start_r']:
            return
        d = 1 if pos['side'] == 'BUY' else -1
        atr = wilder_atr(self._bars(market, symbol, now))[-1]
        stop = pos['entry_price'] + d * (best * pos['risk'] - c['trail_atr'] * atr)
        if d * (stop - pos['stop']) > 0:
            pos['stop'] = round(stop, 5)
            pos['stop_moved_by'] = 'TRAIL'
