"""BOE Scalp (4H bias -> 15m IRL -> 1m entry) — a Live Test test agent (fully SIMULATED).

From a ChartTactix "BOE scalping framework" guide (6 Dec 2026). SELL shown, BUY mirrors:
  1. 4H bias: the last closed H4 candle swept the previous candle's high and closed back below it,
     with a long upper wick (>= rej_wick_frac of its range). Bias lasts bias_h4_bars H4 candles and
     ends early if an H4 candle closes above the rejection high.
  2. 15m order flow: a bearish M15 FVG (the "IRL") that formed after the bias candle closed, still
     not closed through. Price retraces into it -> the setup is armed.
  3. 1m entry: after the arm, a closed M1 candle that reaches the zone sweeps a confirmed M1 swing high
     and closes back below it; then an
     M1 close below the last M1 swing low before the sweep (market structure shift); a bearish M1
     FVG formed after the sweep -> limit at the FVG midpoint.
  4. SL beyond the sweep extreme (+1 pip on FX, sl_buffer_atr x M1 ATR elsewhere); TP at reward_rr R.
     Skipped when the stop is under min_stop_spreads x the spread.

READ-ONLY: never calls an order API; it only returns a signal dict for the engine's Simulator.
"""
from __future__ import annotations

from live_test import atr, config_id, swing_points

_DUR = {'M1': 60, 'M15': 900, 'H4': 14400}


