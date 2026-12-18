"""VIP_CLONE — XAUUSD momentum-push clone of the VIP channel's posts, paper agent (18 Dec 2026).

Reverse-engineered from 746 V.I.P TRADES posts: they post the direction of the last 5-15 minute push.
Rules, checked when an M1 candle closes on a 5-minute mark, 06:00-24:00 MYT, at most 3 trades per MYT day:
  BUY  when close - close 5 bars ago >= 2, close - close 15 bars ago >= 3, and the close sits in the top 30%
       of the last 60 M1 bars' range; SELL mirrored.
  Enter at the quote. SL 15 points, half off at +15 then stop to break-even, the rest at +30. Time exit 24 h.
1-year test (Nov 2025 - Dec 2026): M1 bars +46.5R / 822; TICK replay -20.8R / 864 (every size negative).
Run at the user's request to watch it live anyway. READ-ONLY: never an order API.
"""
from __future__ import annotations
from datetime import datetime
from zoneinfo import ZoneInfo

from live_test import config_id

M1 = 60


class VipClone:
    strategy_id = 'VIP_CLONE'
    version = 'vip_clone@1'
    needs_market = True

    DEFAULTS = dict(entry_timeframe='M1', tz='Asia/Kuala_Lumpur', start_hour=6, every_minutes=5, max_per_day=3,
                    push5=2.0, push15=3.0, range_bars=60, range_pos=0.7, sl_points=15.0, tp1_points=15.0,
                    tp_points=30.0, partial_fraction=0.5, hold_hours=24, max_gap_seconds=120, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        c = self.config
        return f"VIP clone · {c['push5']:g}/{c['push15']:g}-pt push · SL {c['sl_points']:g} TP {c['tp1_points']:g}/{c['tp_points']:g}"

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        if market is None:
            return None
        symbol = symbol or quote.symbol
        try:
            bars = market.candles(symbol, 'M1', c['range_bars'] + 5, now=now)
        except Exception as exc:
            state['_feed_note'] = f'M1 data unavailable: {exc}'
            return None
        if len(bars) < c['range_bars']:
            return None
        close_t = bars[-1].time + M1
        if close_t == state.get('last_bar') or close_t % (c['every_minutes'] * 60):
            return None
        state['last_bar'] = close_t
        local = datetime.fromtimestamp(close_t, ZoneInfo(c['tz']))
        if local.hour < c['start_hour']:
            return None
        day = local.date().isoformat()
        if state.get('day') != day:
            state.update(day=day, n=0)
        if state['n'] >= c['max_per_day']:
            return None
        cl = [b.close for b in bars]
        win = bars[-c['range_bars']:]
        hi, lo = max(b.high for b in win), min(b.low for b in win)
        if hi <= lo:
            return None
        mv5, mv15, pos = cl[-1] - cl[-6], cl[-1] - cl[-16], (cl[-1] - lo) / (hi - lo)
        if mv5 >= c['push5'] and mv15 >= c['push15'] and pos >= c['range_pos']:
            side, d, entry = 'BUY', 1, quote.ask
        elif mv5 <= -c['push5'] and mv15 <= -c['push15'] and 1 - pos >= c['range_pos']:
            side, d, entry = 'SELL', -1, quote.bid
        else:
            return None
        state['n'] += 1
        dg = quote.digits
        return dict(side=side, signal_reason=f'VIP clone {side}: push {mv5:+.1f} (5m) {mv15:+.1f} (15m)',
                    signal_time=now, trigger_price=entry,
                    initial_sl=round(entry - d * c['sl_points'], dg), initial_tp=round(entry + d * c['tp_points'], dg),
                    session=f'{day}@VIPCLONE', timeframe=self.timeframe,
                    entry_candle_end=now + c['hold_hours'] * 3600, config_snapshot=dict(c),
                    extra=dict(signal_id=f'vipclone:{close_t}', setup='VIP_CLONE',
                               partial_price=round(entry + d * c['tp1_points'], dg),
                               partial_fraction=c['partial_fraction'], be_on_partial=True))
