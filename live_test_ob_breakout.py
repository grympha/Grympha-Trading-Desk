"""XAUUSD Breakout H4/M30/M5 - Swing + Order Block + Limit (spec v2, no leg-base fallback). Live Test, SIMULATED.

User spec 4 Dec 2026. Back-tested first (scratchpad ob_v2.py, NO_FALLBACK=1, M1 bars, spreads capped 30 pt
before Nov 2025): 4 years 184 trades, +23.5R, PF 1.21, 3 of 4 years positive. Small edge - paper only.

Rules (server time = New York + 7 h, the broker's GMT+2/GMT+3 clock):
  1 H4 bias: fractal 2-2 swings (valid after 2 bars to the right close), H4 bars closed by the M30 breakout
    close. Last 2 swing highs + 2 swing lows: HH+HL = BUY only, LH+LL = SELL only, else no setup. No EMA.
  2 M30 BOS: an M30 bar CLOSES beyond the last confirmed M30 swing (confirmed before that bar), bias direction.
    One BOS per swing (no earlier close beyond it). Any hour. Leg base: BUY lowest low / SELL highest high
    between the broken swing and the BOS bar.
  3 Order block: from the BOS bar back to the leg base, the last opposite-colour M30 candle. None -> no setup
    (the leg-base fallback lost in every test). BUY LIMIT at OB high, SELL LIMIT at OB low; must sit behind
    the BOS close.
  4 SL: BUY OB low - 0.2*ATR14(M30), SELL OB high + 0.2*ATR; distance >= $1. Room: nearest opposing level
    beyond the entry among H4 swings from the last 120 H4 bars, the previous server day H/L and previous
    week H/L. Room < 1.5*SL -> skip. TP distance = min(2*SL, room), no level -> 2*SL.
  5 Limit fills only 09:00-21:59 server, max 3 fills per server day, one order/position at a time.
    Expires 6 h after the BOS close. Cancelled before fill when an M5 bar closes beyond the leg base
    against the trade. After the fill: SL/TP only (kept after the session), no BE / trail.
  Position size (0.5% equity) is not modelled: Live Test measures R.

READ-ONLY: receives a ReadOnlyMarketData adapter; never calls any order API. It only RETURNS a signal dict
and appends SKIP / NO_FILL / CANCELLED records to state['_emit']. Each M30 BOS bar is handled once.
"""
from __future__ import annotations
import hashlib

from live_test_trend_pullback import server_time, wilder_atr
from live_test import config_id

M5, M30, H4 = 'M5', 'M30', 'H4'
M30_DUR, H4_DUR, M5_DUR = 1800, 14400, 300


def fractals(bars):
    """Indices of fractal 2-2 swing highs / lows (strictly above / below the 2 bars each side)."""
    sh, sl = [], []
    for k in range(2, len(bars) - 2):
        w = bars[k - 2:k + 3]
        if bars[k].high > max(b.high for i, b in enumerate(w) if i != 2):
            sh.append(k)
        if bars[k].low < min(b.low for i, b in enumerate(w) if i != 2):
            sl.append(k)
    return sh, sl


def h4_bias(h4):
    """+1 (HH+HL), -1 (LH+LL), 0 (mixed) or None (fewer than 2 confirmed highs / lows). h4 = closed bars."""
    sh, sl = fractals(h4)
    if len(sh) < 2 or len(sl) < 2:
        return None
    (h0, h1), (l0, l1) = [h4[k].high for k in sh[-2:]], [h4[k].low for k in sl[-2:]]
    if h1 > h0 and l1 > l0:
        return 1
    if h1 < h0 and l1 < l0:
        return -1
    return 0


