"""Trend Pullback M5 v1 (XAUUSD) - Live Test agent, fully SIMULATED.

From the user's "Trend Pullback M5: v1 Strategy Rules & SOP" (4 Dec 2026). Back-tested first
(scratchpad tp_m5.py): 1 year about +34R over 770 trades, PF 1.07 - no clear edge, so paper only.

Rules:
  * Bias from the last CLOSED H4 bar: EMA50 > EMA200 -> BUY only, else SELL only.
    Fewer than 60 H4 bars -> fallback bias from M5 EMA8 vs EMA20.
  * Signal on the last CLOSED M5 bar:
      BUY : low <= EMA8 * (1 + touch_pct), close > EMA8, close > open, close > EMA20
      SELL: high >= EMA8 * (1 - touch_pct), close < EMA8, close < open, close < EMA20
  * Session: broker server hours 06:00-13:59 (server time = New York time + 7 h, the usual
    GMT+2 / GMT+3 broker clock). Max 3 entries per server day. One position at a time (engine).
  * Market fill at the quote. SL = max(ATR14 Wilder on M5, min_sl); TP = rr x SL. No BE, no trail.
  * The 3% daily loss limit in the SOP is not modelled (Live Test measures R, not money).
  * Optional `h4_min_gap_atr` (off by default): only trade when the H4 EMA50-EMA200 gap, in H4 ATR14,
    is at least this wide in the bias direction (an established trend, not a turn). 1-year tick
    study 10 Dec 2026 at 3 ATR: +35.6R -> +40.3R, second half -5.0R -> +7.7R, max DD 36.6R -> 19.8R.

READ-ONLY: receives a ReadOnlyMarketData adapter; never calls any order API. It only RETURNS a
signal dict and appends VETO records to state['_emit']. Each M5 signal bar fires at most once.
"""
from __future__ import annotations
import hashlib
from datetime import datetime, timedelta, timezone

from live_test import ema_last, config_id

try:
    from zoneinfo import ZoneInfo
    _NY = ZoneInfo('America/New_York')
except Exception:                                    # no tz data: fixed GMT+2 server clock
    _NY = None

M5, H4 = 'M5', 'H4'


def server_time(epoch: float) -> datetime:
    """Broker server clock as a naive datetime: New York time + 7 h (GMT+2 winter, GMT+3 US summer)."""
    if _NY is None:
        return datetime.fromtimestamp(epoch, timezone.utc).replace(tzinfo=None) + timedelta(hours=2)
    return datetime.fromtimestamp(epoch, _NY).replace(tzinfo=None) + timedelta(hours=7)


def wilder_atr(bars, n):
    """Wilder ATR seeded like pandas ewm(alpha=1/n, adjust=False) on true range (first TR = high-low)."""
    if len(bars) < n + 1:
        return None
    a = None
    prev = None
    for b in bars:
        tr = b.high - b.low if prev is None else max(b.high - b.low, abs(b.high - prev), abs(b.low - prev))
        a = tr if a is None else a + (tr - a) / n
        prev = b.close
    return a


