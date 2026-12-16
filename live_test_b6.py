"""B6 (Ajim Big Trader Entry, "B6 Guide" study PDF): two-candle baseline breakouts on H4, traded on
the retest of the Safezone. Live Test agent, fully SIMULATED.

Formation (closed H4 candles, bodies only):
  * B6 Buy  = a bullish candle immediately followed by a bearish one; B6 Sell = bearish then bullish.
    The second candle must open at the first one's close (gap <= `gap_atr` x ATR).
  * Baseline (BL) = the first candle's close. Safezone (SZ) = first candle's open .. second candle's
    close; for a Buy it sits below the BL, for a Sell above it. S1 = the half nearer the BL, S2 =
    the far half (the guide's drawings; its text swaps the labels for T2). SZ smaller than
    `min_sz_atr` x ATR is noise and ignored.
  * The 3rd candle's body must not close beyond the BL. A later candle (4th onward, within
    `max_activation_bars`) closing beyond the BL activates it: the CS Vol.
  * CS Vol quality: bodies of the run of same-direction candles closing beyond the BL, measured in
    SZ heights. >= `min_spend` = Spending / Overspending (good); smaller = Non-Spending (ignored).
  * After activation a candle BODY closing beyond the SZ's far edge cancels the setup;
    `max_retest_bars` without an entry expires it.

Entry modes (one agent per mode, `mode` in the config):
  REJECTION        "Out 1, In 2, Out 3": price trades back into the SZ (a wick is enough) and a candle
                   in the trade direction closes its body back beyond the BL (same candle allowed)
                   -> enter at market after that close.
  REJECTION_LIMIT  the same rejection candle, but a limit order at 50% of its body (the guide's
                   refined entry zone), valid `limit_bars` H4 candles.
  BMS              Big-Medium-Small: three gap-free candles after the CS Vol run with shrinking
                   bodies, the Big one against the trade, one of them touching the BL or SZ;
                   types T1 (all against) and T3 (ends with the trade direction); T2 (alternating)
                   only when the Small closes beyond the BL. A Small closing inside S2 is the
                   guide's red flag -> skipped. Enter at market after the Small closes.

Filters: `key_levels` = the formation must sit on/near (`klvl_atr` x ATR) the previous week's open,
high, low or close (the guide's swing-trade filter); an activated opposite B6 whose SZ is within
`opposing_atr` x ATR is the guide's "ranging market" -> skipped (OPPOSING_B6).
Stops/targets: SL beyond the SZ far edge or the trigger pattern's extreme, whichever is further, plus
`sl_buffer_atr` x ATR; TP = `rr` (3) x risk; stop must be >= max(`min_sl_atr` x ATR, `min_sl_spreads`
x spread) and <= `max_sl_atr` x ATR. Time exit after `time_exit_bars` H4 candles.

Not ported (judgement calls, left out of v1): staging / clustered-SZ merging (recorded as
`staging_count` only), Vacuum Accumulation, Sequences (D1 -> H4), lower-timeframe re-entries.
READ-ONLY: a ReadOnlyMarketData (or Quant HistoricalMarket) adapter only; never an order API.
Returns a signal dict and appends SKIP / NO_FILL / CANCELLED records to state['_emit'].
These parameters are a first, testable model of the guide, not a proven rule set.
"""
from __future__ import annotations
import hashlib

from live_test import config_id

H4 = 'H4'
H4_DUR = 14400
TF_SECONDS = {'M5': 300, 'M15': 900, 'M30': 1800, 'H1': 3600, 'H4': 14400, 'D1': 86400}
WEEK = 604800
WEEK_SHIFT = 2 * 86400            # weeks run Saturday 00:00 UTC -> Saturday (the Sunday open joins its week)
MODES = ('REJECTION', 'REJECTION_LIMIT', 'BMS')
MODE_NAMES = dict(REJECTION='Rejection', REJECTION_LIMIT='Rejection limit 50%', BMS='BMS')