class BoeScalp:
    strategy_id = 'BOE_SCALP_M1'
    version = 'boe_scalp_m1@1'
    needs_market = True

    DEFAULTS = dict(
        entry_timeframe='M1',
        rej_wick_frac=0.5,            # H4 rejection: wick beyond the body >= this share of the range
        bias_h4_bars=6,               # bias lasts this many H4 candles after the rejection candle
        m15_lookback=96,
        m1_pivot_left=2, m1_pivot_right=2,
        sweep_to_mss_bars=20,         # M1 bars from the sweep to the structure shift
        mss_to_fvg_bars=3,            # the FVG must be confirmed by the MSS bar + this many bars
        fvg_to_entry_bars=15,         # M1 bars allowed for the retrace fill
        sl_buffer_pips=1.0,           # FX (3/5-digit) buffer beyond the sweep extreme
        sl_buffer_atr=0.25,           # non-FX buffer: x M1 ATR
        min_stop_spreads=3.0,
        reward_rr=2.0,
        max_gap_seconds=120, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        return f"BOE Scalp (4H bias · 15m IRL · 1m · {self.config['reward_rr']:g}R)"

    # ---- helpers -----------------------------------------------------------
    def _emit(self, state, event, **kw):
        state.setdefault('_emit', []).append(dict(event=event, **kw))

    def _h4_bias(self, h4):
        """(side, candle) from the last closed H4 candle, or None."""
        if len(h4) < 2:
            return None
        prev, last = h4[-2], h4[-1]
        rng = last.high - last.low
        if rng <= 0:
            return None
        upper = last.high - max(last.open, last.close)
        lower = min(last.open, last.close) - last.low
        frac = self.config['rej_wick_frac']
        if last.high > prev.high and last.close < prev.high and upper >= frac * rng:
            return 'SELL', last
        if last.low < prev.low and last.close > prev.low and lower >= frac * rng:
            return 'BUY', last
        return None

    @staticmethod
    def _m15_zone(m15, side, after):
        """Most recent M15 FVG in the bias direction whose candle-1 opened at/after `after` and that no
        later M15 candle closed through. Returns (lower, upper, c3_time) or None."""
        for k in range(len(m15) - 1, 1, -1):
            c1, c3 = m15[k - 2], m15[k]
            if c1.time < after:
                break
            if side == 'SELL' and c3.high < c1.low:
                lo, hi = c3.high, c1.low
            elif side == 'BUY' and c3.low > c1.high:
                lo, hi = c1.high, c3.low
            else:
                continue
            later = m15[k + 1:]
            if side == 'SELL' and any(b.close > hi for b in later):
                continue
            if side == 'BUY' and any(b.close < lo for b in later):
                continue
            return lo, hi, c3.time
        return None

    def _buffer(self, quote, m1):
        if quote.digits in (3, 5):
            return self.config['sl_buffer_pips'] * 10 * quote.point
        a = atr(m1, 14)
        return self.config['sl_buffer_atr'] * a if a else None

    # ---- main --------------------------------------------------------------
    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        if not candles or market is None:
            return None
        # 4H bias: refreshed once per new H4 candle.
        try:
            h4 = market.candles(symbol, 'H4', 4, now=now)
        except Exception as exc:
            state['_feed_note'] = f'H4 data unavailable: {exc}'
            return None
        if h4 and h4[-1].time != state.get('h4_time'):
            state['h4_time'] = h4[-1].time
            b = self._h4_bias(h4)
            if b:
                side, bar = b
                state['bias'] = dict(side=side, bar_time=bar.time, extreme=bar.high if side == 'SELL' else bar.low,
                                     expires=bar.time + (c['bias_h4_bars'] + 1) * _DUR['H4'])
                state['setup'] = None
            elif state.get('bias'):
                bias, last = state['bias'], h4[-1]
                broken = last.close > bias['extreme'] if bias['side'] == 'SELL' else last.close < bias['extreme']
                if broken:
                    state['bias'] = state['setup'] = None
        bias = state.get('bias')
        if not bias or now >= bias['expires']:
            state['bias'] = state['setup'] = None
            return None
        side = bias['side']
        st = state.get('setup') or {}

        # 15m zone: refreshed once per new M15 candle.
        try:
            m15 = market.candles(symbol, 'M15', c['m15_lookback'], now=now)
        except Exception as exc:
            state['_feed_note'] = f'M15 data unavailable: {exc}'
            return None
        if m15 and m15[-1].time != state.get('m15_time'):
            state['m15_time'] = m15[-1].time
            zone = self._m15_zone(m15, side, bias['bar_time'] + _DUR['H4'])
            if zone is None or (st.get('zone') and tuple(st['zone']) != zone):
                st = {}
            if zone and zone[2] not in state.get('used_zones', []):
                st.setdefault('zone', list(zone))
            state['setup'] = st or None
        if not st.get('zone'):
            return None
        lo, hi, ztime = st['zone']
        ref = (quote.bid + quote.ask) / 2.0

        if not st.get('armed'):
            if lo <= ref <= hi:
                st['armed'] = now
                state['setup'] = st
            return None

        new_bar = candles[-1].time != st.get('m1_time')
        if new_bar:
            st['m1_time'] = candles[-1].time
            last = candles[-1]
            highs, lows = swing_points(candles, c['m1_pivot_left'], c['m1_pivot_right'])
            phase = st.get('phase', 'WAIT')
            if phase == 'WAIT':                               # look for the 1m sweep
                if side == 'SELL':
                    hit = next((p for p in reversed(highs) if p[2] < last.time and last.high > p[1] >= last.close), None)
                    prior = [p for p in lows if p[2] < last.time]
                else:
                    hit = next((p for p in reversed(lows) if p[2] < last.time and last.low < p[1] <= last.close), None)
                    prior = [p for p in highs if p[2] < last.time]
                reached = (last.high >= lo) if side == 'SELL' else (last.low <= hi)   # the sweep tags the 15m zone
                if hit and prior and reached and last.time + _DUR['M1'] > st['armed']:
                    st.update(phase='SWEPT', sweep_time=last.time, mss_level=prior[-1][1],
                              extreme=last.high if side == 'SELL' else last.low)
            elif phase == 'SWEPT':
                beyond = last.high > st['extreme'] if side == 'SELL' else last.low < st['extreme']
                bars = sum(1 for b in candles if b.time > st['sweep_time'])
                if beyond or bars > c['sweep_to_mss_bars']:
                    st['phase'] = 'WAIT'
                elif (last.close < st['mss_level']) if side == 'SELL' else (last.close > st['mss_level']):
                    st.update(phase='MSS', mss_time=last.time)
            if st.get('phase') == 'MSS':
                fv = None
                for k in range(len(candles) - 1, 1, -1):
                    c1, c3 = candles[k - 2], candles[k]
                    if c1.time < st['sweep_time']:
                        break
                    if side == 'SELL' and c3.high < c1.low:
                        fv = (c3.high, c1.low, c3.time)
                    elif side == 'BUY' and c3.low > c1.high:
                        fv = (c1.high, c3.low, c3.time)
                    if fv:
                        break
                if fv:
                    st.update(phase='FVG', fvg=list(fv), mid=(fv[0] + fv[1]) / 2.0)
                elif sum(1 for b in candles if b.time > st['mss_time']) > c['mss_to_fvg_bars']:
                    st['phase'] = 'WAIT'
            elif st.get('phase') == 'FVG':
                beyond = last.high > st['extreme'] if side == 'SELL' else last.low < st['extreme']
                if beyond or sum(1 for b in candles if b.time > st['fvg'][2]) > c['fvg_to_entry_bars']:
                    st['phase'] = 'WAIT'
            state['setup'] = st

        if st.get('phase') != 'FVG':
            return None
        mid = st['mid']
        filled = quote.bid >= mid if side == 'SELL' else quote.ask <= mid
        if not filled:
            return None
        entry = quote.bid if side == 'SELL' else quote.ask
        buf = self._buffer(quote, candles)
        if buf is None:
            return None
        sl = st['extreme'] + buf if side == 'SELL' else st['extreme'] - buf
        risk = abs(entry - sl)
        spread = quote.ask - quote.bid
        if (sl <= entry if side == 'SELL' else sl >= entry) or risk < c['min_stop_spreads'] * spread:
            self._emit(state, 'NO_FILL', reason='STOP_TOO_TIGHT', symbol=symbol, side=side, epoch=now)
            st['phase'] = 'WAIT'
            state['setup'] = st
            return None
        tp = entry - c['reward_rr'] * risk if side == 'SELL' else entry + c['reward_rr'] * risk
        state.setdefault('used_zones', []).append(ztime)
        state['used_zones'] = state['used_zones'][-20:]
        state['setup'] = None
        extra = dict(fill_price=round(entry, quote.digits), config_variant='BOE',
                     h4_bias_time=bias['bar_time'], m15_zone=[round(lo, quote.digits), round(hi, quote.digits)],
                     sweep_time=st['sweep_time'], sweep_extreme=st['extreme'],
                     fvg_low=st['fvg'][0], fvg_high=st['fvg'][1])
        return dict(side=side, signal_reason=f"4H rejection -> 15m IRL -> 1m sweep+MSS+FVG -> {side}",
                    signal_time=st['sweep_time'], trigger_price=mid,
                    initial_sl=round(sl, quote.digits), initial_tp=round(tp, quote.digits),
                    session=None, timeframe=self.timeframe, entry_candle_end=None,
                    config_snapshot=dict(self.config), extra=extra)
