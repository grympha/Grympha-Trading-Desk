"""XAU_D1PB_TRAIL — the user's SOP XAU_H4_D1PB_TRAIL_V1, XAUUSD H4 paper agent (21 Dec 2026).

On each closed H4 candle i (evaluated right after it closes = market entry at the open of i+1):
  Volatility  0.15 <= ATR14 percentile (share of the prior 150 H4 ATR14 values below the current) <= 0.85.
  D1 trend    last closed D1: longs only if EMA50 > EMA50 5 days ago and close > EMA50; shorts the mirror.
  Trigger     long: H4 EMA20 > EMA20 3 candles ago, one of the 3 prior candles' lows <= EMA20 of candle i-1,
              candle i bullish and closing above candle i-1's high. Short = mirror. BUY at Ask / SELL at Bid.
  Stop        2.0 x ATR14 (Wilder) of candle i. No take-profit.
  Trail       chandelier on each closed H4 candle: long SL = max(SL, highest high since entry - 2.5 ATR14),
              short mirror; never widened (manage_position, called by the engine before each exit check).
  Max hold    120 H4 candles. Guards: 1 position; no entry at server hour 00/01 or Friday >= 20:00 server;
              no entry if spread > 10% of the stop distance.
XAUUSD Jan 2021 - Dec 2026 M1 replay (spread capped at $0.30): +15.6R / 208; last year real ticks +10.1R / 35.
READ-ONLY: never an order API.
"""
from __future__ import annotations
import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

from live_test import config_id

H4, D1 = 14400, 86400


def ema(xs, n):
    a, out = 2 / (n + 1), []
    for x in xs:
        out.append(x if not out else a * x + (1 - a) * out[-1])
    return out


def wilder_atr(bars, n=14):
    """ATR14 per bar (None until enough bars), Wilder smoothing seeded with the first n true ranges."""
    tr = [bars[0].high - bars[0].low] + [max(b.high, p.close) - min(b.low, p.close) for p, b in zip(bars, bars[1:])]
    out = [None] * len(bars)
    if len(bars) >= n:
        out[n - 1] = sum(tr[:n]) / n
        for i in range(n, len(bars)):
            out[i] = (out[i - 1] * (n - 1) + tr[i]) / n
    return out


def setup(h4, d1, c):
    """Direction (1 / -1) and ATR for the last closed H4 bar, or None. `d1` = closed D1 bars."""
    i = len(h4) - 1
    atr = wilder_atr(h4)
    lb = c['atr_rank_bars']
    if i < lb + 20 or len(d1) < 60 or any(a is None for a in atr[i - lb:i + 1]):
        return None
    rank = sum(1 for a in atr[i - lb:i] if a < atr[i]) / lb
    if not (c['atrp_min'] <= rank <= c['atrp_max']):
        return None
    dc = [b.close for b in d1]; d50 = ema(dc, c['d1_ema'])
    up = d50[-1] > d50[-6] and dc[-1] > d50[-1]
    dn = d50[-1] < d50[-6] and dc[-1] < d50[-1]
    o = [b.open for b in h4]; h = [b.high for b in h4]; lo = [b.low for b in h4]; cl = [b.close for b in h4]
    e = ema(cl, c['h4_ema'])
    if up and e[i] > e[i - 3] and min(lo[i - 3:i]) <= e[i - 1] and cl[i] > h[i - 1] and cl[i] > o[i]:
        return 1, atr[i]
    if dn and e[i] < e[i - 3] and max(h[i - 3:i]) >= e[i - 1] and cl[i] < lo[i - 1] and cl[i] < o[i]:
        return -1, atr[i]
    return None


