"""XAUUSD H1 3EMA pullback — test agent, fully SIMULATED (user's "3EMA Expert" guide, 23 Dec 2026).

On every closed H1 candle (BUY; SELL mirrors):
  * trend: close > EMA125 and EMA8 > EMA21 > EMA125.
  * pullback: one of the last 3 candles touched EMA8, and the candle closed above EMA21.
  * confirmation: pin/hammer/doji, engulfing, morning star, piercing, inside-bar break or three soldiers.
  * enter at market; SL = low of the last 10 candles - 0.1 ATR; TP 2R. Skip if risk < 3 x spread.
The guide's extra "no entry" filters are left out: they cut the test to 90 trades (+15R). News is not filtered here.
Tick test 2023-26: +76.9R / 642 trades (+10.4, +9.9, +37.3, +19.3), DD about 14R. Best of 60 tested versions, and
nearly all from buys: entering on the trend alone made +0.09R a trade against +0.12R, so it mostly rides gold's uptrend.
READ-ONLY: a ReadOnlyMarketData adapter only; never an order API.
"""
from __future__ import annotations

from live_test import config_id

H1 = 3600


def ema(xs, n):
    a, out = 2 / (n + 1), [xs[0]]
    for x in xs[1:]:
        out.append(a * x + (1 - a) * out[-1])
    return out


def bullish_pattern(bars):
    """Name of the bullish confirmation on the last of three (open, high, low, close) bars; None if there is none."""
    (o2, h2, l2, c2), (o1, h1, l1, c1), (o, h, l, c) = bars
    rng = h - l
    if rng <= 0:
        return None
    body, body1, green = abs(c - o), abs(c1 - o1), c > o
    low_wick, up_wick = min(o, c) - l, h - max(o, c)
    if low_wick >= 2 * body and low_wick >= .5 * rng and up_wick <= .25 * rng:
        return 'PIN'
    if green and c1 < o1 and c >= o1 and o <= c1 and body > body1:
        return 'ENGULF'
    if green and c2 < o2 and body1 <= .3 * abs(c2 - o2) and c > (o2 + c2) / 2:
        return 'STAR'
    if green and c1 < o1 and c > (o1 + c1) / 2 and body1 >= .5 * (h1 - l1):
        return 'PIERCE'
    if green and h1 < h2 and l1 > l2 and c > h2:
        return 'INSIDE'
    if green and c1 > o1 and c2 > o2 and c > c1 > c2:
        return 'SOLDIERS'
    return None


class Ema3Pullback:
    strategy_id = 'XAU_EMA3_H1'
    version = 'ema3@1'
    needs_market = True

    DEFAULTS = dict(entry_timeframe='H1', ema_fast=8, ema_mid=21, ema_slow=125, pullback_bars=3, sl_bars=10,
                    atr_ema=27, sl_atr_buffer=0.1, target_r=2.0, min_risk_spreads=3, h1_bars=600,
                    # max_gap_seconds: trades last days; a quiet stretch around the nightly break is not missing data
                    max_late_minutes=15, max_gap_seconds=1800, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        c = self.config
        return '3EMA H1: EMA %d/%d/%d trend, pullback + candle (%gR)' % (
            c['ema_fast'], c['ema_mid'], c['ema_slow'], c['target_r'])

    def _scan(self, h1):
        """(side, pattern, stop) if the last closed bar is an entry."""
        c = self.config
        tr = [h1[0].high - h1[0].low] + [max(b.high, a.close) - min(b.low, a.close) for a, b in zip(h1, h1[1:])]
        atr = ema(tr, c['atr_ema'])[-1]
        for side, d in (('BUY', 1), ('SELL', -1)):
            # SELL = the same rules on negated prices (high and low swap)
            px = [(b.open, b.high, b.low, b.close) if d > 0 else (-b.open, -b.low, -b.high, -b.close) for b in h1]
            closes = [p[3] for p in px]
            fast, mid, slow = (ema(closes, c[k]) for k in ('ema_fast', 'ema_mid', 'ema_slow'))
            if not (closes[-1] > slow[-1] and fast[-1] > mid[-1] > slow[-1] and closes[-1] > mid[-1]):
                continue
            n = c['pullback_bars']
            if not any(p[2] <= f for p, f in zip(px[-n:], fast[-n:])):
                continue
            pat = bullish_pattern(px[-3:])
            if pat:
                return side, pat, d * (min(p[2] for p in px[-c['sl_bars']:]) - c['sl_atr_buffer'] * atr)
        return None

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        if market is None:
            return None
        h1 = market.candles(symbol, 'H1', c['h1_bars'], now=now)
        if len(h1) < 300 or state.get('last_h1') == h1[-1].time:      # 300: EMA125 needs the warm-up
            return None
        state['last_h1'] = h1[-1].time
        closed = h1[-1].time + H1
        late = c['max_late_minutes']
        if now - closed > H1 + late * 60:
            return None
        # Late = traded minutes since the close, so the first look after the daily break still counts.
        if sum(b.time >= closed for b in market.candles(symbol, 'M1', late + 5, now=now)) > late:
            return None
        hit = self._scan(h1)
        if not hit:
            return None
        side, pat, sl = hit
        d = 1 if side == 'BUY' else -1
        entry = quote.ask if d > 0 else quote.bid
        risk = d * (entry - sl)
        sid = f"{symbol}:EMA3:{h1[-1].time}"
        if risk <= 0 or risk < c['min_risk_spreads'] * (quote.ask - quote.bid):
            state.setdefault('_emit', []).append(dict(event='NO_FILL', reason='RISK_TOO_SMALL', symbol=symbol,
                                                      side=side, epoch=now, signal_id=sid, setup='EMA3'))
            return None
        dg = quote.digits
        return dict(side=side, signal_reason=f"3EMA {side}: trend aligned, pullback to EMA{c['ema_fast']}, {pat} candle",
                    signal_time=h1[-1].time, trigger_price=entry, initial_sl=round(sl, dg),
                    initial_tp=round(entry + d * c['target_r'] * risk, dg),
                    session=f'{h1[-1].time}@ema3', timeframe=self.timeframe, entry_candle_end=None,
                    config_snapshot=dict(c),
                    extra=dict(signal_id=sid, setup='EMA3', fill_price=round(entry, dg), pattern=pat))