# --------------------------------------------------------------------------- pure scan
def atr_series(bars, period=14):
    """ATR at each bar (simple average of the last `period` true ranges up to and including it)."""
    out, trs = [], []
    for i, b in enumerate(bars):
        pc = bars[i - 1].close if i else b.open
        trs.append(max(b.high - b.low, abs(b.high - pc), abs(b.low - pc)))
        w = trs[-period:]
        out.append(sum(w) / len(w))
    return out


def week_of(t):
    return int((t - WEEK_SHIFT) // WEEK)


def weekly_levels(bars):
    """{week: (open, high, low, close)} from H4 bars (complete weeks only matter to the caller)."""
    w = {}
    for b in bars:
        k = week_of(b.time)
        if k not in w:
            w[k] = [b.open, b.high, b.low, b.close]
        else:
            x = w[k]
            x[1], x[2], x[3] = max(x[1], b.high), min(x[2], b.low), b.close
    return {k: tuple(v) for k, v in w.items()}


def _bull(b):
    return b.close > b.open


def _bear(b):
    return b.close < b.open


def _body(b):
    return abs(b.close - b.open)


def scan(bars, cfg):
    """Every B6 setup in `bars` (closed H4, oldest first) with its life cycle. Causal: each event at
    bar k only uses bars <= k. Returns [setup dict] (side, key, i, bl, near, far, sz, act, spend,
    end, end_reason, rejection=k|None, bms=[(k, type, small_zone)], key_level)."""
    n = len(bars)
    if n < 6:
        return []
    a = atr_series(bars, cfg['atr_period'])
    weeks = weekly_levels(bars)
    first_week = week_of(bars[0].time)
    setups = []
    for i in range(cfg['atr_period'], n - 3):
        b1, b2 = bars[i], bars[i + 1]
        if _bull(b1) and _bear(b2):
            side = 'BUY'
        elif _bear(b1) and _bull(b2):
            side = 'SELL'
        else:
            continue
        buy = side == 'BUY'
        d = 1 if buy else -1
        ai = a[i + 1]
        if abs(b2.open - b1.close) > cfg['gap_atr'] * ai:
            continue
        bl = b1.close
        near = max(b1.open, b2.close) if buy else min(b1.open, b2.close)
        far = min(b1.open, b2.close) if buy else max(b1.open, b2.close)
        sz = abs(near - far)
        if sz < cfg['min_sz_atr'] * ai:
            continue
        if d * (bars[i + 2].close - bl) > 0:                     # 3rd candle body closed beyond the BL
            continue
        act = None
        for j in range(i + 3, min(n, i + 3 + cfg['max_activation_bars'])):
            if d * (bars[j].close - bl) > 0:
                act = j
                break
        if act is None:
            continue
        # CS Vol run: consecutive trade-direction candles closing beyond the BL (blending)
        run_end, spend = act, 0.0
        k = act
        while k < n and d * (bars[k].close - bl) > 0 and (_bull(bars[k]) if buy else _bear(bars[k])):
            spend += _body(bars[k])
            run_end = k
            k += 1
        if k == n:                                            # the run may still be going: undecided
            continue
        spend = spend / sz if sz else 0.0
        wk = week_of(b1.time)
        lv = weeks.get(wk - 1) if wk - 1 >= first_week else None   # needs the whole previous week in view
        key_level = None
        if lv:
            lo, hi = min(b1.low, b2.low), max(b1.high, b2.high)
            tol = cfg['klvl_atr'] * ai
            for name, v in zip('OHLC', lv):
                if lo - tol <= v <= hi + tol:
                    key_level = name
                    break
        s = dict(side=side, key=f'{side}:{int(b1.time)}', i=i, bl=bl, near=near, far=far, sz=sz, mid=(near + far) / 2,
                 act=act, run_end=run_end, spend=round(spend, 2), single=round(_body(bars[act]) / sz, 2),
                 t1=_body(b2) >= _body(b1), key_level=key_level, atr=ai,
                 end=None, end_reason=None, rejection=None, bms=[], touch=None)
        if spend < cfg['min_spend']:
            s['end'], s['end_reason'] = run_end, 'NON_SPENDING'
            setups.append(s)
            continue
        gap = cfg['gap_atr'] * ai
        for k in range(run_end + 1, n):
            b = bars[k]
            if d * (b.close - far) < 0:                            # body closed beyond the far edge
                s['end'], s['end_reason'] = k, 'SZ_BROKEN'
                break
            if k - run_end > cfg['max_retest_bars']:
                s['end'], s['end_reason'] = k, 'EXPIRED'
                break
            touched = (b.low <= near) if buy else (b.high >= near)
            if touched and s['touch'] is None:
                s['touch'] = k
            if (s['rejection'] is None and s['touch'] is not None
                    and (_bull(b) if buy else _bear(b)) and d * (b.close - bl) > 0):
                s['rejection'] = k
            if k >= run_end + 3:
                B, M, S = bars[k - 2], bars[k - 1], bars[k]
                if (_body(B) > _body(M) > _body(S) > 0
                        and abs(M.open - B.close) <= gap and abs(S.open - M.close) <= gap
                        and (_bear(B) if buy else _bull(B))
                        and any(((x.low <= bl) if buy else (x.high >= bl)) for x in (B, M, S))):
                    against = (lambda x: _bear(x)) if buy else (lambda x: _bull(x))
                    pat = ''.join('A' if against(x) else 'W' for x in (B, M, S))     # A = against, W = with
                    typ = {'AAA': 'T1', 'AWA': 'T2', 'AAW': 'T3', 'AWW': 'T3'}.get(pat)
                    if typ:
                        c = S.close
                        if d * (c - bl) > 0:
                            zone = 'BEYOND_BL'
                        elif d * (c - s['mid']) >= 0:
                            zone = 'BL_S1'
                        else:
                            zone = 'S2'
                        s['bms'].append((k, typ, zone))
        setups.append(s)
    return setups


# --------------------------------------------------------------------------- agent
class B6Guide:
    strategy_id = 'B6_GUIDE'
    version = 'b6_guide@1'
    needs_market = True

    DEFAULTS = dict(
        mode='REJECTION', key_levels=False, entry_timeframe='H4', h4_lookback=240,
        atr_period=14, gap_atr=0.05, min_sz_atr=0.20, max_activation_bars=30, min_spend=0.75,
        max_retest_bars=42, klvl_atr=0.25, opposing_atr=1.0, limit_bars=6,
        sl_buffer_atr=0.10, min_sl_atr=0.30, max_sl_atr=4.0, min_sl_spreads=3.0, rr=3.0,
        # max_gap_seconds: trades last days; a quiet half hour without an M1 bar/tick is not missing data
        # for an H4 strategy (at 120 s, 60 % of the backtest trades were flagged DATA_GAP and dropped).
        time_exit_bars=42, max_late_seconds=900, max_gap_seconds=1800, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        if self.config['mode'] not in MODES:
            raise ValueError(f"B6: unknown mode {self.config['mode']!r}")
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']
        self.bar_seconds = TF_SECONDS[self.timeframe]     # the rules count candles of this timeframe

    def label(self):
        tf = '' if self.timeframe == H4 else f' {self.timeframe}'
        return f"B6{tf} · {MODE_NAMES[self.config['mode']]}" + (' · key levels' if self.config['key_levels'] else '')

    def _emit(self, state, event, **kw):
        state.setdefault('_emit', []).append(dict(event=event, **kw))

    # ---- main ----
    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        if market is None:
            return None
        pend = state.get('pending')
        if pend:
            sig = self._pending(pend, now, quote, state, symbol)
            if sig:
                return sig
        try:
            bars = market.candles(symbol, self.timeframe, c['h4_lookback'], now=now)
        except Exception as exc:
            state['_feed_note'] = f'{self.timeframe} data unavailable: {exc}'
            return None
        if len(bars) < 40 or bars[-1].time == state.get('last_h4'):
            return None
        first = state.get('last_h4') is None
        state['last_h4'] = bars[-1].time
        closed_at = bars[-1].time + self.bar_seconds
        if first or now - closed_at > c['max_late_seconds']:
            return None                                   # warm-up / restart: never trade an old candle
        setups = scan(bars, c)
        last = len(bars) - 1
        used = state.setdefault('used', {})
        for k in [k for k, t in used.items() if t < bars[0].time]:
            used.pop(k)
        trig = self._trigger(setups, bars, last)
        if not trig:
            return None
        s, extreme, extra = trig
        return self._enter(s, extreme, extra, setups, bars, last, quote, point, state, symbol, now)

    def _trigger(self, setups, bars, last):
        """(setup, pattern extreme, extra) for the freshest setup whose entry event is on the last bar."""
        mode = self.config['mode']
        best = None
        for s in setups:
            if s['end_reason'] == 'NON_SPENDING' or (s['end'] is not None and s['end'] < last):
                continue
            buy = s['side'] == 'BUY'
            if mode in ('REJECTION', 'REJECTION_LIMIT'):
                if s['rejection'] != last:
                    continue
                lo = min(b.low for b in bars[s['touch']:last + 1])
                hi = max(b.high for b in bars[s['touch']:last + 1])
                r = bars[last]
                extra = dict(trigger='REJECTION', rcs_ratio=round(abs(r.close - s['bl']) / s['sz'], 2),
                             limit_price=(r.open + r.close) / 2)
                cand = (s, lo if buy else hi, extra)
            else:
                hit = [x for x in s['bms'] if x[0] == last]
                if not hit:
                    continue
                k, typ, zone = hit[0]
                extra = dict(trigger='BMS', bms_type=typ, bms_small=zone)
                lo, hi = min(b.low for b in bars[k - 2:k + 1]), max(b.high for b in bars[k - 2:k + 1])
                cand = (s, lo if buy else hi, extra)
            if best is None or s['i'] > best[0]['i']:     # guide: prefer the freshest formation
                best = cand
        return best

    def _enter(self, s, extreme, extra, setups, bars, last, quote, point, state, symbol, now):
        c = self.config
        buy = s['side'] == 'BUY'
        d = 1 if buy else -1
        digits = quote.digits
        same = [x for x in setups if x['side'] == s['side'] and x is not s and x['end'] is None
                and x['spend'] >= c['min_spend'] and x['act'] <= last]
        fields = dict(symbol=symbol, side=s['side'], epoch=now, setup=f"B6_{c['mode']}",
                      baseline=round(s['bl'], digits), sz_near=round(s['near'], digits), sz_far=round(s['far'], digits),
                      b6_type='T1' if s['t1'] else 'T2', cs_vol_spend=s['spend'], cs_vol_single=s['single'],
                      key_level=s['key_level'], staging_count=len(same), formation_time=bars[s['i']].time, **extra)
        fields.pop('limit_price', None)

        def skip(reason, **kw):
            self._emit(state, 'SKIP', reason=reason, **fields, **kw)
            return None
        if s['key'] in state.get('used', {}):
            return skip('SETUP_USED')
        if c['mode'] == 'BMS' and extra['bms_small'] == 'S2':
            return skip('BMS_SMALL_IN_S2')
        if c['mode'] == 'BMS' and extra['bms_type'] == 'T2' and extra['bms_small'] != 'BEYOND_BL':
            return skip('BMS_T2')
        if c['key_levels'] and not s['key_level']:
            return skip('NOT_AT_KEY_LEVEL')
        a = s['atr']
        lo_s, hi_s = min(s['near'], s['far']), max(s['near'], s['far'])
        for x in setups:
            if x['side'] == s['side'] or x['spend'] < c['min_spend'] or x['act'] > last:
                continue
            if x['end'] is not None and x['end'] <= last:
                continue
            lo_x, hi_x = min(x['near'], x['far']), max(x['near'], x['far'])
            if max(lo_s, lo_x) - min(hi_s, hi_x) <= c['opposing_atr'] * a:
                return skip('OPPOSING_B6')
        far = min(s['far'], extreme) if buy else max(s['far'], extreme)
        sl = far - d * c['sl_buffer_atr'] * a
        spread = max(quote.ask - quote.bid, 0.0)
        min_sl = max(c['min_sl_atr'] * a, c['min_sl_spreads'] * spread)
        max_sl = c['max_sl_atr'] * a
        state.setdefault('used', {})[s['key']] = bars[s['i']].time
        sid = hashlib.sha1(f"{symbol}:B6:{c['mode']}:{s['key']}:{int(bars[last].time)}".encode()).hexdigest()[:16]
        if c['mode'] == 'REJECTION_LIMIT':
            price = extra['limit_price']
            risk = abs(price - sl)
            if not (min_sl <= risk <= max_sl):
                return skip('RISK_OUT_OF_BOUNDS', risk=round(risk, digits), min_risk=round(min_sl, digits))
            state['pending'] = dict(fields, signal_id=sid, price=round(price, digits), sl=round(sl, digits),
                                    tp=round(price + d * c['rr'] * risk, digits), expires=now + c['limit_bars'] * self.bar_seconds,
                                    signal_time=bars[last].time + self.bar_seconds)
            return None
        entry = quote.ask if buy else quote.bid
        risk = abs(entry - sl)
        if d * (entry - sl) <= 0 or not (min_sl <= risk <= max_sl):
            return skip('RISK_OUT_OF_BOUNDS', risk=round(risk, digits), min_risk=round(min_sl, digits))
        tp = entry + d * c['rr'] * risk
        return self._signal(fields, sid, entry, sl, tp, bars[last].time + self.bar_seconds, quote, now)

    def _pending(self, p, now, quote, state, symbol):
        """Resting limit at 50% of the rejection candle: fills when the executable price reaches it."""
        buy = p['side'] == 'BUY'
        px = quote.ask if buy else quote.bid
        base = {k: v for k, v in p.items() if k not in ('price', 'sl', 'tp', 'expires', 'signal_id', 'signal_time')}
        if (quote.bid <= p['sl']) if buy else (quote.ask >= p['sl']):
            state['pending'] = None
            self._emit(state, 'CANCELLED', reason='STOP_BEFORE_FILL', **dict(base, epoch=now))
            return None
        if (quote.bid >= p['tp']) if buy else (quote.ask <= p['tp']):
            state['pending'] = None
            self._emit(state, 'NO_FILL', reason='TARGET_BEFORE_FILL', **dict(base, epoch=now))
            return None
        if now > p['expires']:
            state['pending'] = None
            self._emit(state, 'NO_FILL', reason='LIMIT_EXPIRED', **dict(base, epoch=now))
            return None
        if (px <= p['price']) if buy else (px >= p['price']):
            state['pending'] = None
            return self._signal(dict(base, epoch=now), p['signal_id'], px, p['sl'], p['tp'], p['signal_time'], quote, now,
                                limit=p['price'])
        return None

    def _signal(self, fields, sid, entry, sl, tp, signal_time, quote, now, limit=None):
        c = self.config
        digits = quote.digits
        risk = abs(entry - sl)
        extra = dict(fields, signal_id=sid, fill_price=round(entry, digits), planned_rr=round(abs(tp - entry) / risk, 2) if risk else None,
                     config_variant=c['mode'] + ('+KLVL' if c['key_levels'] else ''))
        if limit is not None:
            extra['limit_price'] = limit
        buy = fields['side'] == 'BUY'
        how = dict(REJECTION='rejection candle back beyond', REJECTION_LIMIT='limit in the rejection candle beyond',
                   BMS=f"BMS {fields.get('bms_type')} retest of")[c['mode']]
        return dict(side=fields['side'], signal_reason=f"B6 {fields['side']}: {how} baseline {fields['baseline']} "
                                                       f"(CS Vol {fields['cs_vol_spend']}x SZ)",
                    signal_time=signal_time, trigger_price=(quote.bid + quote.ask) / 2.0,
                    initial_sl=round(sl, digits), initial_tp=round(tp, digits), session=None,
                    timeframe=self.timeframe, entry_candle_end=float(now + c['time_exit_bars'] * self.bar_seconds),
                    config_snapshot=dict(c), extra=extra)
