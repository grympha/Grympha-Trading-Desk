"""XAU_TSMOM40_PB — 40-day momentum with an H4 EMA20 pullback, XAUUSD paper agent (user's spec, 31 Dec 2026).

On each closed H4 candle i, entering at market as the next one opens (BUY; SELL mirrors):
  Momentum  last closed D1 close above the D1 close 40 days before it.
  Pullback  one of candles i-2..i has its low at or below its own H4 EMA20.
  Trigger   candle i is bullish and closes above candle i-1's high.
  Hours     house session filter on candle i's open (server): not 00 or 01 h, not Friday from 20:00.
Stop 2.0 ATR14(H4), trail from 0R at 2.5 ATR14, out after 120 H4 candles, no take-profit (live_test_chandelier).
Tracked head-to-head against XAU_D1PB_TRAIL. READ-ONLY: never an order API.
"""
from __future__ import annotations

from live_test_chandelier import D1, H4, ChandelierSwing, atr, house_open
from live_test_d1pb import ema


class Tsmom40Pullback(ChandelierSwing):
    strategy_id = 'XAU_TSMOM40_PB'
    version = 'xau_tsmom40_pb@1'
    bar_seconds = H4

    DEFAULTS = dict(entry_timeframe='H4', momentum_days=40, h4_ema=20, touch_bars=3, sl_atr=2.0, trail_atr=2.5,
                    max_hold_bars=120, max_spread_share=0.10, server_tz='Europe/Athens', lookback=400, min_bars=150,
                    max_late_seconds=900, max_gap_seconds=1800, max_positions=1)

    def label(self):
        c = self.config
        return f"{c['momentum_days']}-day momentum + H4 pullback · {c['sl_atr']:g} ATR stop · {c['trail_atr']:g} ATR trail"

    def _setup(self, bars, market, symbol, now):
        c, last, n = self.config, bars[-1], self.config['momentum_days']
        if not house_open(last.time, c['server_tz']):
            return None
        d1 = [b.close for b in market.candles(symbol, 'D1', n + 10, now=now) if b.time + D1 <= last.time + H4]
        if len(d1) <= n or d1[-1] == d1[-1 - n]:
            return None
        d = 1 if d1[-1] > d1[-1 - n] else -1
        touched = any(d * ((b.low if d > 0 else b.high) - e) <= 0
                      for b, e in list(zip(bars, ema([b.close for b in bars], c['h4_ema'])))[-c['touch_bars']:])
        beyond = d * (last.close - (bars[-2].high if d > 0 else bars[-2].low)) > 0
        return (d, atr(bars)[-1]) if touched and beyond and d * (last.close - last.open) > 0 else None

    def _reason(self, d):
        return f"{self.config['momentum_days']}-day momentum {'up' if d > 0 else 'down'}, H4 EMA{self.config['h4_ema']} pullback"