class ObBreakoutM30:
    strategy_id = 'OB_BREAKOUT_M30'
    version = 'ob_breakout_m30@1'
    needs_market = True

    DEFAULTS = dict(
        entry_timeframe='M30', m30_lookback=800, h4_lookback=400, m5_lookback=90,
        atr_period=14, sl_atr_pad=0.2, min_sl=1.00, min_room_r=1.5, rr=2.0, room_h4_bars=120,
        fill_hour_from=9, fill_hour_to=21, max_fills_per_day=3, expiry_hours=6,
        max_late_seconds=600, max_gap_seconds=120, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        return 'OB Breakout H4/M30 limit'

    def _emit(self, state, event, **kw):
        state.setdefault('_emit', []).append(dict(event=event, **kw))

    # ---- setup on a closed M30 BOS bar --------------------------------------------------------
    def setup(self, m30, h4, digits=2):
        """The order the last M30 bar sets up, as a dict, or ('SKIP', reason, fields) / None (no BOS).
        m30: closed M30 bars, last = candidate BOS bar. h4: closed H4 bars."""
        c = self.config
        i = len(m30) - 1
        b = m30[i]
        t_close = b.time + M30_DUR
        sh, sl = fractals(m30[:i])                        # swings confirmed before bar i (k + 2 < i)
        sh = [k for k in sh if k + 2 < i]
        sl = [k for k in sl if k + 2 < i]
        cand = []
        if sh and b.close > m30[sh[-1]].high and all(x.close <= m30[sh[-1]].high for x in m30[sh[-1] + 1:i]):
            cand.append((1, sh[-1]))
        if sl and b.close < m30[sl[-1]].low and all(x.close >= m30[sl[-1]].low for x in m30[sl[-1] + 1:i]):
            cand.append((-1, sl[-1]))
        if not cand:
            return None
        if len(cand) == 2:
            return ('SKIP', 'BOS_BOTH_WAYS', dict(bos_time=t_close))
        d, j = cand[0]
        side = 'BUY' if d == 1 else 'SELL'
        f = dict(side=side, bos_time=t_close, swing_time=m30[j].time,
                 swing_price=round(m30[j].high if d == 1 else m30[j].low, digits))
        h4c = [x for x in h4 if x.time + H4_DUR <= t_close]
        bias = h4_bias(h4c)
        if bias is None:
            return ('SKIP', 'NO_H4_SWINGS', f)
        if bias != d:
            return ('SKIP', 'H4_MIXED' if bias == 0 else 'AGAINST_H4', f)
        seg = range(j + 1, i + 1)
        s0 = min(seg, key=lambda k: m30[k].low) if d == 1 else max(seg, key=lambda k: m30[k].high)
        base = m30[s0].low if d == 1 else m30[s0].high
        k = next((k for k in range(i, s0 - 1, -1)
                  if (m30[k].close < m30[k].open if d == 1 else m30[k].close > m30[k].open)), None)
        f['leg_base'] = round(base, digits)
        if k is None:
            return ('SKIP', 'NO_ORDER_BLOCK', f)
        ob = m30[k]
        entry = ob.high if d == 1 else ob.low
        if d * (b.close - entry) <= 0:
            return ('SKIP', 'OB_BEYOND_BOS_CLOSE', f)
        a = wilder_atr(m30, c['atr_period'])
        if not a:
            return None
        raw_sl = ob.low - c['sl_atr_pad'] * a if d == 1 else ob.high + c['sl_atr_pad'] * a
        risk = max(d * (entry - raw_sl), c['min_sl'])
        sl_px = entry - d * risk
        # room: opposing H4 swings (last 120 H4 bars), previous server day and previous week H/L
        since = t_close - c['room_h4_bars'] * H4_DUR
        hs, ls = fractals(h4c)
        lv = [h4c[x].high for x in hs if h4c[x].time >= since] if d == 1 else \
             [h4c[x].low for x in ls if h4c[x].time >= since]
        today = server_time(t_close).date()
        days, weeks = {}, {}
        for x in m30[:i + 1]:
            sd = server_time(x.time).date()
            wk = sd.isocalendar()[:2]
            for key, box in ((sd, days), (wk, weeks)):
                hi, lo = box.get(key, (x.high, x.low))
                box[key] = (max(hi, x.high), min(lo, x.low))
        prev_days = [k_ for k_ in days if k_ < today]
        prev_weeks = [k_ for k_ in weeks if k_ < today.isocalendar()[:2]]
        if prev_days:
            lv.append(days[max(prev_days)][0 if d == 1 else 1])
        if prev_weeks:
            lv.append(weeks[max(prev_weeks)][0 if d == 1 else 1])
        opp = [d * (x - entry) for x in lv if d * (x - entry) > 0]
        room = min(opp) if opp else None
        f.update(ob_time=ob.time, ob_high=round(ob.high, digits), ob_low=round(ob.low, digits),
                 atr=round(a, digits), room_r=round(room / risk, 2) if room else None)
        if room is not None and room < c['min_room_r'] * risk:
            return ('SKIP', 'ROOM_UNDER_1_5R', f)
        tpd = c['rr'] * risk if room is None else min(c['rr'] * risk, room)
        return dict(f, price=round(entry, digits), sl=round(sl_px, digits), tp=round(entry + d * tpd, digits),
                    expires=t_close + c['expiry_hours'] * 3600)

    # ---- main --------------------------------------------------------------------------------
    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        if market is None:
            return None
        pend = state.get('pending')
        if pend:
            return self._pending(pend, now, quote, state, symbol, market)
        if state.pop('after_fill', None):                  # first call after the filled trade closed
            state['busy_until'] = now
        try:
            m30 = market.candles(symbol, M30, c['m30_lookback'], now=now)
        except Exception as exc:
            state['_feed_note'] = f'M30 data unavailable: {exc}'
            return None
        if len(m30) < 60 or m30[-1].time == state.get('last_m30'):
            return None
        state['last_m30'] = m30[-1].time
        t_close = m30[-1].time + M30_DUR
        if now - t_close > c['max_late_seconds'] or t_close < (state.get('busy_until') or 0):
            return None                                      # restart / order or trade active at the BOS close
        try:
            h4 = market.candles(symbol, H4, c['h4_lookback'], now=now)
        except Exception as exc:
            state['_feed_note'] = f'H4 data unavailable: {exc}'
            return None
        s = self.setup(m30, h4, quote.digits)
        if s is None:
            return None
        sid = hashlib.sha1(f"{symbol}:OBM30:{int(m30[-1].time)}".encode()).hexdigest()[:16]
        if isinstance(s, tuple):
            _, reason, f = s
            self._emit(state, 'SKIP', reason=reason, signal_id=sid, symbol=symbol, epoch=now, setup='OB_BREAKOUT', **f)
            return None
        state['pending'] = dict(s, signal_id=sid, symbol=symbol, setup='OB_BREAKOUT')
        return None

    def _pending(self, p, now, quote, state, symbol, market):
        c = self.config
        buy = p['side'] == 'BUY'
        d = 1 if buy else -1
        info = {k: v for k, v in p.items() if k not in ('expires',)}
        try:
            m5 = market.candles(symbol, M5, c['m5_lookback'], now=now)
        except Exception as exc:
            state['_feed_note'] = f'M5 data unavailable: {exc}'
            m5 = []
        for b in m5:
            if b.time >= p['bos_time'] and b.time + M5_DUR <= min(now, p['expires']) and d * (b.close - p['leg_base']) < 0:
                state['pending'] = None
                state['busy_until'] = now
                self._emit(state, 'CANCELLED', reason='M5_CLOSE_BEYOND_LEG_BASE', **dict(info, epoch=now))
                return None
        if (quote.bid <= p['sl']) if buy else (quote.ask >= p['sl']):   # gapped through the stop before a fill
            state['pending'] = None
            state['busy_until'] = now
            self._emit(state, 'CANCELLED', reason='STOP_BEFORE_FILL', **dict(info, epoch=now))
            return None
        if now >= p['expires']:
            state['pending'] = None
            state['busy_until'] = now
            self._emit(state, 'NO_FILL', reason='LIMIT_EXPIRED_6H', **dict(info, epoch=now))
            return None
        st = server_time(now)
        if not c['fill_hour_from'] <= st.hour <= c['fill_hour_to']:
            return None
        day = st.strftime('%Y-%m-%d')
        fills = {k: v for k, v in (state.get('fills') or {}).items() if k >= day}
        if fills.get(day, 0) >= c['max_fills_per_day']:
            return None
        px = quote.ask if buy else quote.bid
        if not ((px <= p['price']) if buy else (px >= p['price'])):
            return None
        state['pending'] = None
        state['after_fill'] = True
        fills[day] = fills.get(day, 0) + 1
        state['fills'] = fills
        entry = min(px, p['price']) if buy else max(px, p['price'])     # a limit fills at its price or better
        extra = dict(info, fill_price=round(entry, quote.digits), limit_price=p['price'],
                     planned_rr=round(abs(p['tp'] - entry) / abs(entry - p['sl']), 2),
                     config_variant='OB limit, no leg-base fallback')
        return dict(side=p['side'],
                    signal_reason=f"OB breakout {p['side']} limit at {p['price']} (M30 BOS of {p['swing_price']}, H4 trend)",
                    signal_time=p['bos_time'], trigger_price=p['price'], entry_price=round(entry, quote.digits),
                    initial_sl=p['sl'], initial_tp=p['tp'], session=None, timeframe=self.timeframe,
                    entry_candle_end=None, config_snapshot=dict(c), extra=extra)
