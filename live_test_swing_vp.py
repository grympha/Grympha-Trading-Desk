"""XAUUSD H4 VWAP + swing-leg volume profile, pullback to POC — test agent, fully SIMULATED (user's SOP, 23 Dec 2026).

On every closed H4 candle:
  * swings = 3-candle fractals (confirmed 3 candles later). A swing high confirmed after a swing low makes a BUY
    leg (low -> high); a swing low after a swing high a SELL leg. The newest leg replaces the old one.
  * leg profile: M1 bars from the leg's first to last H4 candle, each bar spread evenly over its high-low
    (bars carry no volume; the 4-year test gave the same result with or without tick volume), 60 rows, VA 70%.
    Legs smaller than ATR(14) are ignored.
  * entry: a later candle (within 20) trades back to the POC and closes in the trade direction past the POC and
    on the right side of the weekly VWAP (M1 typical price, from Monday 00:00 server) -> enter at market.
    The leg dies if price breaks its start (swing low for a buy) or passes its end (swing high).
  * SL = swing low - 0.1 ATR (buy; sell mirrors), TP 2R. Skip if risk < 3 x spread.
Test 2023-26 (scratchpad swing_vp.py, M1 exits, overlapping trades allowed): +30.9R / 108 trades, 45% win,
DD 9.9R; 2024 -8R. Live Test holds one trade at a time. Exempt from the Friday weekend close
(weekend_close keep_open_strategies, like B6): with the close, a 2-year replay fell to +2.3R / 43 trades.
READ-ONLY: a ReadOnlyMarketData adapter only; never an order API.
"""
from __future__ import annotations

from live_test import config_id

H4, M15 = 14400, 900


def leg_profile(bars, rows=60, va_pct=0.70):
    """(POC, VAH, VAL) of M1 bars, each spread evenly over its high-low range."""
    if len(bars) < 5:
        return None
    lo, hi = min(b.low for b in bars), max(b.high for b in bars)
    step = (hi - lo) / rows
    if step <= 0:
        return None
    vol = [0.0] * rows
    for b in bars:
        a, z = min(rows - 1, int((b.low - lo) / step)), min(rows - 1, int((b.high - lo) / step))
        w = 1.0 / (z - a + 1)
        for r in range(a, z + 1):
            vol[r] += w
    p = vol.index(max(vol))
    up = dn = p
    got, need = vol[p], va_pct * sum(vol)
    while got < need:
        vu = vol[up + 1] if up < rows - 1 else -1
        vd = vol[dn - 1] if dn > 0 else -1
        if vu >= vd:
            up += 1
            got += vu
        else:
            dn -= 1
            got += vd
    return lo + step * (p + .5), lo + step * (up + 1), lo + step * dn


