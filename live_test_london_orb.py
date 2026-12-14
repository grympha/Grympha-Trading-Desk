"""XAUUSD London Opening Range Breakout + Retest — test agent, fully SIMULATED (user spec, 14 Dec 2026).

  1. Opening range = high/low of the 08:00-08:30 Europe/London M5 candles (DST followed).
  2. After 08:30 an M5 candle CLOSES outside the range (breakout). Within the next 30 minutes (6 M5
     candles) a candle touches that edge and closes back on the breakout side (retest). Enter at the next
     M5 open (first quote after the retest candle closes), no later than 10:00 London. No retest, no trade.
  3. SL just beyond the opposite side of the range; TP 1.5R; time exit 2 hours after entry. 1 trade/day.
  4. Skip when the range is outside 0.65-4x M5 ATR(14) (at the range close), the spread is over 25% of
     the stop, or the stop is over 3.5x M15 ATR(14).

Registered (paused) on XAUUSD as two paper agents, BUY and SELL, with no time exit (14 Dec 2026): the 1-year tick
replay was -5.5R overall without the exit, BUY -13.5R and SELL +8.0R; Live Test checks SELL on new data.
READ-ONLY: a ReadOnlyMarketData adapter only; never an order API.
"""
from __future__ import annotations
import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

from live_test import atr, config_id

M5_DUR = 300


class LondonOrb:
    strategy_id = 'LONDON_ORB'
    version = 'london_orb@1'
    needs_market = True

    DEFAULTS = dict(
        entry_timeframe='M5', tz='Europe/London', range_start=(8, 0), range_minutes=30,
        retest_minutes=30, entry_cutoff=(10, 0), target_r=1.5, time_exit_minutes=120,
        min_range_atr=0.65, max_range_atr=4.0, atr_period=14, max_sl_m15_atr=3.5,
        max_spread_risk=0.25, sl_buffer_points=1, max_gap_seconds=120, max_positions=1,
        side=None)   # 'BUY' / 'SELL': take only that side; the day's first breakout decides, so the two
                     # side agents split the days exactly as the both-sides agent would

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        c = self.config
        exit_txt = f"{c['time_exit_minutes'] // 60} h exit" if c['time_exit_minutes'] else 'no time exit'
        return f"London ORB 08:00 + retest{' ' + c['side'] if c['side'] else ''} ({c['target_r']}R, {exit_txt})"

    def _emit(self, state, event, **kw):
        state.setdefault('_emit', []).append(dict(event=event, **kw))

    def _at(self, now, hm):
        local = datetime.fromtimestamp(now, ZoneInfo(self.config['tz']))
        return local.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0).timestamp()

    def _done(self, state, reason, now, symbol, side=None):
        self._emit(state, 'NO_FILL', reason=reason, symbol=symbol, side=side, epoch=now,
                   signal_id=state.get('signal_id'), setup='LONDON_ORB')
        state['phase'] = 'DONE'
        return None

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        day = datetime.fromtimestamp(now, ZoneInfo(c['tz'])).strftime('%Y-%m-%d')
        if state.get('day') != day:
            state.clear()
            state.update(day=day, phase='WAIT_RANGE')
        phase = state['phase']
        if phase == 'DONE' or not candles or market is None:
            return None
        r0 = self._at(now, c['range_start'])
        r1 = r0 + c['range_minutes'] * 60
        cutoff = self._at(now, c['entry_cutoff'])
        if now < r1:
            return None
        if now >= cutoff:
            return self._done(state, 'ENTRY_CUTOFF', now, symbol, state.get('side')) if phase != 'WAIT_RANGE' else None

        if phase == 'WAIT_RANGE':
            try:
                m5 = market.candles(symbol, 'M5', 80, now=now)
            except Exception as exc:
                state['_feed_note'] = f'M5 data unavailable: {exc}'
                return None
            rng = [b for b in m5 if r0 <= b.time < r1]
            if len(rng) < c['range_minutes'] // 5:
                return self._done(state, 'INCOMPLETE_RANGE', now, symbol)
            hi, lo = max(b.high for b in rng), min(b.low for b in rng)
            a = atr([b for b in m5 if b.time < r1][-(c['atr_period'] + 1):], c['atr_period'])
            state['signal_id'] = hashlib.sha1(f'{symbol}:LORB:{day}'.encode()).hexdigest()[:16]
            if not a or not c['min_range_atr'] <= (hi - lo) / a <= c['max_range_atr']:
                return self._done(state, 'RANGE_SIZE', now, symbol)
            state.update(phase='WAIT_BREAK', hi=hi, lo=lo, last_m5=r1 - M5_DUR)
            return None

        last = candles[-1]
        if phase in ('WAIT_BREAK', 'WAIT_RETEST') and last.time > state['last_m5']:
            for b in [b for b in candles if b.time > state['last_m5']]:
                state['last_m5'] = b.time
                if state['phase'] == 'WAIT_BREAK':
                    if b.close > state['hi'] or b.close < state['lo']:
                        state.update(phase='WAIT_RETEST', side='BUY' if b.close > state['hi'] else 'SELL',
                                     break_time=b.time)
                elif b.time > state['break_time'] + c['retest_minutes'] * 60:
                    return self._done(state, 'RETEST_TIMEOUT', now, symbol, state['side'])
                elif state['side'] == 'BUY' and b.low <= state['hi'] < b.close or \
                        state['side'] == 'SELL' and b.high >= state['lo'] > b.close:
                    state.update(phase='ARMED', retest_time=b.time)
                    break
            if state['phase'] != 'ARMED':
                return None

        if state['phase'] != 'ARMED':
            return None
        if c['side'] and state['side'] != c['side']:
            return self._done(state, 'OTHER_SIDE', now, symbol, state['side'])
        buy = state['side'] == 'BUY'
        entry = quote.ask if buy else quote.bid
        buf = c['sl_buffer_points'] * point
        sl = state['lo'] - buf if buy else state['hi'] + buf
        risk = (entry - sl) if buy else (sl - entry)
        if risk <= 0:
            return self._done(state, 'INVALID_LEVELS', now, symbol, state['side'])
        if quote.ask - quote.bid > c['max_spread_risk'] * risk:
            return self._done(state, 'SPREAD_OVER_25PCT_OF_STOP', now, symbol, state['side'])
        try:
            a15 = atr(market.candles(symbol, 'M15', c['atr_period'] + 1, now=now), c['atr_period'])
        except Exception:
            a15 = None
        if not a15 or risk > c['max_sl_m15_atr'] * a15:
            return self._done(state, 'STOP_TOO_WIDE', now, symbol, state['side'])
        tp = entry + c['target_r'] * risk if buy else entry - c['target_r'] * risk
        state['phase'] = 'DONE'
        d = quote.digits
        return dict(side=state['side'], signal_reason=f"London ORB break+retest {state['side']}",
                    signal_time=state['retest_time'], trigger_price=entry,
                    initial_sl=round(sl, d), initial_tp=round(tp, d), session=f'{day}@LDN0800',
                    timeframe=self.timeframe,
                    entry_candle_end=float(now + c['time_exit_minutes'] * 60) if c['time_exit_minutes'] else None,
                    config_snapshot=dict(self.config),
                    extra=dict(signal_id=state['signal_id'], setup='LONDON_ORB', fill_price=round(entry, d),
                               ref_high=state['hi'], ref_low=state['lo'], sweep_time=state['break_time']))