class TrendPullbackM5:
    strategy_id = 'TREND_PULLBACK_M5'
    version = 'trend_pullback_m5@1'
    needs_market = True

    DEFAULTS = dict(
        entry_timeframe='M5', m5_lookback=300, h4_lookback=600,
        ema_fast=8, ema_slow=20, h4_fast=50, h4_slow=200, h4_min_bars=60,
        atr_period=14, touch_pct=0.0005, min_sl=1.50, rr=2.0,
        server_hour_from=6, server_hour_to=13, max_trades_per_day=3,
        max_gap_seconds=120, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        g = self.config.get('h4_min_gap_atr')
        return 'Trend Pullback M5 (H4 EMA50/200)' + (f' · H4 gap {g:g} ATR' if g else '')

    def _emit(self, state, event, **kw):
        state.setdefault('_emit', []).append(dict(event=event, **kw))

    @staticmethod
    def _sid(symbol, bar_time, d):
        return hashlib.sha1(f"{symbol}:TPM5:{int(bar_time)}:{d}".encode()).hexdigest()[:16]

    def bias(self, m5, h4):
        """+1 BUY / -1 SELL and whether the H4 bias (not the fallback) was used."""
        c = self.config
        if len(h4) >= c['h4_min_bars']:
            closes = [b.close for b in h4]
            return (1 if ema_last(closes, c['h4_fast']) > ema_last(closes, c['h4_slow']) else -1), True
        closes = [b.close for b in m5]
        return (1 if ema_last(closes, c['ema_fast']) > ema_last(closes, c['ema_slow']) else -1), False

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        if market is None:
            return None
        try:
            m5 = market.candles(symbol, M5, c['m5_lookback'], now=now)
            h4 = market.candles(symbol, H4, c['h4_lookback'], now=now)
        except Exception as exc:
            state['_feed_note'] = f'M5/H4 data unavailable: {exc}'
            return None
        if len(m5) < 60:
            return None
        b = m5[-1]
        h4 = [x for x in h4 if x.time + 4 * 3600 <= b.time + 300]      # H4 closed by signal-bar close
        d, h4_used = self.bias(m5, h4)
        gap = None
        if c.get('h4_min_gap_atr'):
            closes4 = [x.close for x in h4]
            a4 = wilder_atr(h4, c['atr_period']) if h4_used else None
            gap = d * (ema_last(closes4, c['h4_fast']) - ema_last(closes4, c['h4_slow'])) / a4 if a4 else None
        closes = [x.close for x in m5]
        e8, e20 = ema_last(closes, c['ema_fast']), ema_last(closes, c['ema_slow'])
        tp_ = c['touch_pct']
        if d == 1:
            ok = b.low <= e8 * (1 + tp_) and b.close > e8 and b.close > b.open and b.close > e20
        else:
            ok = b.high >= e8 * (1 - tp_) and b.close < e8 and b.close < b.open and b.close < e20
        sid = self._sid(symbol, b.time, d)
        if not ok or sid in state.get('seen', []):
            return None
        state.setdefault('seen', []).append(sid)
        state['seen'] = state['seen'][-500:]
        side = 'BUY' if d == 1 else 'SELL'
        base = dict(signal_id=sid, symbol=symbol, side=side, epoch=now, setup='TREND_PULLBACK')
        if c.get('h4_min_gap_atr') and (gap is None or gap < c['h4_min_gap_atr']):
            self._emit(state, 'VETO', reason='WEAK_H4_TREND', **base)
            return None

        st = server_time(b.time)
        if not c['server_hour_from'] <= st.hour <= c['server_hour_to']:
            self._emit(state, 'VETO', reason='OUT_OF_SESSION', **base)
            return None
        day = st.strftime('%Y-%m-%d')
        counts = {k: v for k, v in (state.get('day_count') or {}).items() if k >= day}
        if counts.get(day, 0) >= c['max_trades_per_day']:
            state['day_count'] = counts
            self._emit(state, 'VETO', reason='DAILY_CAP', **base)
            return None
        a = wilder_atr(m5, c['atr_period'])
        if not a or a <= 0:
            return None
        counts[day] = counts.get(day, 0) + 1
        state['day_count'] = counts

        entry = quote.ask if d == 1 else quote.bid
        dist = max(a, c['min_sl'])
        sl = entry - d * dist
        tp = entry + d * c['rr'] * dist
        extra = dict(base)
        extra['fill_price'] = round(entry, quote.digits)
        extra['config_variant'] = 'H4 EMA50/200' if h4_used else 'M5 EMA8/20 fallback'
        extra['atr'] = round(a, quote.digits)
        if gap is not None:
            extra['h4_gap_atr'] = round(gap, 2)
        return dict(side=side, signal_reason=f"Trend pullback {side} to M5 EMA8 (server {st:%H:%M})",
                    signal_time=b.time + 300, trigger_price=entry,
                    initial_sl=round(sl, quote.digits), initial_tp=round(tp, quote.digits),
                    session=None, timeframe=self.timeframe, entry_candle_end=None,
                    config_snapshot=dict(self.config), extra=extra)
