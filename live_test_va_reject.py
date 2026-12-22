"""XAUUSD FRVP Value Area Rejection v1.0 — test agent, fully SIMULATED (user's SOP, 22 Dec 2026).

  1. Profile = bid quote ticks 08:00-08:30 Europe/London (DST followed), one count per tick, $0.25 rows.
     POC = busiest row (lower on ties), centre price. Value area grows from the POC one row at a time,
     taking the busier neighbour (lower on ties), until >= 70% of ticks. Frozen for the session.
  2. Scan closed M5 candles opened 08:30-09:55 London. BUY: low < VAL, VAL < close < VAH, close > open,
     close < POC. SELL: high > VAH, VAL < close < VAH, close < open, close > POC. The first pattern
     consumes the day, whether it trades or fails a gate.
  3. Enter on the first quote up to 60 s after the next M5 open. SL = candle extreme -/+ 0.05 x M5 ATR14.
     Gates: risk >= max(0.75 x M5 ATR, 3 x spread), risk <= 3.5 x M15 ATR, spread <= 25% of risk,
     spread taken as max($0.18, spread now). No entry at/through the POC.
  4. Half closes at the POC (partial), the rest at the opposite value edge; same stop, no break-even;
     120-minute time exit.

Tick test (22 Dec 2026): the SOP's Aug-Dec 2026 window reproduces +5.92R/34 exactly, but 2023-2026 is
-47.3R/302 (2023 -24.9, 2024 -17.6, 2025 -12.0, 2026 +7.2). Paper agent at the user's request, to watch it
forward. READ-ONLY: a ReadOnlyMarketData adapter only; never an order API.
"""
from __future__ import annotations
import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

from live_test import atr, config_id

M5_DUR = 300


