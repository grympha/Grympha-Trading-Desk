"""XAU_D1_DONCHIAN_W1 — daily 20-day breakout with the weekly trend, XAUUSD paper agent (user's spec, 31 Dec 2026).

On each closed D1 candle, entering at market as the next one opens:
  BUY   close above the highest high of the 20 candles before it, and the last closed W1 close above W1 EMA20.
  SELL  close below their lowest low, and the last closed W1 close below W1 EMA20.
W1 candles are built from D1 (weeks start Monday); only fully closed weeks count.
Stop 1.5 ATR14(D1), trail from 0R at 2.0 ATR14, out after 60 D1 candles, no take-profit (live_test_chandelier).
READ-ONLY: never an order API.
"""
from __future__ import annotations

from live_test_chandelier import D1, ChandelierSwing, atr
from live_test_d1pb import ema


def closed_weeks(d1, now):
    """Closes of the fully closed weeks. Half a day is added so a server midnight (21:00 or 22:00 UTC) lands on its day."""
    week = lambda t: (int(t + D1 // 2) // D1 + 3) // 7    # day 0 (1 Jan 1970) was a Thursday
    return list({week(b.time): b.close for b in d1 if week(b.time) < week(now)}.values())


class D1DonchianW1(ChandelierSwing):
    strategy_id = 'XAU_D1_DONCHIAN_W1'
    version = 'xau_d1_donchian_w1@1'

    DEFAULTS = dict(entry_timeframe='D1', breakout_bars=20, w1_ema=20, sl_atr=1.5, trail_atr=2.0, max_hold_bars=60,
                    max_spread_share=0.10, lookback=800, min_bars=130, max_late_seconds=900, max_gap_seconds=21600,
                    max_positions=1)

    def label(self):
        c = self.config
        return f"D1 breakout {c['breakout_bars']} + W1 trend · {c['sl_atr']:g} ATR stop · {c['trail_atr']:g} ATR trail"

    def _setup(self, bars, market, symbol, now):
        c = self.config
        last, prior, weeks = bars[-1], bars[-1 - c['breakout_bars']:-1], closed_weeks(bars, now)
        trend = weeks[-1] - ema(weeks, c['w1_ema'])[-1]
        d = 1 if last.close > max(b.high for b in prior) else -1 if last.close < min(b.low for b in prior) else 0
        return (d, atr(bars)[-1]) if d * trend > 0 else None

    def _reason(self, d):
        return f"D1 close beyond the {self.config['breakout_bars']}-day {'high' if d > 0 else 'low'} with the W1 trend"