class SwingVp:
    strategy_id = 'XAU_SWING_VP_H4'
    version = 'swing_vp@1'
    needs_market = True
    bar_seconds = H4
    vwap_days = 7              # VWAP restarts every Monday
    tag = 'SWVP'

    DEFAULTS = dict(entry_timeframe='H4', session_utc_offset_hours=2, pivot=3, atr_len=14, expire_bars=20,
                    sl_atr_buffer=0.1, target_r=2.0, min_risk_spreads=3, h4_bars=120, max_late_seconds=900,
                    max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']
        self._profiles = {}

    def label(self):
        return 'Swing VP H4: VWAP side, pullback to leg POC (%gR)' % self.config['target_r']

    def _scan(self, h4, m1, off):
        """The setup machine over the H4 bars; returns (side, leg start, leg end, POC) if the LAST bar is an entry."""
        c, N = self.config, self.config['pivot']
        tr = [max(b.high, a.close) - min(b.low, a.close) for a, b in zip(h4, h4[1:])]
        times = [b.time for b in m1]

        def m1_between(t0, t1):
            import bisect
            return m1[bisect.bisect_left(times, t0):bisect.bisect_left(times, t1)]

        def vwap(t_end):
            day = (t_end - 1 + off) // 86400
            start = (day - (day + 3) % 7 if self.vwap_days == 7 else day) * 86400 - off
            bars = m1_between(start, t_end)
            return sum((b.high + b.low + b.close) / 3 for b in bars) / len(bars) if bars else None

        sh = sl = setup = None
        last = len(h4) - 1
        for i in range(2 * N + c['atr_len'], len(h4)):
            k = i - N
            hk, lk = h4[k].high, h4[k].low
            if hk > max(b.high for b in h4[k - N:k]) and hk >= max(b.high for b in h4[k + 1:i + 1]):
                sh = (k, hk)
                if sl and sl[0] < k:
                    setup = ['BUY', sl, sh, i, None]
            if lk < min(b.low for b in h4[k - N:k]) and lk <= min(b.low for b in h4[k + 1:i + 1]):
                sl = (k, lk)
                if sh and sh[0] < k:
                    setup = ['SELL', sh, sl, i, None]
            atr = sum(tr[i - c['atr_len']:i]) / c['atr_len']
            if setup and setup[4] is None:                 # new leg: its profile, once
                side, a, b, born, _ = setup
                key = (h4[a[0]].time, h4[b[0]].time)
                if key not in self._profiles:
                    self._profiles[key] = leg_profile(m1_between(key[0], key[1] + self.bar_seconds))
                prof = self._profiles[key]
                setup = None if prof is None or abs(b[1] - a[1]) < atr else [side, a, b, born, prof]
                continue
            if not setup:
                continue
            side, a, b, born, (poc, _, _) = setup
            d = 1 if side == 'BUY' else -1
            bar = h4[i]
            far, near = (bar.low, bar.high) if d > 0 else (bar.high, bar.low)
            if i - born > c['expire_bars'] or d * far < d * a[1] or d * near > d * b[1]:
                setup = None
                continue
            touch = bar.low <= poc if d > 0 else bar.high >= poc
            if not (touch and d * (bar.close - bar.open) > 0 and d * (bar.close - poc) > 0):
                continue
            vw = vwap(bar.time + self.bar_seconds)
            if vw is None or d * (bar.close - vw) <= 0:
                continue
            if i == last:
                return side, a, b, poc, atr
            setup = None                                   # that leg already traded
        return None

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        if market is None:
            return None
        h4 = market.candles(symbol, self.timeframe, c.get('setup_bars') or c['h4_bars'], now=now)
        if len(h4) < 2 * c['pivot'] + c['atr_len'] + 2 or state.get('last_h4') == h4[-1].time:
            return None
        state['last_h4'] = h4[-1].time
        if now - (h4[-1].time + self.bar_seconds) > c['max_late_seconds']:
            return None
        m1 = market.candles(symbol, 'M1', int((now - h4[0].time) // 60) + 10, now=now)
        if len(self._profiles) > 200:
            self._profiles.clear()
        hit = self._scan(h4, m1, c['session_utc_offset_hours'] * 3600)
        if not hit:
            return None
        side, a, b, poc, atr = hit
        d = 1 if side == 'BUY' else -1
        entry = quote.ask if d > 0 else quote.bid
        sl = a[1] - d * c['sl_atr_buffer'] * atr
        risk = d * (entry - sl)
        sid = f"{symbol}:{self.tag}:{h4[-1].time}"
        if risk < c['min_risk_spreads'] * (quote.ask - quote.bid) or risk <= 0:
            state.setdefault('_emit', []).append(dict(event='NO_FILL', reason='RISK_TOO_SMALL', symbol=symbol,
                                                      side=side, epoch=now, signal_id=sid, setup='SWING_VP'))
            return None
        tp = entry + d * c['target_r'] * risk
        dg = quote.digits
        return dict(side=side, signal_reason=f"Swing VP {side}: leg {a[1]:.2f}->{b[1]:.2f}, back at POC {poc:.2f}, VWAP agrees",
                    signal_time=h4[-1].time, trigger_price=entry, initial_sl=round(sl, dg), initial_tp=round(tp, dg),
                    session=f'{h4[-1].time}@swing_vp', timeframe=self.timeframe, entry_candle_end=None,
                    config_snapshot=dict(c),
                    extra=dict(signal_id=sid, setup='SWING_VP', fill_price=round(entry, dg),
                               ref_high=round(max(a[1], b[1]), dg), ref_low=round(min(a[1], b[1]), dg),
                               target_level=round(poc, dg)))


class SwingVpM15(SwingVp):
    """The same rules on M15 candles with a daily VWAP (h4 names in the base class = the setup candles).

    Re-check 23 Dec 2026, one trade at a time, 2023-26 ticks: +14.4R / 820 trades with this equal-weight profile,
    DD 31R; not clearly better than random same-side entries. Paper only.
    """
    strategy_id = 'XAU_SWING_VP_M15'
    version = 'swing_vp_m15@1'
    bar_seconds = M15
    vwap_days = 1
    tag = 'SWVP15'

    # max_gap_seconds: a quiet stretch around the nightly break is not missing data
    DEFAULTS = {**{k: v for k, v in SwingVp.DEFAULTS.items() if k != 'h4_bars'}, 'entry_timeframe': 'M15',
                'setup_bars': 200, 'max_late_seconds': 300, 'max_gap_seconds': 1800}

    def label(self):
        return 'Swing VP M15: daily VWAP side, pullback to leg POC (%gR)' % self.config['target_r']