def value_area(bids, point, bin_points=25, va_pct=0.70):
    """(POC, VAL, VAH) of bid ticks counted into `bin_points`-wide rows, the SOP's way."""
    rows = [int(round(b / point)) // bin_points for b in bids]
    lo = min(rows)
    cnt = [0] * (max(rows) - lo + 1)
    for r in rows:
        cnt[r - lo] += 1
    poc = cnt.index(max(cnt))                    # first = lowest price on ties
    i0 = i1 = poc
    got, need = cnt[poc], va_pct * len(rows)
    while got < need:
        dn = cnt[i0 - 1] if i0 > 0 else -1
        up = cnt[i1 + 1] if i1 + 1 < len(cnt) else -1
        if dn >= up:
            i0 -= 1
            got += dn
        else:
            i1 += 1
            got += up
    step = bin_points * point
    return (lo + poc + 0.5) * step, (lo + i0) * step, (lo + i1 + 1) * step


class VaReject:
    strategy_id = 'FRVP_VA_REJECT'
    version = 'va_reject@1'
    needs_market = True
    tick_lookback_seconds = 2400     # Quant replay keeps this much tick history for the 30-minute profile

    DEFAULTS = dict(
        entry_timeframe='M5', tz='Europe/London', range_start=(8, 0), range_minutes=30, last_signal=(9, 55),
        bin_points=25, va_pct=0.70, min_ticks=50, max_gap_seconds=60, atr_period=14, sl_atr_buffer=0.05,
        min_risk_atr=0.75, min_risk_spread=3.0, max_risk_m15_atr=3.5, max_spread_risk=0.25, min_spread=0.18,
        fill_window_seconds=60, partial_fraction=0.5, time_exit_minutes=120, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        return 'FRVP Value Area Rejection (London 08:00, $%.2f rows)' % (self.config['bin_points'] / 100)

    def _emit(self, state, event, **kw):
        state.setdefault('_emit', []).append(dict(event=event, **kw))

    def _at(self, now, hm):
        local = datetime.fromtimestamp(now, ZoneInfo(self.config['tz']))
        return local.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0).timestamp()

    def _done(self, state, reason, now, symbol, side=None):
        self._emit(state, 'NO_FILL', reason=reason, symbol=symbol, side=side, epoch=now,
                   signal_id=state.get('signal_id'), setup='VA_REJECT')
        state['phase'] = 'DONE'
        return None

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        day = datetime.fromtimestamp(now, ZoneInfo(c['tz'])).strftime('%Y-%m-%d')
        if state.get('day') != day:
            state.clear()
            state.update(day=day, phase='WAIT_PROFILE')
        if state['phase'] == 'DONE' or market is None:
            return None
        r0 = self._at(now, c['range_start'])
        r1 = r0 + c['range_minutes'] * 60
        last_open = self._at(now, c['last_signal'])
        if now < r1:
            return None

        if state['phase'] == 'WAIT_PROFILE':
            if now > last_open + 2 * M5_DUR:
                return None                          # bot started after the window: nothing to do today
            state['signal_id'] = hashlib.sha1(f'{symbol}:VAREJ:{day}'.encode()).hexdigest()[:16]
            try:
                ticks = market.ticks(symbol, r0, r1)
            except Exception as exc:
                return self._done(state, f'DATA_UNVERIFIED ticks: {exc}'[:80], now, symbol)
            ticks = [t for t in ticks if r0 <= t[0] < r1]
            if len(ticks) < c['min_ticks']:
                return self._done(state, 'DATA_UNVERIFIED FEW_TICKS', now, symbol)
            times = [r0] + [t[0] for t in ticks] + [r1]
            if max(b - a for a, b in zip(times, times[1:])) > c['max_gap_seconds']:
                return self._done(state, 'DATA_UNVERIFIED TICK_GAP', now, symbol)
            poc, val, vah = value_area([t[1] for t in ticks], point, c['bin_points'], c['va_pct'])
            state.update(phase='WAIT_REJECTION', poc=poc, val=val, vah=vah, last_m5=r1 - M5_DUR)

        if state['phase'] == 'WAIT_REJECTION':
            for b in [b for b in (candles or []) if b.time > state['last_m5']]:
                state['last_m5'] = b.time
                if b.time > last_open:
                    return self._done(state, 'NO_SETUP', now, symbol)
                val, vah, poc = state['val'], state['vah'], state['poc']
                if b.low < val < b.close < vah and b.close > b.open and b.close < poc:
                    side = 'BUY'
                elif b.high > vah and val < b.close < vah and b.close < b.open and b.close > poc:
                    side = 'SELL'
                else:
                    continue
                try:
                    m5 = market.candles(symbol, 'M5', 80, now=now)
                except Exception:
                    m5 = candles
                a5 = atr([x for x in m5 if x.time <= b.time][-(c['atr_period'] + 1):], c['atr_period'])
                state.update(phase='PATTERN_FOUND', side=side, sig_time=b.time, a5=a5,
                             sl=(b.low - c['sl_atr_buffer'] * a5) if side == 'BUY' and a5 else
                             (b.high + c['sl_atr_buffer'] * a5) if a5 else None)
                break
            if state['phase'] == 'WAIT_REJECTION':
                if now >= last_open + 2 * M5_DUR:
                    return self._done(state, 'NO_SETUP', now, symbol)
                return None

        # PATTERN_FOUND: fill on the first quote within 60 s of the next M5 open.
        side, open_t = state['side'], state['sig_time'] + M5_DUR
        if now < open_t:
            return None
        if now > open_t + c['fill_window_seconds']:
            return self._done(state, 'LATE_QUOTE', now, symbol, side)
        if not state['a5'] or state['sl'] is None:
            return self._done(state, 'NO_ATR', now, symbol, side)
        buy = side == 'BUY'
        sl = state['sl']
        spread = max(c['min_spread'], quote.ask - quote.bid)
        est = (quote.bid - sl) if buy else (sl - quote.bid)
        try:
            a15 = atr(market.candles(symbol, 'M15', c['atr_period'] + 1, now=now), c['atr_period'])
        except Exception:
            a15 = None
        if est < max(c['min_risk_atr'] * state['a5'], c['min_risk_spread'] * spread):
            return self._done(state, 'RISK_TOO_SMALL', now, symbol, side)
        if not a15 or est > c['max_risk_m15_atr'] * a15:
            return self._done(state, 'STOP_TOO_WIDE', now, symbol, side)
        if spread > c['max_spread_risk'] * est:
            return self._done(state, 'SPREAD_OVER_25PCT_OF_STOP', now, symbol, side)
        entry = quote.ask if buy else quote.bid
        poc, tp2 = state['poc'], (state['vah'] if buy else state['val'])
        if (poc - entry if buy else entry - poc) <= 0 or (entry - sl if buy else sl - entry) <= 0:
            return self._done(state, 'ENTRY_PAST_TARGET', now, symbol, side)
        state['phase'] = 'DONE'
        d = quote.digits
        return dict(side=side, signal_reason=f'FRVP VA rejection {side} (VAL {state["val"]:.2f} / POC {poc:.2f} / '
                                             f'VAH {state["vah"]:.2f})',
                    signal_time=state['sig_time'], trigger_price=entry,
                    initial_sl=round(sl, d), initial_tp=round(tp2, d), session=f'{day}@LDN0800',
                    timeframe=self.timeframe, entry_candle_end=float(open_t + c['time_exit_minutes'] * 60),
                    config_snapshot=dict(self.config),
                    extra=dict(signal_id=state['signal_id'], setup='VA_REJECT', fill_price=round(entry, d),
                               partial_price=round(poc, d), partial_fraction=c['partial_fraction'],
                               ref_high=state['vah'], ref_low=state['val'], target_level=round(poc, d)))
