"""XAUUSD London Asia-range break — paper agent, fully SIMULATED (16 Dec 2026).

Rules frozen from the channel simulator's SCALP_LDN_ASIA_BREAK v1 (D:\\Bilik Sembang OpenBot\\
channel_live_simulator\\scalp_strategies.py). New York time, DST followed:
  1. Asia range = high/low of the M5 candles from 19:00 (previous day) to 02:59. Needs >= 70 candles.
     Skip the day if the range is wider than 2x the median of the previous 20 Asia ranges.
  2. Stop entries $0.10 beyond the range, 03:00-05:59: BUY when the ask reaches high + 0.10, SELL when
     the bid reaches low - 0.10. The first side touched fills; one trade per day.
  3. SL = opposite side of the range (SELL: range high + the spread at the trigger). TP 1.5R.
     Time exit 11:00.
  4. No chase: skip the day if a closed window candle already touched a level when the agent arms, or it
     arms more than 60 s into the window with the quote already beyond a level.
1-year XAUUSD tick test (16 Dec 2026): 136 trades, +15.3R (+0.11R/trade), mostly SELLs.
Entries use the 15 s poll quote (the simulator used the triggering tick), so fills can be a little late.
READ-ONLY: a ReadOnlyMarketData adapter only; never an order API.
"""
from __future__ import annotations
import hashlib
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from live_test import config_id

M5_DUR = 300


class AsiaBreak:
    strategy_id = 'ASIA_BREAK'
    version = 'asia_break@1'
    needs_market = True

    DEFAULTS = dict(
        entry_timeframe='M5', tz='America/New_York', range_start=(19, 0), window=(3, 0), window_end=(6, 0),
        flat=(11, 0), break_usd=0.10, target_r=1.5, min_range_bars=70, median_days=20, max_range_median=2.0,
        chase_seconds=60, history_bars=12000, max_gap_seconds=120, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        return f"Asia-range break (London) {self.config['target_r']}R"

    def _emit(self, state, event, **kw):
        state.setdefault('_emit', []).append(dict(event=event, **kw))

    def _done(self, state, reason, now, symbol, side=None):
        self._emit(state, 'NO_FILL', reason=reason, symbol=symbol, side=side, epoch=now,
                   signal_id=state.get('signal_id'), setup='ASIA_BREAK')
        state['phase'] = 'DONE'
        return None

    def _at(self, day, hm):
        return datetime(day.year, day.month, day.day, hm[0], hm[1], tzinfo=ZoneInfo(self.config['tz'])).timestamp()

    def _asia(self, by_day, day):
        """(high, low) of the Asia session that ends on `day`, or None when it has too few candles."""
        sel = [b for b in by_day.get(day - timedelta(days=1), []) if b[0] >= self.config['range_start'][0] * 60]
        sel += [b for b in by_day.get(day, []) if b[0] < self.config['window'][0] * 60 + self.config['window'][1]]
        if len(sel) < self.config['min_range_bars']:
            return None
        return max(b[1] for b in sel), min(b[2] for b in sel)

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        tz = ZoneInfo(c['tz'])
        day = datetime.fromtimestamp(now, tz).date()
        if state.get('day') != day.isoformat():
            state.clear()
            state.update(day=day.isoformat(), phase='WAIT')
        if state['phase'] == 'DONE' or market is None:
            return None
        start, end = self._at(day, c['window']), self._at(day, c['window_end'])
        if now < start:
            return None
        if now >= end:
            return self._done(state, 'NO_BREAK', now, symbol) if state['phase'] == 'ARMED' else None

        if state['phase'] == 'WAIT':
            try:
                bars = market.candles(symbol, 'M5', c['history_bars'], now=now)
            except Exception as exc:
                state['_feed_note'] = f'M5 data unavailable: {exc}'
                return None
            state['signal_id'] = hashlib.sha1(f'{symbol}:ASIA:{day}'.encode()).hexdigest()[:16]
            by_day = {}
            for b in bars:
                if b.time < start:
                    t = datetime.fromtimestamp(b.time, tz)
                    by_day.setdefault(t.date(), []).append((t.hour * 60 + t.minute, b.high, b.low))
            today = self._asia(by_day, day)
            if today is None:
                return self._done(state, 'ASIA_RANGE_INCOMPLETE', now, symbol)
            widths = []
            for k in range(1, 40):
                r = self._asia(by_day, day - timedelta(days=k))
                if r:
                    widths.append(r[0] - r[1])
                if len(widths) == c['median_days']:
                    break
            if len(widths) < c['median_days']:
                return self._done(state, 'NOT_ENOUGH_HISTORY_FOR_MEDIAN', now, symbol)
            hi, lo = today
            if hi - lo <= 0:
                return self._done(state, 'EMPTY_RANGE', now, symbol)
            if hi - lo > c['max_range_median'] * median(widths):
                return self._done(state, 'ASIA_RANGE_TOO_WIDE', now, symbol)
            up, dn = hi + c['break_usd'], lo - c['break_usd']
            spread = quote.ask - quote.bid
            touched = any(start <= b.time and b.time + M5_DUR <= now and (b.high + spread >= up or b.low <= dn)
                          for b in bars)
            beyond = now - start > c['chase_seconds'] and (quote.ask >= up or quote.bid <= dn)
            if touched or beyond:
                return self._done(state, 'ALREADY_BROKEN', now, symbol)
            state.update(phase='ARMED', hi=hi, lo=lo, up=up, dn=dn)

        if quote.ask >= state['up']:
            side, entry, sl = 'BUY', quote.ask, state['lo']
        elif quote.bid <= state['dn']:
            side, entry, sl = 'SELL', quote.bid, state['hi'] + (quote.ask - quote.bid)
        else:
            return None
        risk = abs(entry - sl)
        if risk <= 0:
            return self._done(state, 'INVALID_LEVELS', now, symbol, side)
        d = 1 if side == 'BUY' else -1
        state['phase'] = 'DONE'
        dg = quote.digits
        return dict(side=side, signal_reason=f"Asia range break {side} ({state['lo']}-{state['hi']})",
                    signal_time=now, trigger_price=entry,
                    initial_sl=round(sl, dg), initial_tp=round(entry + d * c['target_r'] * risk, dg),
                    session=f'{day}@ASIA', timeframe=self.timeframe,
                    entry_candle_end=float(self._at(day, c['flat'])), config_snapshot=dict(c),
                    extra=dict(signal_id=state['signal_id'], setup='ASIA_BREAK', fill_price=round(entry, dg),
                               ref_high=state['hi'], ref_low=state['lo']))
