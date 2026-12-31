"""XAU_D1_NR7 — breakout of the narrowest day in seven, XAUUSD paper agent (user's spec, 31 Dec 2026).

Signal: a closed D1 candle whose range is the smallest of the last 7. Direction: BUY if it closed above D1 EMA50,
else SELL. The next day only: BUY stop at its high (SELL stop at its low), filled there, or at the open when the day
opens beyond it. Stop 1.5 ATR14(D1), trail from 0R at 2.0 ATR14, out after 40 D1 candles, no take-profit
(live_test_chandelier).
Both sides: the spec skips a day that touches both levels. While the day runs only the past is known, so the day is
skipped when the OTHER side trades first; once the order has filled, a later touch of the other side changes nothing.
A level touched while the bot was off also ends the day (never a late entry).
READ-ONLY: never an order API.
"""
from __future__ import annotations

from live_test_chandelier import D1, ChandelierSwing, atr
from live_test_d1pb import ema


class D1Nr7(ChandelierSwing):
    strategy_id = 'XAU_D1_NR7'
    version = 'xau_d1_nr7@1'

    # rearm_seconds: after this long without a look the day's M1 candles are checked again for a missed touch
    DEFAULTS = dict(entry_timeframe='D1', nr_bars=7, d1_ema=50, sl_atr=1.5, trail_atr=2.0, max_hold_bars=40,
                    max_spread_share=0.10, lookback=400, min_bars=100, rearm_seconds=300, max_gap_seconds=21600,
                    max_positions=1)

    def label(self):
        c = self.config
        return f"D1 NR{c['nr_bars']} breakout · {c['sl_atr']:g} ATR stop · {c['trail_atr']:g} ATR trail"

    def _reason(self, d):
        return f"Break of the NR{self.config['nr_bars']} day's {'high' if d > 0 else 'low'} with the D1 EMA{self.config['d1_ema']}"

    def _arm(self, bars, market, symbol, now):
        """The day's order as {day, d, hi, lo, atr, seen, done}."""
        c, last = self.config, bars[-1]
        o = dict(day=last.time + D1, d=1 if last.close > ema([b.close for b in bars], c['d1_ema'])[-1] else -1,
                 hi=last.high, lo=last.low, atr=atr(bars)[-1], seen=None)
        o['done'] = last.high - last.low > min(b.high - b.low for b in bars[-c['nr_bars']:]) or \
            any(b.time >= o['day'] and (b.high >= o['hi'] or b.low <= o['lo'])
                for b in market.candles(symbol, 'M1', 1440, now=now))
        return o

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        if market is None:
            return None
        symbol = symbol or quote.symbol
        bars = market.candles(symbol, 'D1', c['lookback'], now=now)
        if len(bars) < c['min_bars']:
            return None
        o = state.get('nr7')
        if not o or o['day'] != bars[-1].time + D1 or (not o['done'] and now - (o['seen'] or now) > c['rearm_seconds']):
            o = state['nr7'] = self._arm(bars, market, symbol, now)
        if o['done']:
            return None
        up, down = quote.ask >= o['hi'], quote.bid <= o['lo']
        if not (up or down):
            o['seen'] = now
            return None
        o['done'] = True
        d = o['d']
        if down if d > 0 else up:
            return None                                   # the other side traded first (or both at once): skip the day
        trigger = o['hi'] if d > 0 else o['lo']
        # Seen inside the range before: the resting stop fills at its level. Else the day opened beyond it: at the quote.
        return self._signal(d, o['atr'], quote, symbol, o['day'], trigger if o['seen'] else None)
