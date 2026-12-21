"""XAU_M5_IMPULSE_PB — the user's SOP XAU_M5_IMPULSE_PB_V1, XAUUSD M5 paper agent (21 Dec 2026).

Closed M5 candle i opening 09:00-11:30 or 15:30-18:30 server (Europe/Athens):
  H1 gate   last closed H1: longs if EMA50 > EMA50 3 candles ago and close > EMA50; shorts the mirror.
  Impulse   first offset m in 2..5 where Close[i-m] - Open[i-m-5] >= 1.0 x M15 ATR14 (last M15 closed by then),
            a candle in i-m+1..i-1 pulled back (opposite colour or beyond candle i-m's extreme) and candle i
            reclaims (closes beyond candle i-1's extreme in the impulse colour). Direction must match the gate.
  Entry     market at the open of i+1 (BUY at Ask / SELL at Bid); no entry 00/01 server or Friday >= 20:00;
            skip if spread > 10% of the stop.
  Exits     SL 2.0 x M5 ATR14, TP 2R, close at the end of the 24th candle (2 h).
XAUUSD Jan 2021 - Dec 2026 M1 replay (spread capped at $0.30): +26.3R / 1845, but 2021-2024 all negative,
max drawdown 65.8R; last year real ticks +55.6R / 364. The SOP itself says paper/shadow only.
READ-ONLY: never an order API.
"""
from __future__ import annotations
import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

from live_test import config_id
from live_test_d1pb import ema, wilder_atr

M5, M15, H1 = 300, 900, 3600


def _in(windows, t, tz):
    s = datetime.fromtimestamp(t, tz)
    mm = s.hour * 60 + s.minute
    return any(a <= mm < b for a, b in windows)


def setup(m5, m15, h1, c):
    """Direction (1 / -1) for the last closed M5 candle, or None. Lists are closed candles, UTC times."""
    i = len(m5) - 1
    if i < 30 or len(h1) < 60 or len(m15) < 30:
        return None
    hc = [b.close for b in h1]
    e = ema(hc, c['h1_ema'])
    g = 1 if e[-1] > e[-4] and hc[-1] > e[-1] else (-1 if e[-1] < e[-4] and hc[-1] < e[-1] else 0)
    if not g:
        return None
    a15 = wilder_atr(m15)
    t15 = [b.time for b in m15]
    o, h, lo, cl = ([getattr(b, k) for b in m5] for k in ('open', 'high', 'low', 'close'))
    for m in (2, 3, 4, 5):
        end = m5[i - m].time + M5
        jm = max((k for k, t in enumerate(t15) if t + M15 <= end), default=None)
        if jm is None or a15[jm] is None:
            continue
        mv = cl[i - m] - o[i - m - 5]
        if abs(mv) < c['impulse_atr'] * a15[jm]:
            continue
        d = 1 if mv > 0 else -1
        ps = range(i - m + 1, i)
        if d > 0:
            ok = any(cl[p] < o[p] or lo[p] < lo[i - m] for p in ps) and cl[i] > h[i - 1] and cl[i] > o[i]
        else:
            ok = any(cl[p] > o[p] or h[p] > h[i - m] for p in ps) and cl[i] < lo[i - 1] and cl[i] < o[i]
        if ok:
            return d if d == g else None              # first full match decides
    return None


class ImpulsePullback:
    strategy_id = 'XAU_M5_IMPULSE_PB'
    version = 'xau_m5_impulse_pb@1'
    needs_market = True

    DEFAULTS = dict(entry_timeframe='M5', h1_ema=50, impulse_atr=1.0, sl_atr=2.0, rr=2.0, max_hold_bars=24,
                    sessions=[[540, 690], [930, 1110]], skip_hours=[0, 1], friday_cutoff_hour=20,
                    max_spread_share=0.10, server_tz='Europe/Athens', lookback=300, max_late_seconds=120,
                    max_gap_seconds=1800, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        return 'XAU M5 London/NY impulse pullback · 2R · 2 h max'

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        if market is None:
            return None
        symbol = symbol or quote.symbol
        try:
            m5 = market.candles(symbol, 'M5', c['lookback'], now=now)
        except Exception as exc:
            state['_feed_note'] = f'M5 data unavailable: {exc}'
            return None
        if len(m5) < 60 or m5[-1].time == state.get('last_bar'):
            return None
        first = state.get('last_bar') is None
        state['last_bar'] = m5[-1].time
        opened = m5[-1].time + M5
        tz = ZoneInfo(c['server_tz'])
        if first or now - opened > c['max_late_seconds'] or not _in(c['sessions'], m5[-1].time, tz):
            return None
        srv = datetime.fromtimestamp(opened, tz)
        if srv.hour in c['skip_hours'] or (srv.weekday() == 4 and srv.hour >= c['friday_cutoff_hour']):
            return None
        try:
            m15 = market.candles(symbol, 'M15', c['lookback'], now=now)
            h1 = market.candles(symbol, 'H1', c['lookback'], now=now)
        except Exception as exc:
            state['_feed_note'] = f'M15/H1 data unavailable: {exc}'
            return None
        d = setup(m5, m15, h1, c)
        if d is None:
            return None
        risk = c['sl_atr'] * wilder_atr(m5)[-1]
        if quote.ask - quote.bid > c['max_spread_share'] * risk:
            return None
        entry = quote.ask if d > 0 else quote.bid
        side, dg = ('BUY' if d > 0 else 'SELL'), quote.digits
        sid = hashlib.sha1(f"{symbol}:IMPB:{int(m5[-1].time)}".encode()).hexdigest()[:16]
        return dict(side=side, signal_reason=f'{side} session impulse pullback reclaim, H1 EMA{c["h1_ema"]} aligned',
                    signal_time=opened, trigger_price=entry,
                    initial_sl=round(entry - d * risk, dg), initial_tp=round(entry + d * c['rr'] * risk, dg),
                    session=None, timeframe=self.timeframe,
                    entry_candle_end=opened + c['max_hold_bars'] * M5, config_snapshot=dict(c),
                    extra=dict(signal_id=sid, setup='XAU_M5_IMPULSE_PB'))
