"""XAU_SARFLIP — the user's SOP XAU_M15_SARFLIP_V1, XAUUSD M15 paper agent (21 Dec 2026).

On each closed M15 candle i (market entry at the open of i+1, BUY at Ask / SELL at Bid):
  Long   close > EMA200, SMA10 > SMA20, both SMAs rising, Parabolic SAR (Wilder, AF 0.01 step 0.01 max 0.10)
         just flipped bullish (trend[i] = +1, trend[i-1] = -1). Short = exact mirror.
  Chop   over candles i-29..i: SAR flips <= 3 and SMA10/SMA20 crosses <= 1, else skip.
  Stop   SMA20 -/+ 0.5 ATR14 (Wilder); R is measured from it. No take-profit.
  Trail  active stop = max(SL, SAR dot for i+1) at entry, then ratcheted to each closed candle's next SAR dot
         while the SAR trend still agrees (never widened). Closes at market when a candle closes with the SAR
         flipped against the trade, or after 500 candles (manage_position, called before each exit check).
XAUUSD Jan 2021 - Dec 2026 M1 replay (spread capped at $0.30): +53.0R / 475 (2022 alone +32R);
last year real ticks +9.4R / 75. READ-ONLY: never an order API.
"""
from __future__ import annotations
import hashlib

from live_test import config_id
from live_test_d1pb import ema, wilder_atr

M15 = 900


def sma(xs, n):
    return [None if i < n - 1 else sum(xs[i - n + 1:i + 1]) / n for i in range(len(xs))]


def psar(bars, af0=0.01, step=0.01, af_max=0.10):
    """Wilder Parabolic SAR. Returns (trend, nxt): trend[i] = +1/-1 after candle i, nxt[i] = dot for candle i+1."""
    n = len(bars)
    tr, nxt = [0] * n, [0.0] * n
    if n < 2:
        return tr, nxt
    up = bars[1].close >= bars[0].close
    ep = bars[1].high if up else bars[1].low
    tr[1], nxt[1], af = (1 if up else -1), (bars[0].low if up else bars[0].high), af0
    for i in range(2, n):
        sar, b, p = nxt[i - 1], bars[i], bars[i - 1]
        if up:
            if b.low < sar:
                up, new, ep, af = False, ep, b.low, af0
            else:
                if b.high > ep:
                    ep, af = b.high, min(af + step, af_max)
                new = min(sar + af * (ep - sar), p.low, b.low)
        else:
            if b.high > sar:
                up, new, ep, af = True, ep, b.high, af0
            else:
                if b.low < ep:
                    ep, af = b.low, min(af + step, af_max)
                new = max(sar + af * (ep - sar), p.high, b.high)
        tr[i], nxt[i] = (1 if up else -1), new
    return tr, nxt


def setup(bars, c):
    """(direction, initial SL, SAR dot for the entry candle) for the last closed candle, or None."""
    i = len(bars) - 1
    if i < 250:
        return None
    cl = [b.close for b in bars]
    s10, s20, e200 = sma(cl, c['fast']), sma(cl, c['slow']), ema(cl, c['trend_ema'])
    atr = wilder_atr(bars)
    tr, nxt = psar(bars, c['af0'], c['af_step'], c['af_max'])
    w = c['chop_bars']
    flips = sum(1 for k in range(i - w + 1, i + 1) if tr[k] != tr[k - 1])
    crosses = sum(1 for k in range(i - w + 1, i + 1)
                  if (s10[k] > s20[k]) != (s10[k - 1] > s20[k - 1]))
    if flips > c['max_flips'] or crosses > c['max_crosses']:
        return None
    for d in (1, -1):
        if (d * (cl[i] - e200[i]) > 0 and d * (s10[i] - s20[i]) > 0 and d * (s10[i] - s10[i - 1]) > 0
                and d * (s20[i] - s20[i - 1]) > 0 and tr[i] == d and tr[i - 1] == -d):
            return d, s20[i] - d * c['sl_atr'] * atr[i], nxt[i]
    return None


class SarFlip:
    strategy_id = 'XAU_SARFLIP'
    version = 'xau_sarflip@1'
    needs_market = True

    DEFAULTS = dict(entry_timeframe='M15', fast=10, slow=20, trend_ema=200, af0=0.01, af_step=0.01, af_max=0.10,
                    chop_bars=30, max_flips=3, max_crosses=1, sl_atr=0.5, max_hold_bars=500, lookback=1500,
                    max_late_seconds=120, max_gap_seconds=1800, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        return 'XAU M15 Parabolic SAR flip · SAR trail · no TP'

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        if market is None:
            return None
        symbol = symbol or quote.symbol
        try:
            bars = market.candles(symbol, 'M15', c['lookback'], now=now)
        except Exception as exc:
            state['_feed_note'] = f'M15 data unavailable: {exc}'
            return None
        if len(bars) < 300 or bars[-1].time == state.get('last_bar'):
            return None
        first = state.get('last_bar') is None
        state['last_bar'] = bars[-1].time
        opened = bars[-1].time + M15
        if first or now - opened > c['max_late_seconds']:
            return None                                   # warm-up / restart: never trade an old candle
        s = setup(bars, c)
        if s is None:
            return None
        d, sl, dot = s
        entry = quote.ask if d > 0 else quote.bid
        if d * (entry - sl) <= 0:
            return None                                   # SOP: positive risk only
        side, dg = ('BUY' if d > 0 else 'SELL'), quote.digits
        sid = hashlib.sha1(f"{symbol}:SARFLIP:{int(bars[-1].time)}".encode()).hexdigest()[:16]
        return dict(side=side, signal_reason=f'SAR flip {side}, SMA10/20 + EMA200 aligned, chop filter passed',
                    signal_time=opened, trigger_price=entry, initial_sl=round(sl, dg), initial_tp=None,
                    session=None, timeframe=self.timeframe, entry_candle_end=None, config_snapshot=dict(c),
                    extra=dict(signal_id=sid, setup='XAU_SARFLIP', entry_bar=int(opened), sar_dot=round(dot, dg)))

    def manage_position(self, pos, market, symbol, now):
        """SAR trail on closed M15 candles (tighten only); market close on an opposite SAR flip or 500 candles."""
        c = self.config
        start = pos.get('entry_bar')
        if not start or pos.get('entry_candle_end'):
            return
        bars = market.candles(symbol, 'M15', c['lookback'], now=now)
        if not bars or bars[-1].time == pos.get('trail_bar'):
            return                                        # nothing new since the last closed candle
        pos['trail_bar'] = bars[-1].time
        tr, nxt = psar(bars, c['af0'], c['af_step'], c['af_max'])
        d = 1 if pos['side'] == 'BUY' else -1
        stop = pos['stop']
        if pos.get('sar_dot') is not None and d * (pos['sar_dot'] - stop) > 0:
            stop = pos['sar_dot']                         # entry: max(SL, SAR dot) / min for a short
        held = 0
        for b, t, dot in zip(bars, tr, nxt):
            if b.time < start:
                continue
            held += 1
            if t != d:
                pos['entry_candle_end'] = now             # SAR flipped against: close at market (CANDLE_END)
                break
            if d * (dot - stop) > 0:
                stop = dot
        if d * (stop - pos['stop']) > 0:
            pos['stop'] = round(stop, 5)
            pos['stop_moved_by'] = 'TRAIL'
        if held >= c['max_hold_bars'] and not pos.get('entry_candle_end'):
            pos['entry_candle_end'] = now
