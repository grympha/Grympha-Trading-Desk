"""XAUUSD ORB + FRVP POC pullback — test agent, fully SIMULATED (user's idea from the ORB Supply/Demand
indicator v3, 23 Dec 2026). Broker server time = the bot's epoch + session_utc_offset_hours (2, the same
fixed offset market_data uses for every bar and tick, so server hours line up all year).

  1. Asia range 00:00-06:00 server: volume profile of bid ticks (one count per tick), 60 rows over the range,
     value area 70% -> POC / VAH / VAL. Skip the day when the range is outside $10-80 (1000-8000 points).
  2. 07:00-17:00: the first closed M5 candle above VAH sets a BUY (below VAL a SELL).
  3. Entry = price back at the POC (ask <= POC for a buy, bid >= POC for a sell) within 30 M5 candles after the
     breakout candle, like a limit order at the POC. SL = VAL - $0.60 (buy) / VAH + $0.60 (sell), TP 2R,
     flat 23:00 server. One trade a day. Skip if risk < $1.00.

Tick test 2023-2026 (scratchpad orb_frvp_ticks.py): +33.4R / 195 trades, 41% win, DD 18R; 2023 +1.9, 2024 +1.4,
2025 +23.8, 2026 +6.3 — mostly one year, so it runs as a paper agent first.
READ-ONLY: a ReadOnlyMarketData adapter only; never an order API.
"""
from __future__ import annotations
import hashlib
from collections import Counter
from datetime import datetime, timezone

from live_test import config_id

M5_DUR = 300
def server_day(now, offset_hours=2):
    """(server date string, epoch of 00:00 server) for a bot epoch (server wall time - offset_hours)."""
    off = offset_hours * 3600
    start = (now + off) // 86400 * 86400 - off
    return datetime.fromtimestamp(start + off, timezone.utc).strftime('%Y-%m-%d'), start


def tick_profile(bids, rows=60, va_pct=0.70):
    """(POC, VAH, VAL, low, high) of bid prices counted into `rows` equal rows over their range."""
    lo, hi = min(bids), max(bids)
    if hi <= lo:
        return None
    step = (hi - lo) / rows
    cnt = [0] * rows
    for b in bids:
        cnt[min(rows - 1, int((b - lo) / step))] += 1
    p = cnt.index(max(cnt))
    up = dn = p
    got, need = cnt[p], va_pct * len(bids)
    while got < need:
        vu = cnt[up + 1] if up < rows - 1 else -1
        vd = cnt[dn - 1] if dn > 0 else -1
        if vu >= vd:
            up += 1
            got += vu
        else:
            dn -= 1
            got += vd
    return lo + step * (p + .5), lo + step * (up + 1), lo + step * dn, lo, hi


