"""Shared engine of the 31 Dec 2026 gold swing paper agents: XAU_D1_NR7, XAU_D1_DONCHIAN_W1, XAU_TSMOM40_PB.

Entry at market as the next candle opens (a subclass's _setup reads the closed candles). Stop = `sl_atr` ATR14.
Trail from 0R at a distance of `trail_atr` ATR14 fixed at the signal: after each closed candle since entry the stop
goes to best price - distance (SELL mirrors), never wider. No take-profit. Out at the close of candle
`max_hold_bars` (the entry candle is number 1). Skipped when the spread is over 10% of the stop distance.
READ-ONLY: never an order API.
"""
from __future__ import annotations
import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

from live_test import config_id

H4, D1 = 14400, 86400


def atr(bars, n=14):
    """Wilder ATR per bar: true range smoothed as pandas ewm(alpha=1/n, adjust=False), seeded with the first bar."""
    out = []
    for p, b in zip([None] + bars, bars):
        tr = b.high - b.low if p is None else max(b.high, p.close) - min(b.low, p.close)
        out.append(out[-1] + (tr - out[-1]) / n if out else tr)
    return out


def house_open(t, tz='Europe/Athens'):
    """House session filter (gold, server time): not at 00 or 01 h, not on Friday from 20:00, not on Sat/Sun."""
    s = datetime.fromtimestamp(t, ZoneInfo(tz))
    return s.hour > 1 and (s.weekday() < 4 or (s.weekday() == 4 and s.hour < 20))


class ChandelierSwing:
    needs_market = True
    bar_seconds = D1

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        if market is None:
            return None
        symbol = symbol or quote.symbol
        bars = market.candles(symbol, self.timeframe, c['lookback'], now=now)
        if len(bars) < c['min_bars'] or bars[-1].time == state.get('last_bar'):
            return None
        opened, first = bars[-1].time + self.bar_seconds, state.get('last_bar') is None
        # warm-up / restart: never trade an old candle
        s = None if first or self._late(market, symbol, opened, now) else self._setup(bars, market, symbol, now)
        state['last_bar'] = bars[-1].time
        return self._signal(*s, quote, symbol, opened) if s else None

    def _late(self, market, symbol, opened, now):
        # Late = traded minutes since the close, so the first look after the nightly break or weekend still counts.
        minutes = self.config['max_late_seconds'] // 60
        return now - opened > self.config['max_late_seconds'] and \
            sum(b.time >= opened for b in market.candles(symbol, 'M1', minutes + 5, now=now)) > minutes

    def _signal(self, d, a, quote, symbol, opened, entry=None):
        c, dg = self.config, quote.digits
        entry = entry or (quote.ask if d > 0 else quote.bid)
        if quote.ask - quote.bid > c['max_spread_share'] * c['sl_atr'] * a:
            return None
        return dict(side='BUY' if d > 0 else 'SELL', signal_reason=f'{self._reason(d)}, ATR {a:.2f}',
                    signal_time=opened, trigger_price=entry, entry_price=entry,
                    initial_sl=round(entry - d * c['sl_atr'] * a, dg), initial_tp=None, session=None,
                    timeframe=self.timeframe, entry_candle_end=None, config_snapshot=dict(c),
                    extra=dict(signal_id=hashlib.sha1(f'{symbol}:{self.strategy_id}:{int(opened)}'.encode()).hexdigest()[:16],
                               setup=self.strategy_id, entry_bar=int(opened), atr=round(a, dg),
                               trail_dist=round(c['trail_atr'] * a, 5)))

    def manage_position(self, pos, market, symbol, now):
        start = pos.get('entry_bar')
        if not start or pos.get('entry_candle_end'):
            return
        bars = [b for b in market.candles(symbol, self.timeframe, self.config['lookback'], now=now) if b.time >= start]
        if not bars or bars[-1].time == pos.get('trail_bar'):
            return
        pos['trail_bar'] = bars[-1].time
        d = 1 if pos['side'] == 'BUY' else -1
        best = max(b.high for b in bars) if d > 0 else min(b.low for b in bars)
        stop = round(best - d * pos['trail_dist'], 5)
        if d * (stop - pos['stop']) > 0:
            if d * (bars[-1].close - stop) <= 0:
                pos['entry_candle_end'] = now             # already through the new stop: out at market, not at a price that is gone
                return
            pos['stop'], pos['stop_moved_by'] = stop, 'TRAIL'
        if len(bars) >= self.config['max_hold_bars']:
            pos['entry_candle_end'] = now                 # closes at market on this check (CANDLE_END)