class D1PullbackTrail:
    strategy_id = 'XAU_D1PB_TRAIL'
    version = 'xau_d1pb_trail@1'
    needs_market = True

    DEFAULTS = dict(entry_timeframe='H4', d1_ema=50, h4_ema=20, atr_rank_bars=150, atrp_min=0.15, atrp_max=0.85,
                    sl_atr=2.0, trail_atr=2.5, max_hold_bars=120, max_spread_share=0.10, skip_hours=[0, 1],
                    friday_cutoff_hour=20, server_tz='Europe/Athens', lookback=400, max_late_seconds=900, max_gap_seconds=1800, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        c = self.config
        return f"XAU H4 D1-trend pullback · {c['sl_atr']:g} ATR stop · {c['trail_atr']:g} ATR trail"

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        if market is None:
            return None
        symbol = symbol or quote.symbol
        try:
            h4 = market.candles(symbol, 'H4', c['lookback'], now=now)
            d1 = market.candles(symbol, 'D1', 300, now=now)
        except Exception as exc:
            state['_feed_note'] = f'H4/D1 data unavailable: {exc}'
            return None
        if len(h4) < 200 or h4[-1].time == state.get('last_bar'):
            return None
        first = state.get('last_bar') is None
        state['last_bar'] = h4[-1].time
        opened = h4[-1].time + H4                         # server time of the entry candle's open
        if first or now - opened > c['max_late_seconds']:
            return None                                   # warm-up / restart: never trade an old candle
        srv = datetime.fromtimestamp(opened, ZoneInfo(c['server_tz']))   # bar times are UTC; the SOP's hours are server time
        if srv.hour in c['skip_hours'] or (srv.weekday() == 4 and srv.hour >= c['friday_cutoff_hour']):
            return None
        d1 = [b for b in d1 if b.time + D1 <= opened]       # last CLOSED D1 bar
        s = setup(h4, d1, c)
        if s is None:
            return None
        d, atr = s
        entry = quote.ask if d > 0 else quote.bid
        risk = c['sl_atr'] * atr
        if quote.ask - quote.bid > c['max_spread_share'] * risk:
            return None
        side = 'BUY' if d > 0 else 'SELL'
        dg = quote.digits
        sid = hashlib.sha1(f"{symbol}:D1PB:{int(h4[-1].time)}".encode()).hexdigest()[:16]
        return dict(side=side, signal_reason=f'D1 trend + H4 EMA{c["h4_ema"]} pullback {side}, ATR {atr:.2f}',
                    signal_time=opened, trigger_price=entry,
                    initial_sl=round(entry - d * risk, dg), initial_tp=None, session=None,
                    timeframe=self.timeframe, entry_candle_end=None, config_snapshot=dict(c),
                    extra=dict(signal_id=sid, setup='XAU_D1PB_TRAIL', entry_bar=int(opened), atr=round(atr, dg)))

    def manage_position(self, pos, market, symbol, now):
        """Chandelier trail on closed H4 candles since entry (tighten only) and the 120-candle max hold."""
        c = self.config
        start = pos.get('entry_bar')
        if not start:
            return
        h4 = market.candles(symbol, 'H4', c['lookback'], now=now)
        if not h4 or h4[-1].time == pos.get('trail_bar'):
            return                                        # nothing new since the last closed candle
        pos['trail_bar'] = h4[-1].time
        atr = wilder_atr(h4)
        buy = pos['side'] == 'BUY'
        stop = pos['stop']; peak = pos['entry_price']; n = 0
        for b, a in zip(h4, atr):
            if b.time < start or a is None:
                continue
            n += 1
            peak = max(peak, b.high) if buy else min(peak, b.low)
            cand = peak - c['trail_atr'] * a if buy else peak + c['trail_atr'] * a
            if (cand > stop) if buy else (cand < stop):
                stop = cand
        if (stop > pos['stop']) if buy else (stop < pos['stop']):
            pos['stop'] = round(stop, 5)
            pos['stop_moved_by'] = 'TRAIL'
        if n >= c['max_hold_bars'] and not pos.get('entry_candle_end'):
            pos['entry_candle_end'] = now                 # closes at market on this check (CANDLE_END)