class OrbFrvp:
    strategy_id = 'ORB_FRVP_POC'
    version = 'orb_frvp@1'
    needs_market = True

    DEFAULTS = dict(entry_timeframe='M5', session_utc_offset_hours=2, range_hours=(0, 6), window_hours=(7, 17), flat_hour=23, rows=60,
                    va_pct=0.70, min_range_points=1000, max_range_points=8000, pullback_bars=30,
                    sl_buffer_points=60, min_risk_points=100, target_r=2.0, min_ticks=100, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']
        self._acc = {}        # day -> [bids] for the Asia range; kept in memory, not in the saved state

    def label(self):
        return 'ORB + FRVP: break VAH/VAL, entry at POC (%gR)' % self.config['target_r']

    def _emit(self, state, event, **kw):
        state.setdefault('_emit', []).append(dict(event=event, **kw))

    def _done(self, state, reason, now, symbol, side=None):
        self._emit(state, 'NO_FILL', reason=reason, symbol=symbol, side=side, epoch=now,
                   signal_id=state.get('signal_id'), setup='ORB_FRVP')
        state['phase'] = 'DONE'
        return None

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        day, d0 = server_day(now, c['session_utc_offset_hours'])
        if state.get('day') != day:
            state.clear()
            state.update(day=day, phase='WAIT_RANGE')
            self._acc = {day: [], '_last': None, '_first': None}
        if state['phase'] == 'DONE' or market is None:
            return None
        r0, r1 = d0 + c['range_hours'][0] * 3600, d0 + c['range_hours'][1] * 3600
        w0, w1 = d0 + c['window_hours'][0] * 3600, d0 + c['window_hours'][1] * 3600

        if state['phase'] == 'WAIT_RANGE':
            acc = self._acc.setdefault(day, [])
            if now <= r1 + 60:                     # collect the range's ticks as they arrive
                start = max(r0, self._acc.get('_last') or r0)
                try:
                    for t, b, _ in market.ticks(symbol, start, min(now, r1)):
                        if r0 <= t < r1:
                            acc.append(b)
                            self._acc['_first'] = self._acc.get('_first') or t
                except Exception:
                    pass
                self._acc['_last'] = min(now, r1)
            if now < r1:
                return None
            first = self._acc.get('_first')
            if not acc or first is None or first > r0 + 3900:   # started late (gold opens ~01:00): read it all
                try:
                    acc = [b for t, b, _ in market.ticks(symbol, r0 - 1, r1) if r0 <= t < r1]
                except Exception as exc:
                    return self._done(state, f'DATA_UNVERIFIED ticks: {exc}'[:80], now, symbol)
            self._acc = {}
            state['signal_id'] = hashlib.sha1(f'{symbol}:ORBFRVP:{day}'.encode()).hexdigest()[:16]
            if len(acc) < c['min_ticks']:
                return self._done(state, 'DATA_UNVERIFIED FEW_TICKS', now, symbol)
            prof = tick_profile(acc, c['rows'], c['va_pct'])
            if prof is None:
                return self._done(state, 'FLAT_RANGE', now, symbol)
            poc, vah, val, lo, hi = prof
            if not c['min_range_points'] <= (hi - lo) / point <= c['max_range_points']:
                return self._done(state, 'RANGE_SIZE', now, symbol)
            state.update(phase='WAIT_BREAK', poc=poc, vah=vah, val=val, last_m5=w0 - M5_DUR)

        if state['phase'] == 'WAIT_BREAK':
            for b in [b for b in (candles or []) if b.time > state['last_m5']]:
                state['last_m5'] = b.time
                if b.time < w0:
                    continue
                if b.time >= w1:
                    return self._done(state, 'NO_BREAK', now, symbol)
                if b.close > state['vah'] or b.close < state['val']:
                    state.update(phase='WAIT_POC', side='BUY' if b.close > state['vah'] else 'SELL',
                                 break_time=b.time, deadline=b.time + (c['pullback_bars'] + 1) * M5_DUR)
                    break
            if state['phase'] == 'WAIT_BREAK':
                if now >= w1 + M5_DUR:
                    return self._done(state, 'NO_BREAK', now, symbol)
                return None

        # WAIT_POC: limit-style entry when price is back at the POC.
        side, buy, poc = state['side'], state['side'] == 'BUY', state['poc']
        if now > state['deadline']:
            return self._done(state, 'PULLBACK_TIMEOUT', now, symbol, side)
        if not ((quote.ask <= poc) if buy else (quote.bid >= poc)):
            return None
        entry = quote.ask if buy else quote.bid
        buf = c['sl_buffer_points'] * point
        sl = state['val'] - buf if buy else state['vah'] + buf
        risk = (entry - sl) if buy else (sl - entry)
        if risk < c['min_risk_points'] * point:
            return self._done(state, 'RISK_TOO_SMALL', now, symbol, side)
        tp = entry + c['target_r'] * risk if buy else entry - c['target_r'] * risk
        state['phase'] = 'DONE'
        d = quote.digits
        return dict(side=side, signal_reason=f"ORB+FRVP {side}: broke {'VAH' if buy else 'VAL'}, back at POC {poc:.2f}",
                    signal_time=state['break_time'], trigger_price=entry,
                    initial_sl=round(sl, d), initial_tp=round(tp, d), session=f'{day}@SRV0000',
                    timeframe=self.timeframe, entry_candle_end=float(d0 + c['flat_hour'] * 3600),
                    config_snapshot=dict(self.config),
                    extra=dict(signal_id=state['signal_id'], setup='ORB_FRVP', fill_price=round(entry, d),
                               ref_high=round(state['vah'], d), ref_low=round(state['val'], d),
                               target_level=round(poc, d), sweep_time=state['break_time']))
