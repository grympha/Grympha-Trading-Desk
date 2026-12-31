"""Live Test — forward-test strategies on live MT5 market data, fully simulated.

Every entry, position, exit and P/L here is a SIMULATION inside the Trading Desk.
This module receives ONLY a ReadOnlyMarketData adapter (market_data.py); it never
imports or calls the executor, order_send, or any order/position-mutating API.
A guard test (test_live_test) scans this file for forbidden tokens.

Price basis: a consistent mid price is used to build/observe breakouts; fills use
Ask (BUY entry) / Bid (BUY exit) and Bid (SELL entry) / Ask (SELL exit). R is the
entry-to-initial-SL distance. Spread is embedded once via the bid/ask fill basis.
"""
from __future__ import annotations
import hashlib
import json
import logging
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None

from market_hours import MarketClosed, unexplained_gap_seconds
from weekend_close import closing_time as weekend_closing_time   # pure clock rule, no orders
import live_test_variant                                          # a variant's fixed rules, pure

MYT = timezone(timedelta(hours=8))  # Malaysia time, no DST

# Live trading rules the simulation follows too, so a Live Test / Quant record only contains trades the
# live account could take and hold (risk_check: spread <= 25% of the stop distance; weekend_close).
LIVE_MAX_SPREAD_SHARE = 0.25
WEEKEND_CLOSE = 'WEEKEND_CLOSE'

VALID = 'OK'
DATA_GAP = 'DATA_GAP'
UNCERTAIN = 'UNCERTAIN'
TICK_CATCHUP_SECONDS = 900   # longer than this without a check: the single quote decides (trade tagged 'sample')


def market_has_ticks(market):
    """True when the market can replay every tick between cycles (Live Test feed, Quant tick mode)."""
    return callable(getattr(market, 'ticks', None)) and getattr(market, 'tick_feed', True)


# --------------------------------------------------------------------------- helpers
def config_id(config: dict) -> str:
    return hashlib.sha1(json.dumps(config, sort_keys=True).encode()).hexdigest()[:12]


def myt_iso(epoch) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(float(epoch), MYT).strftime('%Y-%m-%d %H:%M:%S MYT')


def iso_utc(epoch) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(float(epoch), timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def session_first_hour(now: float, open_hour: int, tz_name: str, hours: int = 1):
    """[start, end] epoch of the first `hours` of today's session in tz `tz_name`
    (DST-aware via zoneinfo). Falls back to a fixed MYT if zoneinfo is missing."""
    tz = ZoneInfo(tz_name) if ZoneInfo else MYT
    local = datetime.fromtimestamp(now, tz)
    start_local = local.replace(hour=int(open_hour), minute=0, second=0, microsecond=0)
    start = start_local.timestamp()
    end = (start_local + timedelta(hours=hours)).timestamp()
    return start, end


def in_session_first_hour(now, open_hour, tz_name, hours=1) -> bool:
    start, end = session_first_hour(now, open_hour, tz_name, hours)
    return start <= now < end


def in_window(now, start_hour, end_hour, tz_name) -> bool:
    """True if `now` is within [start_hour, end_hour) local time today (DST-aware)."""
    tz = ZoneInfo(tz_name) if ZoneInfo else MYT
    h = datetime.fromtimestamp(now, tz)
    start = h.replace(hour=int(start_hour), minute=0, second=0, microsecond=0).timestamp()
    end = h.replace(hour=int(end_hour), minute=0, second=0, microsecond=0).timestamp()
    return start <= now < end


def candle_at_hour(candles, hour, tz_name, now, by='close'):
    """The CLOSED H1 candle whose open ('open') or close ('close') lands at `hour` local today."""
    tz = ZoneInfo(tz_name) if ZoneInfo else MYT
    today = datetime.fromtimestamp(now, tz).date()
    for b in candles:
        ref = b.time + (3600 if by == 'close' else 0)
        lt = datetime.fromtimestamp(ref, tz)
        if lt.hour == int(hour) and lt.date() == today:
            return b
    return None


def atr(candles, period=14):
    """Average True Range (in price) over the last `period` closed bars. None if < 2 bars.
    Lets each agent size SL/TP to an instrument's own volatility instead of fixed points."""
    if not candles or len(candles) < 2:
        return None
    trs = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i].high, candles[i].low, candles[i - 1].close
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    window = trs[-period:]
    return (sum(window) / len(window)) if window else None


def ema_last(values, n):
    """Exponential moving average (last value) over `values`, seeded on values[0] with the
    standard 2/(n+1) weight. Matches the Momentum/Advocate desks' EMA so the ported agents
    make the same bias decision. Returns None for an empty series."""
    if not values:
        return None
    e = values[0]
    k = 2.0 / (n + 1)
    for v in values[1:]:
        e += k * (v - e)
    return e


def dist(points_param, atr_mult, atr_value, point):
    """Resolve a distance in price. An explicit *_points value (not None) wins and pins a fixed
    distance; otherwise it is atr_mult * ATR (per-instrument). None when neither is available."""
    if points_param is not None:
        return points_param * point
    if atr_mult is not None and atr_value is not None:
        return atr_mult * atr_value
    return None


def fvg(c1, c3, side):
    """A 3-candle Fair Value Gap between candle-1 and candle-3 (candle-2 is the displacement).
    Bullish: low[c3] > high[c1] (gap = [high c1, low c3]); bearish: high[c3] < low[c1].
    Returns dict(upper, lower, midpoint, confirm_time, c1_time) or None. Boundaries are stored
    low-to-high (lower <= upper) regardless of side. Call once candle-3 has CLOSED."""
    if side == 'BUY' and c3.low > c1.high:
        lo, hi = c1.high, c3.low
    elif side == 'SELL' and c3.high < c1.low:
        lo, hi = c3.high, c1.low
    else:
        return None
    return dict(upper=hi, lower=lo, midpoint=(hi + lo) / 2.0,
                confirm_time=c3.time, c1_time=c1.time)


def engulfs(cur, prev, side):
    """True if `cur` is a `side`-direction candle whose body covers `prev`'s opposite-direction
    body. BUY: cur bullish, prev bearish, cur.close >= prev.open and cur.open <= prev.close.
    SELL mirrors. Used by the M15 FVG + engulfing confirmation agent."""
    if side == 'BUY':
        return (cur.close > cur.open and prev.close < prev.open
                and cur.close >= prev.open and cur.open <= prev.close)
    return (cur.close < cur.open and prev.close > prev.open
            and cur.close <= prev.open and cur.open >= prev.close)


# --------------------------------------------------------------------------- agents
class PrevCandleBreakoutH1:
    """Previous (closed) H1 candle breakout. BUY when the reference price crosses the
    prior H1 high; SELL when it crosses the prior H1 low. Crossings are detected only
    from observed ticks, so a price already beyond the level at start does not fire."""
    strategy_id = 'PREV_CANDLE_BREAKOUT_H1'
    version = 'prev_candle_h1@1'
    timeframe = 'H1'
    DEFAULTS = dict(
        session_open_hour=9, session_tz='Asia/Kuala_Lumpur', session_hours=1,
        atr_period=14, sl_buffer_atr=0.1, tp_atr=1.5, max_sl_atr=3.0,
        sl_buffer_points=None, tp_points=None, max_sl_points=None,
        max_gap_seconds=120, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)

    def label(self):
        return 'Previous Candle Breakout H1'

    def evaluate(self, now, quote, candles, point, state: dict):
        """Return a signal dict or None. `state` persists per agent (ref price, fired level)."""
        c = self.config
        ref = (quote.bid + quote.ask) / 2.0
        prev_ref = state.get('ref_price')
        state['ref_price'] = ref
        # Only trade inside the first hour of the configured session.
        if not in_session_first_hour(now, c['session_open_hour'], c['session_tz'], c['session_hours']):
            state['session'] = None
            return None
        session = datetime.fromtimestamp(now, MYT).strftime('%Y-%m-%d') + f"@{c['session_open_hour']:02d}MYT"
        state['session'] = session
        if not candles:
            return None
        prev = candles[-1]  # most recent CLOSED H1 candle
        level_key = f"{session}:{int(prev.time)}"
        if state.get('fired') == level_key:
            return None  # one crossing per level/session (avoid repeat signals)
        if prev_ref is None:
            return None  # first observation: establish baseline, never enter on an already-broken level
        side = reason = None
        if prev_ref <= prev.high < ref:
            side, reason = 'BUY', f'Crossed prev H1 high {prev.high}'
        elif prev_ref >= prev.low > ref:
            side, reason = 'SELL', f'Crossed prev H1 low {prev.low}'
        if not side:
            return None
        entry = quote.ask if side == 'BUY' else quote.bid
        a = atr(candles, c['atr_period'])
        buf = dist(c['sl_buffer_points'], c['sl_buffer_atr'], a, point)
        tp_d = dist(c['tp_points'], c['tp_atr'], a, point)
        max_sl = dist(c['max_sl_points'], c['max_sl_atr'], a, point)
        if buf is None or tp_d is None or max_sl is None:
            return None
        if side == 'BUY':
            sl = prev.low - buf
            tp = entry + tp_d
        else:
            sl = prev.high + buf
            tp = entry - tp_d
        # Validate SL/TP direction and distance. Distances are ATR-based per instrument by default.
        risk = abs(entry - sl)
        if risk <= 0 or risk > max_sl:
            return None
        if side == 'BUY' and not (sl < entry < tp):
            return None
        if side == 'SELL' and not (tp < entry < sl):
            return None
        state['fired'] = level_key
        h1 = 3600
        entry_candle_end = (int(now) // h1 + 1) * h1
        return dict(side=side, signal_reason=reason, signal_time=now, trigger_price=ref,
                    initial_sl=round(sl, quote.digits), initial_tp=round(tp, quote.digits),
                    session=session, timeframe=self.timeframe, entry_candle_end=float(entry_candle_end),
                    config_snapshot=dict(self.config))


class CounterTrendScalper:
    """Counter-trend 'water-mark' scalp (Scalping Cheat Sheet #1). Fades the off-hours range:
    - watermark mode: the reference-hour (default 3pm EST) H1 CLOSE is a water mark. If that candle
      closed bullish the close is a HIGH water mark -> SHORT when price rises back to it; if bearish it
      is a LOW water mark -> LONG when price falls back to it.
    - midpoint mode: the mid-point of the first H1 bar after 5pm EST (the 'dead-time range'). LONG when
      price crosses below the mid-point, SHORT when it crosses above.
    1:1 risk/reward; target/stop in MT5 points (defaults suit XAUUSD, NOT the PDF's EUR/USD pips).
    Crossings are detected from observed ticks; entries only inside the configured off-hours window."""
    strategy_id = 'COUNTER_TREND_SCALP'
    version = 'counter_trend_scalp@1'
    timeframe = 'H1'
    DEFAULTS = dict(
        mode='watermark', ref_hour=15, mid_hour=17, ref_tz='America/New_York',
        session_start_hour=15, session_end_hour=19,
        atr_period=14, tolerance_atr=0.15, target_atr=0.8,
        tolerance_points=None, target_points=None,
        max_gap_seconds=120, max_positions=1)

    def __init__(self, config=None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)

    def label(self):
        return 'Counter-Trend Water-Mark Scalp'

    def evaluate(self, now, quote, candles, point, state):
        c = self.config
        ref_price = (quote.bid + quote.ask) / 2.0
        prev = state.get('ref_price')
        state['ref_price'] = ref_price
        if not in_window(now, c['session_start_hour'], c['session_end_hour'], c['ref_tz']):
            state['session'] = None
            return None
        day = datetime.fromtimestamp(now, MYT).strftime('%Y-%m-%d')
        state['session'] = f"{day}@offhours"
        if not candles or prev is None:
            return None
        a = atr(candles, c['atr_period'])
        tol = dist(c['tolerance_points'], c['tolerance_atr'], a, point)
        tgt = dist(c['target_points'], c['target_atr'], a, point)
        if tol is None or tgt is None:
            return None
        side = reason = None
        if c['mode'] == 'midpoint':
            bar = candle_at_hour(candles, c['mid_hour'], c['ref_tz'], now, by='open')
            if not bar:
                return None
            mid = (bar.high + bar.low) / 2.0
            level_key = f"mid:{int(bar.time)}"
            if state.get('fired') == level_key:
                return None
            if prev >= mid > ref_price:
                side, reason = 'BUY', f'Below dead-time mid {round(mid, quote.digits)}'
            elif prev <= mid < ref_price:
                side, reason = 'SELL', f'Above dead-time mid {round(mid, quote.digits)}'
        else:  # watermark
            bar = candle_at_hour(candles, c['ref_hour'], c['ref_tz'], now, by='close')
            if not bar:
                return None
            mark = bar.close
            bullish = bar.close >= bar.open
            level_key = f"wm:{int(bar.time)}"
            if state.get('fired') == level_key:
                return None
            if bullish and prev < mark - tol <= ref_price:      # rose to the high water mark -> fade short
                side, reason = 'SELL', f'Hit high water mark {round(mark, quote.digits)}'
            elif (not bullish) and prev > mark + tol >= ref_price:  # fell to the low water mark -> fade long
                side, reason = 'BUY', f'Hit low water mark {round(mark, quote.digits)}'
        if not side:
            return None
        entry = quote.ask if side == 'BUY' else quote.bid
        if side == 'BUY':
            sl, tp = entry - tgt, entry + tgt
        else:
            sl, tp = entry + tgt, entry - tgt
        if tgt <= 0 or not (sl < entry < tp if side == 'BUY' else tp < entry < sl):
            return None
        state['fired'] = level_key
        return dict(side=side, signal_reason=reason, signal_time=now, trigger_price=ref_price,
                    initial_sl=round(sl, quote.digits), initial_tp=round(tp, quote.digits),
                    session=state['session'], timeframe=self.timeframe, entry_candle_end=None,
                    config_snapshot=dict(self.config))


def swing_points(candles, left, right):
    """Confirmed pivot highs and lows as [(index, price, time), ...].
    A pivot needs `left` bars before and `right` bars after it, and must be a strict
    extreme versus at least one neighbour (so flat plateaus do not count)."""
    highs, lows = [], []
    n = len(candles)
    for i in range(left, n - right):
        c = candles[i]
        window = range(i - left, i + right + 1)
        if all(c.high >= candles[j].high for j in window) and any(c.high > candles[j].high for j in window if j != i):
            highs.append((i, c.high, c.time))
        if all(c.low <= candles[j].low for j in window) and any(c.low < candles[j].low for j in window if j != i):
            lows.append((i, c.low, c.time))
    return highs, lows


class CmsSupportResistanceFlip:
    """CMS (Mansor Sapari) continuation flip: SBR / RBS.
    - SBR, Support Becomes Resistance: a CLOSE below a prior swing low flips that broken
      support into resistance; SELL when price retests UP into the level.
    - RBS, Resistance Becomes Support: a CLOSE above a prior swing high flips that broken
      resistance into support; BUY when price retests DOWN into the level.
    Swing levels are H1 pivots; the retest crossing is detected from observed ticks, so a
    level already breached at start never enters. SL sits beyond the protective extreme of
    the recent structure; TP is a fixed reward multiple of the measured risk. These SL/TP
    and zone parameters are an initial, testable model and NOT a confirmed CMS rule set."""
    strategy_id = 'CMS_SR_FLIP'
    version = 'cms_sr_flip@1'
    timeframe = 'H1'
    DEFAULTS = dict(
        swing_left=2, swing_right=2, atr_period=14, break_buffer_atr=0.25, sl_buffer_atr=0.15,
        min_sl_atr=0.3, max_sl_atr=4.0, break_buffer_points=None, sl_buffer_points=None,
        min_sl_points=None, max_sl_points=None, protect_lookback=6, reward_rr=2.0,
        flip_ttl_hours=12, session_enabled=False, session_start_hour=0, session_end_hour=24,
        session_tz='America/New_York', max_gap_seconds=120, max_positions=1)

    def __init__(self, config=None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)

    def label(self):
        return 'CMS Support/Resistance Flip (SBR/RBS)'

    def evaluate(self, now, quote, candles, point, state):
        c = self.config
        ref = (quote.bid + quote.ask) / 2.0
        prev = state.get('ref_price')
        state['ref_price'] = ref
        if c['session_enabled'] and not in_window(now, c['session_start_hour'], c['session_end_hour'], c['session_tz']):
            return None
        if not candles or len(candles) < c['swing_left'] + c['swing_right'] + 2:
            return None
        a = atr(candles, c['atr_period'])
        bbuf = dist(c['break_buffer_points'], c['break_buffer_atr'], a, point)
        if bbuf is None:
            return None
        highs, lows = swing_points(candles, c['swing_left'], c['swing_right'])
        last = candles[-1]
        flip = state.get('flip')
        fired = state.get('fired_break')
        # Detect a flip from the latest CLOSED candle breaking a prior pivot (SBR / RBS).
        new_flip = None
        if lows and last.close < lows[-1][1] - bbuf and last.time > lows[-1][2]:
            new_flip = dict(side='SELL', level=lows[-1][1], break_time=last.time, created=now)
        elif highs and last.close > highs[-1][1] + bbuf and last.time > highs[-1][2]:
            new_flip = dict(side='BUY', level=highs[-1][1], break_time=last.time, created=now)
        if new_flip and new_flip['break_time'] != fired and (not flip or flip['break_time'] != new_flip['break_time']):
            flip = new_flip
            state['flip'] = flip
        if flip and (now - flip.get('created', now)) > c['flip_ttl_hours'] * 3600:
            state['flip'] = flip = None
        if not flip or prev is None:
            return None
        level = flip['level']
        side = None
        if flip['side'] == 'SELL' and prev < level <= ref:   # retest up into broken support (now resistance)
            side = 'SELL'
        elif flip['side'] == 'BUY' and prev > level >= ref:   # retest down into broken resistance (now support)
            side = 'BUY'
        if not side:
            return None
        look = candles[-c['protect_lookback']:] if c['protect_lookback'] > 0 else candles[-1:]
        buf = dist(c['sl_buffer_points'], c['sl_buffer_atr'], a, point)
        min_sl = dist(c['min_sl_points'], c['min_sl_atr'], a, point)
        max_sl = dist(c['max_sl_points'], c['max_sl_atr'], a, point)
        if buf is None or min_sl is None or max_sl is None:
            return None
        entry = quote.ask if side == 'BUY' else quote.bid
        if side == 'SELL':
            protect = max([b.high for b in look] + [level])
            sl = protect + buf
            risk = sl - entry
            tp = entry - c['reward_rr'] * risk
        else:
            protect = min([b.low for b in look] + [level])
            sl = protect - buf
            risk = entry - sl
            tp = entry + c['reward_rr'] * risk
        if not (min_sl <= risk <= max_sl):
            return None
        if side == 'BUY' and not (sl < entry < tp):
            return None
        if side == 'SELL' and not (tp < entry < sl):
            return None
        state['fired_break'] = flip['break_time']
        state['flip'] = None
        session = datetime.fromtimestamp(now, MYT).strftime('%Y-%m-%d') + '@cms'
        return dict(side=side, signal_reason=f"{'RBS' if side == 'BUY' else 'SBR'} retest of {round(level, quote.digits)}",
                    signal_time=now, trigger_price=ref,
                    initial_sl=round(sl, quote.digits), initial_tp=round(tp, quote.digits),
                    session=session, timeframe=self.timeframe, entry_candle_end=None,
                    config_snapshot=dict(self.config))


class CmsFakeoutV1:
    """CMS Fakeout V1: a swing level is pierced then reclaimed inside one H1 candle.
    - SELL: the candle's high pokes above a prior swing high (resistance) but the candle
      CLOSES back below it -> fade the failed breakout.
    - BUY: the candle's low pokes below a prior swing low (support) but CLOSES back above it.
    Enters at market right after the rejection candle closes. SL beyond the fakeout wick;
    TP a fixed reward multiple of risk. Parameters are an initial, testable model."""
    strategy_id = 'CMS_FAKEOUT_V1'
    version = 'cms_fakeout_v1@1'
    timeframe = 'H1'
    DEFAULTS = dict(
        swing_left=2, swing_right=2, atr_period=14, pierce_buffer_atr=0.15, sl_buffer_atr=0.15,
        min_sl_atr=0.3, max_sl_atr=4.0, pierce_buffer_points=None, sl_buffer_points=None,
        min_sl_points=None, max_sl_points=None, reward_rr=2.0,
        session_enabled=False, session_start_hour=0, session_end_hour=24,
        session_tz='America/New_York', max_gap_seconds=120, max_positions=1)

    def __init__(self, config=None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)

    def label(self):
        return 'CMS Fakeout V1 (sweep & reclaim)'

    def evaluate(self, now, quote, candles, point, state):
        c = self.config
        if c['session_enabled'] and not in_window(now, c['session_start_hour'], c['session_end_hour'], c['session_tz']):
            return None
        if not candles or len(candles) < c['swing_left'] + c['swing_right'] + 2:
            return None
        highs, lows = swing_points(candles, c['swing_left'], c['swing_right'])
        last = candles[-1]
        if state.get('fired') == last.time:
            return None
        a = atr(candles, c['atr_period'])
        pbuf = dist(c['pierce_buffer_points'], c['pierce_buffer_atr'], a, point)
        if pbuf is None:
            return None
        side = level = None
        if highs and last.high > highs[-1][1] + pbuf and last.close < highs[-1][1] and last.time > highs[-1][2]:
            side, level = 'SELL', highs[-1][1]
        elif lows and last.low < lows[-1][1] - pbuf and last.close > lows[-1][1] and last.time > lows[-1][2]:
            side, level = 'BUY', lows[-1][1]
        if not side:
            return None
        buf = dist(c['sl_buffer_points'], c['sl_buffer_atr'], a, point)
        min_sl = dist(c['min_sl_points'], c['min_sl_atr'], a, point)
        max_sl = dist(c['max_sl_points'], c['max_sl_atr'], a, point)
        if buf is None or min_sl is None or max_sl is None:
            return None
        entry = quote.ask if side == 'BUY' else quote.bid
        if side == 'SELL':
            sl = last.high + buf
            risk = sl - entry
            tp = entry - c['reward_rr'] * risk
        else:
            sl = last.low - buf
            risk = entry - sl
            tp = entry + c['reward_rr'] * risk
        if not (min_sl <= risk <= max_sl):
            return None
        if side == 'BUY' and not (sl < entry < tp):
            return None
        if side == 'SELL' and not (tp < entry < sl):
            return None
        state['fired'] = last.time
        session = datetime.fromtimestamp(now, MYT).strftime('%Y-%m-%d') + '@cms'
        return dict(side=side, signal_reason=f'Fakeout V1 {side} at {round(level, quote.digits)}',
                    signal_time=now, trigger_price=(quote.bid + quote.ask) / 2.0,
                    initial_sl=round(sl, quote.digits), initial_tp=round(tp, quote.digits),
                    session=session, timeframe=self.timeframe, entry_candle_end=None,
                    config_snapshot=dict(self.config))


class CmsSupplyDemand:
    """CMS Supply & Demand base (DBR / RBD / RBR / DBD): a tight base between two legs,
    where the leg OUT of the base sets the zone. A bullish departure marks a DEMAND zone
    (BUY on return to the zone); a bearish departure marks a SUPPLY zone (SELL on return).
    Zone = [base low, base high]; the retest is detected from observed ticks. SL beyond the
    far edge of the zone; TP a fixed reward multiple of risk. An initial, testable model."""
    strategy_id = 'CMS_SUPPLY_DEMAND'
    version = 'cms_supply_demand@1'
    timeframe = 'H1'
    DEFAULTS = dict(
        atr_period=14, impulse_body_atr=1.0, base_range_atr=0.6, sl_buffer_atr=0.15,
        min_sl_atr=0.3, max_sl_atr=5.0, impulse_body_points=None, base_range_points=None,
        sl_buffer_points=None, min_sl_points=None, max_sl_points=None,
        base_max=3, scan=20, reward_rr=2.0,
        zone_ttl_hours=24, session_enabled=False, session_start_hour=0, session_end_hour=24,
        session_tz='America/New_York', max_gap_seconds=120, max_positions=1)

    def __init__(self, config=None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)

    def label(self):
        return 'CMS Supply & Demand base'

    def evaluate(self, now, quote, candles, point, state):
        c = self.config
        ref = (quote.bid + quote.ask) / 2.0
        prev = state.get('ref_price')
        state['ref_price'] = ref
        if c['session_enabled'] and not in_window(now, c['session_start_hour'], c['session_end_hour'], c['session_tz']):
            return None
        if not candles or len(candles) < 3:
            return None
        a = atr(candles, c['atr_period'])
        imp_body = dist(c['impulse_body_points'], c['impulse_body_atr'], a, point)
        base_rng = dist(c['base_range_points'], c['base_range_atr'], a, point)
        if imp_body is None or base_rng is None:
            return None
        n = len(candles)
        zone = state.get('zone')
        fired = state.get('fired_zone')
        # most recent base->impulse structure within the scan window
        new = None
        lo = max(1, n - c['scan'])
        for k in range(n - 1, lo - 1, -1):
            imp = candles[k]
            if abs(imp.close - imp.open) < imp_body:
                continue
            base = []
            j = k - 1
            while j >= 0 and (candles[j].high - candles[j].low) <= base_rng and len(base) < c['base_max']:
                base.append(candles[j])
                j -= 1
            if not base:
                continue
            new = dict(side=('BUY' if imp.close > imp.open else 'SELL'),
                       low=min(b.low for b in base), high=max(b.high for b in base),
                       imp_time=imp.time, created=now)
            break
        if new and new['imp_time'] != fired and (not zone or zone['imp_time'] != new['imp_time']):
            zone = new
            state['zone'] = zone
        if zone and (now - zone.get('created', now)) > c['zone_ttl_hours'] * 3600:
            state['zone'] = zone = None
        if not zone or prev is None:
            return None
        side = None
        if zone['side'] == 'BUY' and prev > zone['high'] >= ref:     # fell back into demand zone top
            side = 'BUY'
        elif zone['side'] == 'SELL' and prev < zone['low'] <= ref:   # rose back into supply zone bottom
            side = 'SELL'
        if not side:
            return None
        buf = dist(c['sl_buffer_points'], c['sl_buffer_atr'], a, point)
        min_sl = dist(c['min_sl_points'], c['min_sl_atr'], a, point)
        max_sl = dist(c['max_sl_points'], c['max_sl_atr'], a, point)
        if buf is None or min_sl is None or max_sl is None:
            return None
        entry = quote.ask if side == 'BUY' else quote.bid
        if side == 'BUY':
            sl = zone['low'] - buf
            risk = entry - sl
            tp = entry + c['reward_rr'] * risk
        else:
            sl = zone['high'] + buf
            risk = sl - entry
            tp = entry - c['reward_rr'] * risk
        if not (min_sl <= risk <= max_sl):
            return None
        if side == 'BUY' and not (sl < entry < tp):
            return None
        if side == 'SELL' and not (tp < entry < sl):
            return None
        state['fired_zone'] = zone['imp_time']
        state['zone'] = None
        session = datetime.fromtimestamp(now, MYT).strftime('%Y-%m-%d') + '@cms'
        kind = 'Demand' if side == 'BUY' else 'Supply'
        return dict(side=side,
                    signal_reason=f"{kind} zone {round(zone['low'], quote.digits)}-{round(zone['high'], quote.digits)}",
                    signal_time=now, trigger_price=ref,
                    initial_sl=round(sl, quote.digits), initial_tp=round(tp, quote.digits),
                    session=session, timeframe=self.timeframe, entry_candle_end=None,
                    config_snapshot=dict(self.config))


class CmsSsr:
    """CMS SSR (Significant Support & Resistance), basic reaction model. A level touched
    at least `min_touches` times (swing pivots clustered within tolerance) is treated as
    significant; price reacting back into it is faded: SELL at significant resistance on a
    retest up, BUY at significant support on a retest down. The 'King' selection in CMS is
    not publicly confirmed, so `min_touches`/`cluster_points` are invented thresholds."""
    strategy_id = 'CMS_SSR'
    version = 'cms_ssr@1'
    timeframe = 'H1'
    DEFAULTS = dict(
        swing_left=2, swing_right=2, min_touches=2, atr_period=14, cluster_atr=0.4,
        sl_buffer_atr=0.2, min_sl_atr=0.3, max_sl_atr=3.0, cluster_points=None,
        sl_buffer_points=None, min_sl_points=None, max_sl_points=None, reward_rr=2.0,
        session_enabled=False, session_start_hour=0, session_end_hour=24,
        session_tz='America/New_York', max_gap_seconds=120, max_positions=1)

    def __init__(self, config=None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)

    def label(self):
        return 'CMS Significant S/R (SSR)'

    @staticmethod
    def _significant(prices, tol, min_touches):
        best, best_n = None, 0
        for p in prices:
            members = [q for q in prices if abs(q - p) <= tol]
            if len(members) >= min_touches and len(members) > best_n:
                best, best_n = sum(members) / len(members), len(members)
        return best

    def evaluate(self, now, quote, candles, point, state):
        c = self.config
        ref = (quote.bid + quote.ask) / 2.0
        prev = state.get('ref_price')
        state['ref_price'] = ref
        if c['session_enabled'] and not in_window(now, c['session_start_hour'], c['session_end_hour'], c['session_tz']):
            return None
        if not candles or len(candles) < c['swing_left'] + c['swing_right'] + 2:
            return None
        a = atr(candles, c['atr_period'])
        tol = dist(c['cluster_points'], c['cluster_atr'], a, point)
        if tol is None:
            return None
        highs, lows = swing_points(candles, c['swing_left'], c['swing_right'])
        res = self._significant([h[1] for h in highs], tol, c['min_touches'])
        sup = self._significant([l[1] for l in lows], tol, c['min_touches'])
        if prev is None:
            return None
        side = level = None
        if res is not None and prev < res <= ref:       # retest up into significant resistance -> fade SELL
            side, level = 'SELL', res
        elif sup is not None and prev > sup >= ref:      # retest down into significant support -> BUY
            side, level = 'BUY', sup
        if not side:
            return None
        key = f'{side}:{round(level, quote.digits)}'
        if state.get('fired') == key:
            return None
        buf = dist(c['sl_buffer_points'], c['sl_buffer_atr'], a, point)
        min_sl = dist(c['min_sl_points'], c['min_sl_atr'], a, point)
        max_sl = dist(c['max_sl_points'], c['max_sl_atr'], a, point)
        if buf is None or min_sl is None or max_sl is None:
            return None
        entry = quote.ask if side == 'BUY' else quote.bid
        if side == 'SELL':
            sl = level + buf
            risk = sl - entry
            tp = entry - c['reward_rr'] * risk
        else:
            sl = level - buf
            risk = entry - sl
            tp = entry + c['reward_rr'] * risk
        if not (min_sl <= risk <= max_sl):
            return None
        if side == 'BUY' and not (sl < entry < tp):
            return None
        if side == 'SELL' and not (tp < entry < sl):
            return None
        state['fired'] = key
        session = datetime.fromtimestamp(now, MYT).strftime('%Y-%m-%d') + '@cms'
        return dict(side=side, signal_reason=f'SSR {side} at significant {round(level, quote.digits)}',
                    signal_time=now, trigger_price=ref,
                    initial_sl=round(sl, quote.digits), initial_tp=round(tp, quote.digits),
                    session=session, timeframe=self.timeframe, entry_candle_end=None,
                    config_snapshot=dict(self.config))


# --------------------------------------------------------------------------- simulator
def stop_exit_label(pos):
    """Exit label when the stop is hit: SL = the original stop, BREAK_EVEN / TRAIL_STOP = a stop that
    had been moved. Positions from before `stop_moved_by` existed are inferred: trailing only starts
    once the trade has reached trail_activation_r."""
    kind = pos.get('stop_moved_by')
    if kind is None:
        stop, initial = pos.get('stop'), pos.get('initial_sl')
        if stop is None or initial is None or abs(stop - initial) < 1e-12:
            return 'SL'
        ta = pos.get('trail_activation_r')
        kind = 'TRAIL' if ta is not None and (pos.get('mfe_r') or 0) >= ta else 'BREAK_EVEN'
    return {'BREAK_EVEN': 'BREAK_EVEN', 'TRAIL': 'TRAIL_STOP'}.get(kind, 'SL')


class Simulator:
    """Simulated fills and exits. BUY fills Ask / exits Bid; SELL fills Bid / exits Ask."""

    @staticmethod
    def open(agent, signal, quote, now):
        side = signal['side']
        # A resting STOP order fills at its trigger when price trades through it; agents that model
        # one pass `entry_price`. Everything else fills at the executable quote (BUY Ask / SELL Bid).
        entry = signal.get('entry_price') or (quote.ask if side == 'BUY' else quote.bid)
        risk = abs(entry - signal['initial_sl'])
        tid = hashlib.sha1(f"{agent.id}:{signal['signal_time']}:{entry}".encode()).hexdigest()[:16]
        return dict(
            trade_id=tid, agent_id=agent.id, strategy_id=agent.agent.strategy_id,
            strategy_version=agent.agent.version, config_id=agent.agent.config_id,
            symbol=agent.symbol, timeframe=signal['timeframe'], session=signal.get('session'),
            side=side, signal_reason=signal['signal_reason'], signal_time=signal['signal_time'],
            trigger_price=signal['trigger_price'], entry_time=now, entry_price=entry,
            initial_sl=signal['initial_sl'], initial_tp=signal['initial_tp'],
            entry_spread=round(quote.ask - quote.bid, quote.digits), risk=risk,
            entry_candle_end=signal.get('entry_candle_end'), status='OPEN',
            stop=signal['initial_sl'],   # live stop; trails/break-even move it, R stays off initial_sl
            data_quality_status=VALID, last_sample_epoch=now, last_price=entry,
            current_price=entry, unrealized_pnl=0.0, unrealized_r=0.0,
            mfe_r=0.0, mae_r=0.0,
            config_snapshot=signal.get('config_snapshot', {}),
            **{k: v for k, v in (signal.get('extra') or {}).items()
               if k not in ('symbol', 'side', 'epoch')})

    @staticmethod
    def _close(pos, now, exit_price, exit_spread, reason, quality):
        buy = pos['side'] == 'BUY'
        price_pnl = (exit_price - pos['entry_price']) if buy else (pos['entry_price'] - exit_price)
        price_pnl = Simulator._blend(pos, price_pnl)
        pos.update(status='CLOSED', exit_time=now, exit_price=exit_price, exit_spread=exit_spread,
                   exit_reason=reason, duration_seconds=round(now - pos['entry_time']),
                   price_pnl=price_pnl, pnl_r=(price_pnl / pos['risk']) if pos['risk'] else None,
                   data_quality_status=quality if quality != VALID else pos['data_quality_status'],
                   current_price=exit_price, unrealized_pnl=price_pnl)
        if pos['data_quality_status'] == VALID and quality != VALID:
            pos['data_quality_status'] = quality
        return pos

    @staticmethod
    def _blend(pos, remainder_pnl):
        """Whole-position price P/L after an optional partial close (partial_fraction closed at
        partial_exit_price, the rest at the current/exit price). R stays off the initial risk."""
        f = pos.get('partial_fraction') if pos.get('partial_done') else None
        if not f:
            return remainder_pnl
        part = pos['partial_exit_price'] - pos['entry_price']
        if pos['side'] != 'BUY':
            part = -part
        return f * part + (1 - f) * remainder_pnl

    @classmethod
    def _walk_ticks(cls, pos, ticks, max_gap, digits):
        """Stop/target on every tick since the last check, as a broker order: the first tick that
        touches a level closes at that level (at the tick's price for the first tick after a
        scheduled market pause). Updates MFE/MAE. Stop moves stay on the cycle quote. True = closed."""
        buy = pos['side'] == 'BUY'
        sl, tp, risk = pos.get('stop', pos['initial_sl']), pos['initial_tp'], pos['risk']
        prev = pos.get('last_tick_epoch') or pos.get('last_sample_epoch')
        if ticks:
            pos['last_tick_epoch'] = ticks[-1][0]     # newest tick walked: the next slice starts here
        for t, bid, ask in ticks:
            px = bid if buy else ask
            if risk:
                r = ((px - pos['entry_price']) if buy else (pos['entry_price'] - px)) / risk
                pos['mfe_r'] = round(max(pos.get('mfe_r', 0.0) or 0.0, r), 4)
                pos['mae_r'] = round(min(pos.get('mae_r', 0.0) or 0.0, r), 4)
            sl_hit = (px <= sl) if buy else (px >= sl)
            tp_hit = tp is not None and ((px >= tp) if buy else (px <= tp))
            if sl_hit or tp_hit:
                spread = round(ask - bid, digits)
                if sl_hit:
                    level = sl
                    if (prev is not None and t - prev > max_gap
                            and unexplained_gap_seconds(prev, t, pos.get('symbol')) <= max_gap):
                        pos['gap_fill'], level = 'MARKET_PAUSE', px
                    cls._close(pos, t, level, spread, stop_exit_label(pos), VALID)
                else:
                    cls._close(pos, t, tp, spread, 'TP', VALID)
                pos['last_sample_epoch'] = t
                return True
            prev = t
        return False

    @classmethod
    def monitor(cls, pos, quote, now, max_gap, ticks=None):
        """Advance one observed sample. Returns (pos, closed_bool). `ticks` = every (epoch, bid, ask)
        since the last check (None = no tick data: the single quote decides, as before)."""
        buy = pos['side'] == 'BUY'
        last = pos.get('last_sample_epoch', now)
        if ticks is not None and cls._walk_ticks(pos, ticks, max_gap, quote.digits):
            return pos, True
        gap = paused = False
        if now - last > max_gap:
            # The daily rollover break / weekend is a scheduled pause, not missing data:
            # only the time the market was OPEN without a sample counts as a data gap
            # (and with tick data the whole gap was observed, so it is not one either).
            unexplained = unexplained_gap_seconds(last, now, pos.get('symbol')) > max_gap
            gap, paused = unexplained and ticks is None, not unexplained
        if gap and pos['data_quality_status'] == VALID:
            pos['data_quality_status'] = DATA_GAP
        exit_basis = quote.bid if buy else quote.ask
        spread = round(quote.ask - quote.bid, quote.digits)
        pos['last_sample_epoch'] = now
        pos['last_price'] = exit_basis
        pos['current_price'] = exit_basis
        pnl = (exit_basis - pos['entry_price']) if buy else (pos['entry_price'] - exit_basis)
        pos['unrealized_pnl'] = pnl
        r = (pnl / pos['risk']) if pos['risk'] else None
        pos['unrealized_r'] = r
        if r is not None:                       # maximum favorable / adverse excursion, in R
            pos['mfe_r'] = round(max(pos.get('mfe_r', 0.0) or 0.0, r), 4)
            pos['mae_r'] = round(min(pos.get('mae_r', 0.0) or 0.0, r), 4)
        # --- optional partial close at a first target (partial_price / partial_fraction), as the
        # live executor does at TP1; be_on_partial then moves the stop to break-even. ---
        pp = pos.get('partial_price')
        if (pp is not None and not pos.get('partial_done')
                and ((exit_basis >= pp) if buy else (exit_basis <= pp))):
            pos.update(partial_done=True, partial_exit_price=exit_basis, partial_time=now)
            if pos.get('be_on_partial') and r is not None:
                pos['be_trigger_r'] = r
        if pos.get('partial_done'):
            pos['unrealized_pnl'] = cls._blend(pos, pnl)
            pos['unrealized_r'] = (pos['unrealized_pnl'] / pos['risk']) if pos['risk'] else None
        sl = pos.get('stop', pos['initial_sl'])      # trailed/break-even stop if one has been set
        tp = pos['initial_tp']                        # None for agents that exit on stop/trail only
        sl_hit = (exit_basis <= sl) if buy else (exit_basis >= sl)
        tp_hit = tp is not None and ((exit_basis >= tp) if buy else (exit_basis <= tp))
        if sl_hit and tp_hit:
            # Both levels crossed within one sample -> path cannot be verified.
            return cls._close(pos, now, sl, spread, 'AMBIGUOUS_SL_TP', UNCERTAIN), True
        if sl_hit:
            q = UNCERTAIN if gap else VALID
            reason = stop_exit_label(pos)
            if paused:
                # Price reopened beyond the stop: a real stop fills at the reopening price (slippage).
                pos['gap_fill'] = 'MARKET_PAUSE'
                return cls._close(pos, now, exit_basis, spread, reason, q), True
            return cls._close(pos, now, sl, spread, reason, q), True
        if tp_hit:
            q = UNCERTAIN if gap else VALID
            return cls._close(pos, now, tp, spread, 'TP', q), True
        end = pos.get('entry_candle_end')
        if end and now >= end:
            return cls._close(pos, now, exit_basis, spread, 'CANDLE_END', pos['data_quality_status']), True
        # --- dynamic stop management: break-even, then trailing. Tighten only, never loosen. ---
        # Driven by optional per-position fields (be_trigger_r / be_offset_points /
        # trail_activation_r / trail_distance_r); absent for agents that use a fixed SL.
        if r is not None and pos['risk']:
            d = 1 if buy else -1
            cand, kind = sl, None
            be_r = pos.get('be_trigger_r')
            if be_r is not None and r >= be_r:
                be = pos['entry_price'] + d * (pos.get('be_offset_points', 0.0) or 0.0) * quote.point
                if d * (be - cand) > 0 and d * (exit_basis - be) > 0:
                    cand, kind = be, 'BREAK_EVEN'
            mbe = pos.get('mgmt_be_trigger_r')          # dashboard break-even (promoted agents)
            if mbe is not None and r >= mbe:
                be = pos['entry_price'] + d * (pos.get('mgmt_be_offset_points', 0.0) or 0.0) * quote.point
                if d * (be - cand) > 0 and d * (exit_basis - be) > 0:
                    cand, kind = be, 'BREAK_EVEN'
            # the agent's own trail, then the dashboard trail (promoted agents): the tightest stop wins
            for ka, kd in (('trail_activation_r', 'trail_distance_r'),
                           ('mgmt_trail_activation_r', 'mgmt_trail_distance_r')):
                ta, td = pos.get(ka), pos.get(kd)
                if ta is not None and td is not None and r >= ta:
                    trail = exit_basis - d * td * pos['risk']
                    if d * (trail - cand) > 0:
                        cand, kind = trail, 'TRAIL'
            if d * (cand - sl) > 0:
                pos['stop'] = round(cand, quote.digits)
                pos['stop_moved_by'] = kind          # labels the exit if this stop is hit
        return pos, False


# --------------------------------------------------------------------------- stats
def compute_stats(trades: list[dict]) -> dict:
    valid = [t for t in trades if t.get('data_quality_status') == VALID]
    wins = sum(1 for t in valid if (t.get('pnl_r') or 0) > 0)
    affected = sum(1 for t in trades if t.get('data_quality_status') != VALID)
    net_r = sum((t.get('pnl_r') or 0) for t in valid)
    capped = sum(max(-5, min(5, t.get('pnl_r') or 0)) for t in valid)   # +-5R cap, as in the Grade check: one huge result cannot make the best agent
    return dict(total_trades=len(trades), valid_trades=len(valid), wins=wins,
                losses=len(valid) - wins, win_rate=(wins / len(valid)) if valid else None,
                net_r=round(net_r, 4), net_r_capped=round(capped, 4), affected_by_data=affected)


# --------------------------------------------------------------------------- live agent instance
class LiveAgent:
    """One running instance: strategy + symbol + config, with its own state/positions/stats."""

    def __init__(self, agent, symbol, status='PAUSED'):
        self.agent = agent
        self.symbol = symbol
        self.base_symbol = symbol
        self.status = status  # RUNNING | PAUSED
        self.id = f"{agent.strategy_id}|{symbol}|{agent.config_id}"
        self.state = {}
        self.open_positions = []
        self.last_tick_epoch = None
        self.last_signal = None
        self.feed_status = 'WAITING'


# --------------------------------------------------------------------------- engine
SCHEMA = '''
CREATE TABLE IF NOT EXISTS live_test_agents(
 id TEXT PRIMARY KEY, strategy_id TEXT, symbol TEXT, config_id TEXT,
 config TEXT, status TEXT, state TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS live_test_positions(
 trade_id TEXT PRIMARY KEY, agent_id TEXT, status TEXT, payload TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS live_test_trades(
 trade_id TEXT PRIMARY KEY, agent_id TEXT, closed_epoch REAL, payload TEXT);
CREATE INDEX IF NOT EXISTS live_test_trade_closed ON live_test_trades(closed_epoch DESC);
CREATE TABLE IF NOT EXISTS live_test_signals(
 id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT, signal_id TEXT, epoch REAL, payload TEXT);
CREATE INDEX IF NOT EXISTS live_test_signal_epoch ON live_test_signals(epoch DESC);
'''


class LiveTestEngine:
    """Registry + per-cycle runner. Pure simulation over a ReadOnlyMarketData adapter."""

    def __init__(self, store, max_gap_default=120, rules_cfg=None, management=None):
        self.store = store
        self.max_gap_default = max_gap_default
        self.rules_cfg = rules_cfg          # bot config: its weekend_close settings apply here too
        # callable(agent_id, pos) -> extra position fields: dashboard break-even / trailing for agents
        # that trade live (agent_management.planner), so their simulation = their live trade
        self.management = management
        self.agents: dict[str, LiveAgent] = {}
        self._batch = None          # shared connection while run() writes a whole cycle
        with store.connect() as db:
            db.executescript(SCHEMA)
        self._load()

    # ---- registry ----
    def register(self, agent, symbol, status='PAUSED') -> LiveAgent:
        la = LiveAgent(agent, symbol, status)
        self.agents[la.id] = la
        self._save_agent(la)
        return la

    def set_status(self, agent_id, status):
        la = self.agents.get(agent_id)
        if not la:
            raise KeyError(agent_id)
        if status not in ('RUNNING', 'PAUSED'):
            raise ValueError('status must be RUNNING or PAUSED')
        la.status = status
        self._save_agent(la)
        return la

    # ---- persistence ----
    @contextmanager
    def _db(self):
        """The cycle's shared connection inside run() (one commit per cycle instead of one per
        agent: ~25 ms each with hundreds of agents), otherwise a connection of its own."""
        batch = getattr(self, '_batch', None)
        if batch is not None:
            yield batch
        else:
            with self.store.connect() as db:
                yield db

    AGENT_REFRESH_SECONDS = 60

    def _save_agent(self, la):
        # ~850 agents x every cycle: skip a row whose only change is the latest price time (shown on the page,
        # refreshed once a minute). Any state, status, signal or feed change is written at once.
        config = json.dumps(la.agent.config)
        state = json.dumps(dict(state=la.state, last_signal=la.last_signal, feed=la.feed_status), default=str)
        sig, now = (config, la.status, state), time.time()
        if getattr(la, '_saved', None) == sig and now - getattr(la, '_saved_at', 0) < self.AGENT_REFRESH_SECONDS:
            return
        with self._db() as db:
            db.execute('INSERT OR REPLACE INTO live_test_agents VALUES (?,?,?,?,?,?,?,?)',
                       (la.id, la.agent.strategy_id, la.base_symbol, la.agent.config_id,
                        config, la.status,
                        json.dumps(dict(state=la.state, last_tick=la.last_tick_epoch,
                                        last_signal=la.last_signal, feed=la.feed_status)),
                        now))
        la._saved, la._saved_at = sig, now

    def _save_position(self, pos):
        with self._db() as db:
            if pos['status'] == 'CLOSED':
                db.execute('DELETE FROM live_test_positions WHERE trade_id=?', (pos['trade_id'],))
                db.execute('INSERT OR REPLACE INTO live_test_trades VALUES (?,?,?,?)',
                           (pos['trade_id'], pos['agent_id'], pos.get('exit_time'),
                            json.dumps(pos, allow_nan=False)))
            else:
                db.execute('INSERT OR REPLACE INTO live_test_positions VALUES (?,?,?,?,?)',
                           (pos['trade_id'], pos['agent_id'], pos['status'],
                            json.dumps(pos, allow_nan=False), time.time()))

    def _drain_signal_log(self, la, symbol, now):
        """Persist NO_FILL / cancellation / skip records the agent appended to its state.
        These never become positions but are kept, exportable, in the signal log."""
        events = la.state.pop('_emit', None)
        if not events:
            return
        with self._db() as db:
            for ev in events:
                rec = dict(ev, agent_id=la.id, strategy_id=la.agent.strategy_id,
                           config_id=la.agent.config_id, base_symbol=la.base_symbol)
                rec.setdefault('symbol', symbol)
                rec.setdefault('epoch', now)
                db.execute('INSERT INTO live_test_signals(agent_id,signal_id,epoch,payload) VALUES (?,?,?,?)',
                           (la.id, rec.get('signal_id'), rec['epoch'], json.dumps(rec, allow_nan=False)))

    def signals(self, agent_id=None, limit=None):
        where, args = ('WHERE agent_id=? ', [agent_id]) if agent_id else ('', [])
        tail = ' LIMIT ?' if limit else ''      # newest N from the index, not all ~90k rows decoded then cut
        with self.store.connect() as db:
            rows = db.execute(f'SELECT payload FROM live_test_signals {where}ORDER BY epoch DESC{tail}',
                              args + ([int(limit)] if limit else [])).fetchall()
        return [json.loads(r['payload']) for r in rows]

    # shortcut: pruning old signal rows would leave these totals high until the dashboard restarts; reset then
    _SIGNAL_COUNTS = {}      # db path -> (last row id counted, {symbol: [signals, no_fills]})

    def signal_counts(self):
        """{symbol: (signals, no_fills)} counted by SQLite (base_symbol, else symbol for older rows). Signal rows are
        insert-only, so a running total per database adds just the rows new since the last call."""
        key = str(getattr(self.store, 'path', id(self.store)))
        last, totals = self._SIGNAL_COUNTS.get(key, (0, {}))
        with self.store.connect() as db:
            top = db.execute('SELECT MAX(id) FROM live_test_signals').fetchone()[0] or 0
            if top < last:                                   # table emptied / replaced: count from scratch
                last, totals = 0, {}
            rows = db.execute("SELECT COALESCE(json_extract(payload,'$.base_symbol'),json_extract(payload,'$.symbol')) s,"
                              " COUNT(*), SUM(json_extract(payload,'$.event')='NO_FILL') FROM live_test_signals"
                              " WHERE id>? AND id<=? GROUP BY s", (last, top)).fetchall()
        totals = {k: list(v) for k, v in totals.items()}
        for sym, n, no_fill in rows:
            if sym:
                t = totals.setdefault(sym, [0, 0]); t[0] += n; t[1] += no_fill or 0
        self._SIGNAL_COUNTS[key] = (top, totals)
        return {k: tuple(v) for k, v in totals.items()}

    def _load(self):
        with self.store.connect() as db:
            for r in db.execute("SELECT * FROM live_test_agents WHERE status!='REMOVED'"):   # retired: trades kept only
                cfg = json.loads(r['config'])
                agent = build_agent(r['strategy_id'], cfg)
                if agent is None:
                    continue
                la = LiveAgent(agent, r['symbol'], r['status'])
                meta = json.loads(r['state'] or '{}')
                la.state = meta.get('state', {})
                la.last_tick_epoch = meta.get('last_tick')
                la.last_signal = meta.get('last_signal')
                la.feed_status = meta.get('feed', 'WAITING')
                self.agents[la.id] = la
            for la in self.agents.values():
                rows = db.execute('SELECT payload FROM live_test_positions WHERE agent_id=?', (la.id,)).fetchall()
                la.open_positions = [json.loads(r['payload']) for r in rows]

    def _load_positions(self, la):
        with self.store.connect() as db:
            rows = db.execute('SELECT payload FROM live_test_positions WHERE agent_id=?', (la.id,)).fetchall()
        la.open_positions = [json.loads(r['payload']) for r in rows]

    def _sync(self):
        """Pick up start/pause and newly registered agents written by the dashboard server."""
        with self.store.connect() as db:
            rows = list(db.execute("SELECT * FROM live_test_agents WHERE status!='REMOVED'"))
        seen = set()
        for r in rows:
            seen.add(r['id'])
            if r['id'] in self.agents:
                self.agents[r['id']].status = r['status']
            else:
                agent = build_agent(r['strategy_id'], json.loads(r['config']))
                if agent:
                    la = LiveAgent(agent, r['symbol'], r['status'])
                    self.agents[r['id']] = la
                    self._load_positions(la)
        for aid in list(self.agents):
            if aid not in seen:
                del self.agents[aid]

    # ---- per-cycle run ----
    def run(self, market, now=None):
        """Advance every RUNNING agent one sampled observation. `market` is ReadOnlyMarketData."""
        now = time.time() if now is None else now
        self._sync()
        self._tick_cache = {}
        touched = 0
        with self.store.connect() as db:            # one transaction for the whole cycle
            self._batch = db
            try:
                for la in list(self.agents.values()):
                    if la.status != 'RUNNING':
                        # Paused: no new entries, but an open trade keeps following its own exit rules
                        # (stop moves, partial, SL/TP, time exit). A promoted agent's live trade mirrors it.
                        if la.open_positions and not getattr(la.agent, 'tick_mode', False):
                            try:
                                self._monitor_only(la, market, now)
                            except Exception as exc:
                                la.state['_run_note'] = str(exc)[:200]
                        continue
                    touched += 1
                    try:
                        self._run_agent(la, market, now)
                    except Exception as exc:        # one broken agent never costs the others their cycle
                        la.state['_run_note'] = str(exc)[:200]
                        logging.warning('Live Test agent %s skipped this cycle: %s', la.id, exc)
            finally:
                self._batch = None
        return touched

    # ---- live trading rules, applied to the simulation as well ----
    def _weekend(self, symbol, q, strategy_id=None):
        """True from Friday 20:00 MT5 server time (quote time is UTC: the broker offset is added)
        for pairs the live account must hold flat
        (strategies in weekend_close.keep_open_strategies, e.g. B6, are exempt exactly as live)."""
        try:
            cfg = getattr(self, 'rules_cfg', None)
            server = q.time + float((cfg or {}).get('tick_timestamp_offset_hours') or 0) * 3600
            return weekend_closing_time(symbol, server, cfg, strategy_id)
        except Exception:
            return False

    def _weekend_close(self, la, q, now):
        """Close every open simulated position at market, as the live account does on Friday evening."""
        for pos in la.open_positions:
            buy = pos['side'] == 'BUY'
            Simulator._close(pos, now, q.bid if buy else q.ask, round(q.ask - q.bid, q.digits),
                             WEEKEND_CLOSE, pos['data_quality_status'])
            self._save_position(pos)
        la.open_positions = []

    @staticmethod
    def _live_entry_block(signal, q):
        """The live entry check this signal would fail (None = the live account could take it)."""
        entry = signal.get('entry_price') or (q.ask if signal['side'] == 'BUY' else q.bid)
        risk = abs(float(entry) - float(signal['initial_sl']))
        if risk > 0 and q.ask - q.bid > LIVE_MAX_SPREAD_SHARE * risk:
            return 'SPREAD_OVER_25PCT_OF_STOP', f'spread {q.ask - q.bid:g} > 25% of stop distance {risk:g}'
        return None

    def _monitor_positions(self, la, market, symbol, q, now, max_gap):
        still_open = []
        tick_ok = market_has_ticks(market)
        manage = getattr(la.agent, 'manage_position', None)   # optional: an agent's own trail / max hold
        for pos in la.open_positions:
            if manage is not None:
                try:
                    manage(pos, market, symbol, now)
                except Exception:
                    pass                                    # a failed update keeps the last stop
            ticks = self._position_ticks(market, symbol, pos, now) if tick_ok else None
            updated, closed = Simulator.monitor(pos, q, now, max_gap, ticks=ticks)
            self._save_position(updated)
            if not closed:
                still_open.append(updated)
        la.open_positions = still_open

    def _position_ticks(self, market, symbol, pos, now):
        """Ticks in (last check, now] for one position: one fetch per symbol per cycle, shared by every
        agent on it. None = fall back to the single quote (gap over the catch-up cap, or the fetch failed);
        a 'tick' trade then becomes 'sample' for good."""
        # From the newest tick already walked (not the PC clock: a tick stamped before `now` may arrive
        # after it); the cap counts open-market time only, so a rollover or weekend does not exceed it.
        if pos.get('exit_check') == 'sample':
            return None                                   # 'sample' is for good: skip the ever-growing gap count
        since = pos.get('last_tick_epoch') or pos.get('last_sample_epoch', now)
        since = min(since, pos.get('last_sample_epoch', now))
        ticks = None
        if unexplained_gap_seconds(since, now, pos.get('symbol')) <= TICK_CATCHUP_SECONDS:
            cache = self.__dict__.setdefault('_tick_cache', {})
            hit = cache.get((symbol, now))
            if hit is None or (hit[1] is not None and hit[0] > since):
                start = min(since, hit[0]) if hit else since
                try:
                    hit = (start, market.ticks(symbol, start, now))
                except Exception:
                    hit = (start, None)
                if len(cache) > 256:
                    cache.clear()
                cache[(symbol, now)] = hit
            if hit[1] is not None:
                ticks = [t for t in hit[1] if since < t[0] <= now]
        if ticks is None and pos.get('exit_check') == 'tick':
            pos['exit_check'] = 'sample'
        return ticks

    def _monitor_only(self, la, market, now):
        """Advance a PAUSED agent's open simulated positions (never opens a new one)."""
        symbol = market.resolve_symbol(la.base_symbol) if hasattr(market, 'resolve_symbol') else la.base_symbol
        if not symbol:
            return
        try:
            q = market.quote(symbol, now=now)
        except Exception:
            return                                  # closed / feed down: try again next cycle
        max_gap = la.agent.config.get('max_gap_seconds', self.max_gap_default)
        self._monitor_positions(la, market, symbol, q, now, max_gap)
        if la.open_positions and self._weekend(symbol, q, la.agent.strategy_id):
            self._weekend_close(la, q, now)
        self._save_agent(la)

    def _run_tick_agent(self, la, market, now):
        """Tick-mode agents (TrailFlip): replay every MT5 tick since the agent's previous cycle, so a
        15 s cycle does not hide what happened in between. Same read-only adapter, same trade records."""
        cfg = la.agent.config
        symbol = market.resolve_symbol(la.base_symbol) if hasattr(market, 'resolve_symbol') else la.base_symbol
        if not symbol:
            la.feed_status = 'SYMBOL_UNAVAILABLE'
            self._save_agent(la)
            return
        la.symbol = symbol
        try:
            q = market.quote(symbol, now=now)
        except Exception as exc:          # closed or stale: nothing is lost, the next cycle catches up
            la.feed_status = 'STALE_OR_CLOSED'
            la.state['_feed_note'] = str(exc)
            self._save_agent(la)
            return
        la.last_tick_epoch = q.time
        la.feed_status = 'LIVE' if (market.is_fresh(q) if hasattr(market, 'is_fresh') else True) else 'STALE'
        st, pos = la.state, (la.open_positions[0] if la.open_positions else None)
        last = st.get('tick_t')
        if not last or now - last > cfg.get('max_catchup_seconds', 86400):
            gone = la.agent.abandon(st, pos, max(q.time, now - 60), q.bid, q.ask, q.digits)
            if gone is not None:
                self._save_position(gone)
            pos, la.open_positions = None, []
        start = st['tick_t']
        ticks = market.ticks(symbol, start, now)
        minutes = int((now - start) // 60) + 2
        m1 = market.candles(symbol, 'M1', min(2000, minutes + 60), now=now)
        closed, pos = la.agent.run_ticks(st, pos, ticks, m1, q.point, q.digits, symbol, la.id)
        for t in closed:
            self._save_position(t)
        if pos is not None:
            self._save_position(pos)
        la.open_positions = [pos] if pos is not None else []
        if closed or pos is not None:
            last_pos = pos or closed[-1]
            la.last_signal = dict(side=last_pos['side'], reason=last_pos['signal_reason'], epoch=last_pos['entry_time'])
        self._save_agent(la)

    def _run_agent(self, la, market, now):
        if getattr(la.agent, 'tick_mode', False):
            return self._run_tick_agent(la, market, now)
        cfg = la.agent.config
        max_gap = cfg.get('max_gap_seconds', self.max_gap_default)
        symbol = market.resolve_symbol(la.base_symbol) if hasattr(market, 'resolve_symbol') else la.base_symbol
        if not symbol:
            la.feed_status = 'SYMBOL_UNAVAILABLE'
            self._save_agent(la)
            return
        la.symbol = symbol
        try:
            q = market.quote(symbol, now=now)
        except Exception as exc:
            la.feed_status = 'STALE_OR_CLOSED'
            la.state['_feed_note'] = str(exc)
            if isinstance(exc, MarketClosed):
                # Scheduled pause (daily rollover / weekend): no new entries, positions stay valid.
                # When prices return, monitor() checks that the market was really closed meanwhile.
                self._save_agent(la)
                return
            # Feed down: no new entries. Flag open positions as having a data gap.
            for pos in la.open_positions:
                if pos['data_quality_status'] == VALID:
                    pos['data_quality_status'] = DATA_GAP
                    self._save_position(pos)
            self._save_agent(la)
            return
        fresh = market.is_fresh(q) if hasattr(market, 'is_fresh') else True
        la.last_tick_epoch = q.time
        la.feed_status = 'LIVE' if fresh else 'STALE'
        # 1) monitor existing open positions (stop/target on every tick since the last cycle)
        self._monitor_positions(la, market, symbol, q, now, max_gap)
        # 1b) weekend rule (as live): from Friday 20:00 MT5 time, close and open nothing new
        weekend = self._weekend(symbol, q, la.agent.strategy_id)
        if weekend and la.open_positions:
            self._weekend_close(la, q, now)
        # 2) look for a new entry (only when fresh and under the position cap)
        if fresh and len(la.open_positions) < cfg.get('max_positions', 1):
            try:
                candles = market.candles(symbol, la.agent.timeframe, 50, now=now)
                if getattr(la.agent, 'needs_market', False):
                    signal = la.agent.evaluate(now, q, candles, q.point, la.state, market=market, symbol=symbol)
                else:
                    signal = la.agent.evaluate(now, q, candles, q.point, la.state)
            except Exception as exc:
                signal = None
                la.state['_eval_note'] = str(exc)
            # The agent still evaluates every cycle (its own state stays in step); a signal the live
            # account could not take is logged as SKIP instead of becoming a simulated trade.
            # A variant's rules are fixed in its config: the dashboard hooks of promoted agents never apply.
            rules = cfg.get('variant_rules') if live_test_variant.is_variant(cfg) else None
            mgmt = None if rules else getattr(self, 'management', None)
            adjust = getattr(mgmt, 'entry_signal', None)
            stop_block = None
            if signal and rules:
                signal, stop_block = live_test_variant.adjust_signal(rules, signal, q)
            elif signal and adjust:                     # a promoted agent's own fixed stop (as live)
                signal, stop_block = adjust(la.id, signal, q)
            block = (('WEEKEND_RULE', 'Friday close: no new entries until the market reopens') if weekend
                     else stop_block or self._live_entry_block(signal, q)) if signal else None
            hours = getattr(mgmt, 'entry_block', None)
            if signal and not block and rules:
                block = live_test_variant.entry_block(
                    rules, now, (self.rules_cfg or {}).get('tick_timestamp_offset_hours') or 0)
            elif signal and not block and hours:        # a promoted agent's own trading hours (as live)
                block = hours(la.id, now)
            if block:
                la.state.setdefault('_emit', []).append(dict(
                    event='SKIP', reason=block[0], detail=block[1], side=signal['side'],
                    signal_reason=signal.get('signal_reason'), epoch=now))
                signal = None
            self._drain_signal_log(la, symbol, now)
            if signal:
                pos = Simulator.open(la, signal, q, now)
                if market_has_ticks(market):
                    pos['exit_check'] = 'tick'
                if rules:
                    live_test_variant.apply_exits(pos, rules)
                elif mgmt:
                    pos.update(mgmt(la.id, pos) or {})
                la.open_positions.append(pos)
                la.last_signal = dict(side=signal['side'], reason=signal['signal_reason'], epoch=now)
                self._save_position(pos)
        self._save_agent(la)

    # ---- reporting ----
    def trades(self, agent_id=None, limit=None):
        with self.store.connect() as db:
            if agent_id:
                rows = db.execute('SELECT payload FROM live_test_trades WHERE agent_id=? ORDER BY closed_epoch DESC',
                                  (agent_id,)).fetchall()
            else:
                rows = db.execute('SELECT payload FROM live_test_trades ORDER BY closed_epoch DESC').fetchall()
        out = [json.loads(r['payload']) for r in rows]
        return out[:limit] if limit else out

    def history(self, since=None, until=None):
        """Every closed trade in [since, until), newest first, with only the CSV fields (the report holds the newest 1,000)."""
        with self.store.connect() as db:
            rows = db.execute('SELECT payload FROM live_test_trades WHERE closed_epoch>=? AND closed_epoch<? '
                              'ORDER BY closed_epoch DESC',
                              (since if since is not None else float('-inf'),
                               until if until is not None else float('inf'))).fetchall()
        keys = ('agent_id', *self.CSV_FIELDS)
        return [{k: t[k] for k in keys if k in t} for t in (json.loads(r['payload']) for r in rows)]

    def report(self, now=None, since=None, until=None):
        now = time.time() if now is None else now
        # One query, newest first, grouped per agent here (a query per agent took seconds at ~300 agents).
        # since/until (epoch, until exclusive) limit the closed trades behind stats and the trade list.
        with self.store.connect() as db:
            rows = db.execute('SELECT agent_id, payload FROM live_test_trades WHERE closed_epoch>=? AND closed_epoch<? '
                              'ORDER BY closed_epoch DESC',
                              (since if since is not None else float('-inf'),
                               until if until is not None else float('inf'))).fetchall()
        everything, by_agent = [], {}
        for r in rows:
            t = json.loads(r['payload'])
            everything.append(t)
            by_agent.setdefault(r['agent_id'], []).append(t)
        stats = {}
        agents = []
        current = current_live_versions(self.store)
        for la in self.agents.values():
            trades = by_agent.get(la.id, [])
            stats[la.id] = compute_stats(trades)
            agents.append(dict(
                id=la.id, strategy_id=la.agent.strategy_id, label=la.agent.label(),
                symbol=la.symbol, base_symbol=la.base_symbol, config_id=la.agent.config_id,
                strategy_version=la.agent.version, status=la.status, feed_status=la.feed_status,
                last_tick_epoch=la.last_tick_epoch, last_tick_myt=myt_iso(la.last_tick_epoch),
                last_signal=la.last_signal, config=la.agent.config,
                open_positions=[self._public_pos(p, now) for p in la.open_positions],
                superseded=is_superseded(la.agent.strategy_id, la.id, current),
                stats=stats[la.id],
                stats_tick=compute_stats([t for t in trades if t.get('exit_check') == 'tick']),
                tick_state=la.agent.status_view(la.state, la.open_positions[0] if la.open_positions else None)
                if getattr(la.agent, 'tick_mode', False) else None))
        recent = []
        for t in everything[:1000]:
            recent.append(dict(t, closed_myt=myt_iso(t.get('exit_time')), entry_myt=myt_iso(t.get('entry_time'))))
        recent_signals = []
        for s in self.signals(limit=1000):
            recent_signals.append(dict(s, epoch_myt=myt_iso(s.get('epoch'))))
        return dict(status='OK', server_epoch=now, simulation=True,
                    note='All entries, positions, exits and P/L are SIMULATED on live market data. '
                         'Read-only feed; no orders are sent to MT5.',
                    agents=agents, recent_trades=recent, recent_signals=recent_signals,
                    by_symbol=self._by_symbol(stats))

    def _by_symbol(self, stats=None):
        """Per-symbol performance roll-up (R-based, comparable across instruments)."""
        acc = {}

        def row(sym):
            return acc.setdefault(sym, dict(symbol=sym, agents=0, running=0, feed='—',
                                            signals=0, no_fill=0, closed=0, valid=0, wins=0,
                                            net_r=0.0, data_gap=0, win_rate=None))
        for la in self.agents.values():
            d = row(la.base_symbol)
            d['agents'] += 1
            if la.status == 'RUNNING':
                d['running'] += 1
                d['feed'] = la.feed_status
            st = stats[la.id] if stats is not None and la.id in stats else compute_stats(self.trades(la.id))
            d['closed'] += st['total_trades']; d['valid'] += st['valid_trades']
            d['wins'] += st['wins']; d['net_r'] += st['net_r']; d['data_gap'] += st['affected_by_data']
        for sym, (n, no_fill) in self.signal_counts().items():
            d = acc.get(sym)
            if d:
                d['signals'] += n; d['no_fill'] += no_fill
        for d in acc.values():
            d['net_r'] = round(d['net_r'], 4)
            d['win_rate'] = (d['wins'] / d['valid']) if d['valid'] else None
        return sorted(acc.values(), key=lambda r: r['symbol'])

    @staticmethod
    def _public_pos(p, now):
        return dict(p, signal_time_myt=myt_iso(p.get('signal_time')), entry_time_myt=myt_iso(p.get('entry_time')),
                    age_seconds=round(now - p.get('entry_time', now)))

    # ---- CSV ----
    CSV_FIELDS = ['trade_id', 'strategy_id', 'strategy_version', 'config_id', 'symbol', 'timeframe',
                  'session', 'side', 'signal_reason', 'signal_time', 'trigger_price', 'entry_time',
                  'entry_price', 'initial_sl', 'initial_tp', 'entry_spread', 'exit_time', 'exit_price',
                  'exit_spread', 'exit_reason', 'duration_seconds', 'price_pnl', 'pnl_r',
                  'data_quality_status',
                  # structure columns shared across the Live Test agents (empty where N/A):
                  'signal_id', 'config_variant', 'setup', 'h4_liquidity_type', 'h4_target_price',
                  'ltf_swing_time', 'ltf_swing_level', 'sweep_time', 'sweep_extreme',
                  'fvg_high', 'fvg_low', 'fvg_confirm_time', 'fvg_midpoint', 'fill_price',
                  'ref_high', 'ref_low', 'choch_time', 'choch_level', 'target_level',
                  'mfe_r', 'mae_r']

    _CSV_TIME_FIELDS = ('signal_time', 'entry_time', 'exit_time', 'ltf_swing_time',
                        'sweep_time', 'fvg_confirm_time', 'choch_time')

    def csv_rows(self, agent_id=None):
        rows = []
        for t in self.trades(agent_id):
            r = dict(t)
            for k in self._CSV_TIME_FIELDS:
                if r.get(k) is not None:
                    r[k] = iso_utc(r.get(k))
            rows.append({k: r.get(k, '') for k in self.CSV_FIELDS})
        return rows

    # ---- signal log (NO_FILL / cancelled / skipped setups), exportable ----
    SIGNAL_CSV_FIELDS = ['epoch', 'event', 'reason', 'detail', 'strategy_id', 'config_id', 'symbol',
                         'side', 'signal_id', 'setup', 'h4_liquidity_type', 'h4_target_price',
                         'selection_reason', 'ltf_swing_time', 'ltf_swing_level', 'sweep_time',
                         'sweep_extreme', 'fvg_high', 'fvg_low', 'fvg_confirm_time', 'fvg_midpoint',
                         'ref_high', 'ref_low', 'choch_time', 'choch_level', 'target_level']
    _SIGNAL_TIME_FIELDS = ('ltf_swing_time', 'sweep_time', 'fvg_confirm_time', 'choch_time')

    def signals_csv_rows(self, agent_id=None):
        rows = []
        for s in self.signals(agent_id):
            r = dict(s)
            r['epoch'] = iso_utc(r.get('epoch'))
            for k in self._SIGNAL_TIME_FIELDS:
                if r.get(k) is not None:
                    r[k] = iso_utc(r.get(k))
            rows.append({k: r.get(k, '') for k in self.SIGNAL_CSV_FIELDS})
        return rows


# --------------------------------------------------------------------------- agent factory
def build_agent(strategy_id, config):
    agent = _build_agent(strategy_id, config)
    rules = (config or {}).get('variant_rules')
    if agent is not None and live_test_variant.is_variant(config):
        base_label = agent.label
        agent.label = lambda: f"{base_label()} · variant: {live_test_variant.describe(rules)}"
    return agent


def _build_agent(strategy_id, config):
    if strategy_id == PrevCandleBreakoutH1.strategy_id:
        return PrevCandleBreakoutH1(config)
    if strategy_id == CounterTrendScalper.strategy_id:
        return CounterTrendScalper(config)
    if strategy_id == CmsSupportResistanceFlip.strategy_id:
        return CmsSupportResistanceFlip(config)
    if strategy_id == CmsFakeoutV1.strategy_id:
        return CmsFakeoutV1(config)
    if strategy_id == CmsSupplyDemand.strategy_id:
        return CmsSupplyDemand(config)
    if strategy_id == CmsSsr.strategy_id:
        return CmsSsr(config)
    if strategy_id == 'H4_LIQ_SWEEP_FVG':
        try:
            from live_test_h4_liq import H4LiquiditySweepFVG
            return H4LiquiditySweepFVG(config)
        except Exception:
            return None
    if strategy_id == 'ORB_BREAKOUT_RETEST':
        try:
            from live_test_orb import ORBAgent
            return ORBAgent(config)
        except Exception:
            return None
    if strategy_id == 'CRT_H1_M5':
        try:
            from live_test_crt import CrtH1M5
            return CrtH1M5(config)
        except Exception:
            return None
    if strategy_id == 'H4_SWING_SWEEP_FVG_ENGULF':
        try:
            from live_test_h4_swing import H4SwingSweepFVGEngulf
            return H4SwingSweepFVGEngulf(config)
        except Exception:
            return None
    if strategy_id == 'NY_SWEEP_LONDON':
        try:
            from live_test_ny_london import NYSweepLondon
            return NYSweepLondon(config)
        except Exception:
            return None
    if strategy_id == 'INVERSE_FVG_RETEST':
        try:
            from live_test_ifvg import InverseFvgRetest
            return InverseFvgRetest(config)
        except Exception:
            return None
    if strategy_id == 'SNR_ZONES':
        try:
            from live_test_snr import SnrZones
            return SnrZones(config)
        except Exception:
            return None
    if strategy_id == 'EW_IMPULSE':
        try:
            from live_test_elliott import ElliottImpulse
            return ElliottImpulse(config)
        except Exception:
            return None
    if strategy_id == 'B6_GUIDE':
        try:
            from live_test_b6 import B6Guide
            return B6Guide(config)
        except Exception:
            return None
    if strategy_id == 'MOMENTUM_M5_M1':
        try:
            from live_test_momentum import MomentumM5M1
            return MomentumM5M1(config)
        except Exception:
            return None
    if strategy_id == 'ADVOCATE_EMA_PULLBACK':
        try:
            from live_test_advocate import AdvocateEmaPullback
            return AdvocateEmaPullback(config)
        except Exception:
            return None
    if strategy_id == 'OB_BREAKOUT_M30':
        try:
            from live_test_ob_breakout import ObBreakoutM30
            return ObBreakoutM30(config)
        except Exception:
            return None
    if strategy_id == 'LONDON_ORB':
        try:
            from live_test_london_orb import LondonOrb
            return LondonOrb(config)
        except Exception:
            return None
    if strategy_id == 'XAU_M5_IMPULSE_PB':
        try:
            from live_test_impulse_pb import ImpulsePullback
            return ImpulsePullback(config)
        except Exception:
            return None
    if strategy_id == 'XAU_WILLIAMS_VBO':
        try:
            from live_test_vbo import WilliamsVbo
            return WilliamsVbo(config)
        except Exception:
            return None
    if strategy_id == 'XAU_SARFLIP':
        try:
            from live_test_sarflip import SarFlip
            return SarFlip(config)
        except Exception:
            return None
    if strategy_id == 'D1_BREAKOUT':
        try:
            from live_test_d1_breakout import DailyBreakout
            return DailyBreakout(config)
        except Exception:
            return None
    if strategy_id in ('XAU_H4_WEEKLY_BRK', 'XAU_H1_SESSION_MOM'):
        try:
            from live_test_gold_lab import H1SessionMomentum, H4WeeklyBreakout
            return (H4WeeklyBreakout if strategy_id == 'XAU_H4_WEEKLY_BRK' else H1SessionMomentum)(config)
        except Exception:
            return None
    if strategy_id == 'BTC_OB_BREAKOUT':
        try:
            from live_test_btc_ob import BtcObBreakout
            return BtcObBreakout(config)
        except Exception:
            return None
    if strategy_id == 'XAU_D1_NR7':
        try:
            from live_test_nr7 import D1Nr7
            return D1Nr7(config)
        except Exception:
            return None
    if strategy_id == 'XAU_D1_DONCHIAN_W1':
        try:
            from live_test_d1_donchian import D1DonchianW1
            return D1DonchianW1(config)
        except Exception:
            return None
    if strategy_id == 'XAU_TSMOM40_PB':
        try:
            from live_test_tsmom import Tsmom40Pullback
            return Tsmom40Pullback(config)
        except Exception:
            return None
    if strategy_id == 'XAU_H1_DONCHIAN':
        try:
            from live_test_h1_donchian import H1Donchian
            return H1Donchian(config)
        except Exception:
            return None
    if strategy_id == 'XAU_D1PB_TRAIL':
        try:
            from live_test_d1pb import D1PullbackTrail
            return D1PullbackTrail(config)
        except Exception:
            return None
    if strategy_id == 'EMA_PULLBACK':
        try:
            from live_test_ema_pullback import EmaPullback
            return EmaPullback(config)
        except Exception:
            return None
    if strategy_id == 'VIP_CLONE':
        try:
            from live_test_vip_clone import VipClone
            return VipClone(config)
        except Exception:
            return None
    if strategy_id == 'VIP_SIGNALS':
        try:
            from live_test_vip import VipSignals
            return VipSignals(config)
        except Exception:
            return None
    if strategy_id == 'ASIA_BREAK':
        try:
            from live_test_asia_break import AsiaBreak
            return AsiaBreak(config)
        except Exception:
            return None
    if strategy_id == 'XAU_EMA3_H1':
        try:
            from live_test_ema3 import Ema3Pullback
            return Ema3Pullback(config)
        except Exception:
            return None
    if strategy_id == 'XAU_SWING_VP_M15':
        try:
            from live_test_swing_vp import SwingVpM15
            return SwingVpM15(config)
        except Exception:
            return None
    if strategy_id == 'XAU_SWING_VP_H4':
        try:
            from live_test_swing_vp import SwingVp
            return SwingVp(config)
        except Exception:
            return None
    if strategy_id == 'ORB_FRVP_POC':
        try:
            from live_test_orb_frvp import OrbFrvp
            return OrbFrvp(config)
        except Exception:
            return None
    if strategy_id == 'FRVP_VA_REJECT':
        try:
            from live_test_va_reject import VaReject
            return VaReject(config)
        except Exception:
            return None
    if strategy_id == 'TREND_PULLBACK_M5':
        try:
            from live_test_trend_pullback import TrendPullbackM5
            return TrendPullbackM5(config)
        except Exception:
            return None
    if strategy_id == 'AMD_PO3':
        try:
            from live_test_amd import AmdPowerOfThree
            return AmdPowerOfThree(config)
        except Exception:
            return None
    if strategy_id == 'LIVE_BBMA':
        try:
            from live_test_bbma import LiveBBMA
            return LiveBBMA(config)
        except Exception:
            return None
    if strategy_id == 'CONFLUENCE_SCORE':
        try:
            from live_test_confluence import ConfluenceScore
            return ConfluenceScore(config)
        except Exception:
            return None
    if strategy_id == 'BBMA_H4':
        try:
            from live_test_bbma import BbmaH4
            return BbmaH4(config)
        except Exception:
            return None
    if strategy_id == 'CONFLUENCE_SKIP':
        try:
            from live_test_confluence import ConfluenceSkip
            return ConfluenceSkip(config)
        except Exception:
            return None
    if strategy_id == 'CONFLUENCE_SESSION':
        try:
            from live_test_confluence import ConfluenceSession
            return ConfluenceSession(config)
        except Exception:
            return None
    if strategy_id == 'CONFLUENCE_WIDE':
        try:
            from live_test_confluence import ConfluenceWide
            return ConfluenceWide(config)
        except Exception:
            return None
    if strategy_id == 'CONFLUENCE_RSI':
        try:
            from live_test_confluence import ConfluenceRsi
            return ConfluenceRsi(config)
        except Exception:
            return None
    if strategy_id == 'LIVE_CONFLUENCE':
        try:
            from live_test_confluence import LiveConfluence
            return LiveConfluence(config)
        except Exception:
            return None
    if strategy_id == 'LIVE_ORB':
        try:
            from live_test_live_orb import LiveORB
            return LiveORB(config)
        except Exception:
            return None
    return None


CORE_AGENTS = (PrevCandleBreakoutH1, CounterTrendScalper, CmsSupportResistanceFlip,
               CmsFakeoutV1, CmsSupplyDemand, CmsSsr)


def live_test_extra_symbols(cfg):
    """`live_test_extra_symbols` in config: pairs tested in Live Test ONLY. They are never added to the
    live scanners or the executor (those read `symbols` / `confluence.symbols`)."""
    raw = (cfg or {}).get('live_test_extra_symbols') or []
    return [s for s in raw if isinstance(s, str) and s] if isinstance(raw, list) else []


def live_test_symbols(cfg):
    """Pairs the default agents run on. `live_test_symbols` in config overrides; otherwise the
    dashboard's configured pairs (`symbols`); otherwise XAUUSD. Then `live_test_extra_symbols`
    (Live Test only) is appended. XAUUSD is listed first, de-duped."""
    cfg = cfg or {}
    raw = list(cfg.get('live_test_symbols') or cfg.get('symbols') or ['XAUUSD']) + live_test_extra_symbols(cfg)
    out = []
    for s in (['XAUUSD'] if 'XAUUSD' in raw else []) + raw:
        if isinstance(s, str) and s and s not in out:
            out.append(s)
    return out


def _add_trail_variant(engine, strategy_id, cfg, base, extra=None):
    """Register strategy_id with its TRAIL_1R config (plus `extra`) beside the baseline, in the baseline's
    state. Added once: a variant the user removed stays removed."""
    parent_agent = build_agent(strategy_id, cfg)
    if parent_agent is None:
        return
    var = build_agent(strategy_id, {**cfg, **type(parent_agent).TRAIL_1R, **(extra or {})})
    vid = f"{var.strategy_id}|{base}|{var.config_id}"
    if vid in engine.agents:
        return
    with engine.store.connect() as db:
        if db.execute('SELECT 1 FROM live_test_agents WHERE id=?', (vid,)).fetchone():
            return
    parent = engine.agents.get(f"{parent_agent.strategy_id}|{base}|{parent_agent.config_id}")
    engine.register(var, base, parent.status if parent and parent.status == 'RUNNING' else 'PAUSED')


def h4_liq_timeframes(cfg):
    """Entry timeframes to register the H4 Liquidity Sweep + FVG agent on. Baseline is M5 for
    every symbol; config `h4_liq.timeframes` can add M15 and/or M1 as separate agents."""
    tfs = ((cfg or {}).get('h4_liq') or {}).get('timeframes') or ['M5']
    out = []
    for tf in tfs:
        if tf in ('M1', 'M5', 'M15') and tf not in out:
            out.append(tf)
    return out or ['M5']


def snr_agent_configs(cfg, base):
    """S&R Zones configs for one pair: `snr.modes` (default BOUNCE and RETEST; FAKEOUT optional) x
    regime filter off/on (`snr.regime_filter_variants`, default both), plus `snr.symbol_overrides`."""
    s = (cfg or {}).get('snr') or {}
    modes = [m for m in (s.get('modes') or ['BOUNCE', 'RETEST']) if m in ('BOUNCE', 'RETEST', 'FAKEOUT')]
    filters = s.get('regime_filter_variants') or [False, True]
    ov = (s.get('symbol_overrides') or {}).get(base) or {}
    return [{'mode': m, 'regime_filter': bool(f), **ov} for m in modes for f in filters]


def elliott_agent_configs(cfg, base):
    """Elliott Wave configs for one pair: `elliott.modes` (default WAVE3 and WAVE5) x
    `elliott.regime_filter_variants` (default off only), plus `elliott.symbol_overrides`."""
    s = (cfg or {}).get('elliott') or {}
    modes = [m for m in (s.get('modes') or ['WAVE3', 'WAVE5']) if m in ('WAVE3', 'WAVE5')]
    filters = s.get('regime_filter_variants') or [False]
    ov = (s.get('symbol_overrides') or {}).get(base) or {}
    return [{'mode': m, 'regime_filter': bool(f), **ov} for m in modes for f in filters]


def b6_agent_configs(cfg, base):
    """B6 Guide configs for one pair: `b6.modes` (default REJECTION, REJECTION_LIMIT and BMS) x
    `b6.key_level_variants` (previous-week OHLC filter; default off and on), plus `b6.symbol_overrides`,
    plus the same modes on D1 candles."""
    s = (cfg or {}).get('b6') or {}
    modes = [m for m in (s.get('modes') or ['REJECTION', 'REJECTION_LIMIT', 'BMS'])
             if m in ('REJECTION', 'REJECTION_LIMIT', 'BMS')]
    klv = s.get('key_level_variants') or [False, True]
    ov = (s.get('symbol_overrides') or {}).get(base) or {}
    out = [{'mode': m, 'key_levels': bool(k), **ov} for m in modes for k in klv]
    # D1 paper test (16 Dec 2026 timeframe study: only daily candles were positive over 1 year); key levels
    # filter almost nothing on D1, so no copies with them. `b6.d1: false` turns it off.
    if s.get('d1', True):
        out += [{'mode': m, 'key_levels': False, **ov, 'entry_timeframe': 'D1'} for m in modes]
    return out


def confluence_score_agents(cfg):
    """Live-Test-only Confluence agents at fixed minimum scores (`confluence_test.scores`, default 3 and 5)."""
    from live_test_confluence import ConfluenceScore
    scores = ((cfg or {}).get('confluence_test') or {}).get('scores') or [3, 5]
    return [ConfluenceScore.for_score(cfg or {}, s) for s in scores if s in (1, 2, 3, 4, 5)]


def confluence_skip_agents(cfg, store=None):
    """[(agent, base)] Live-Test-only copies of each pair's live Confluence agent with another "skip if
    extended" limit (`confluence_test.skip_limits`, default [1.25]); none where it equals the live limit."""
    from live_test_confluence import ConfluenceSkip
    limits = ((cfg or {}).get('confluence_test') or {}).get('skip_limits') or [1.25]
    out = []
    for live, base in live_strategy_agents(cfg, store):
        if live.strategy_id != 'LIVE_CONFLUENCE':
            continue
        for x in limits:
            if isinstance(x, (int, float)) and x > 0 and float(x) != float(live.config.get('skip_extended_r') or 0):
                out.append((ConfluenceSkip.for_limit(live, x), base))
    return out


def confluence_session_agents(cfg, store=None):
    """[(agent, base)] Live-Test-only copies of the live Confluence agent that skip 09:00-15:00 MYT, on
    metals and crypto only (`confluence_test.session_pairs`, default live_test_confluence.SESSION_PAIRS)."""
    from live_test_confluence import ConfluenceSession, SESSION_PAIRS
    pairs = set(((cfg or {}).get('confluence_test') or {}).get('session_pairs') or SESSION_PAIRS)
    return [(ConfluenceSession.for_live(live), base) for live, base in live_strategy_agents(cfg, store)
            if live.strategy_id == 'LIVE_CONFLUENCE' and base in pairs]


def confluence_rsi_agents(cfg, store=None):
    """[(agent, base)] Live-Test-only copies of the live Confluence agent with the H4/H1 RSI momentum check,
    on the low-cost pairs only (`confluence_test.rsi_pairs`, default live_test_confluence.RSI_PAIRS)."""
    from live_test_confluence import ConfluenceRsi, RSI_PAIRS
    pairs = set(((cfg or {}).get('confluence_test') or {}).get('rsi_pairs') or RSI_PAIRS)
    return [(ConfluenceRsi.for_live(live), base) for live, base in live_strategy_agents(cfg, store)
            if live.strategy_id == 'LIVE_CONFLUENCE' and base in pairs]


def bbma_h4_agents(cfg, store=None):
    """[(agent, base)] Live-Test-only copies of each pair's live BBMA CSA / Momentum re-entry agent with
    the guide's H4 trend filter added (live_test_bbma.BbmaH4)."""
    from live_test_bbma import BbmaH4, H4_SETUPS
    return [(BbmaH4.for_live(a), b) for a, b in live_strategy_agents(cfg, store)
            if a.strategy_id == 'LIVE_BBMA' and a.config.get('setup') in H4_SETUPS]


def replace_versions(engine, strategy_id, wanted, follow=None):
    """Register `wanted` [(agent, base)] for one strategy and retire its other versions (REMOVED: never run
    again, their trades stay in the history). A new version starts RUNNING when the pair had a running
    version of that strategy before, so changing a default setting does not leave the pair paused or
    running two versions side by side. Versions with an open simulated position are kept until it closes.
    follow: a strategy_id whose running pairs also start brand-new agents RUNNING (e.g. the comparison
    agents follow the live Confluence agent of the same pair)."""
    ids = {f'{a.strategy_id}|{b}|{a.config_id}' for a, b in wanted if a is not None}
    with engine.store.connect() as db:
        old = [r for r in db.execute("SELECT id, symbol, status, config FROM live_test_agents "
                                     "WHERE strategy_id=? AND status!='REMOVED'", (strategy_id,))
               if not live_test_variant.is_variant(json.loads(r['config'] or '{}'))]   # user-made variants stay
        busy = {r['agent_id'] for r in db.execute('SELECT DISTINCT agent_id FROM live_test_positions')}
    stale = [r for r in old if r['id'] not in ids and r['id'] not in busy]
    running_pairs = {r['symbol'] for r in old if r['id'] not in ids and r['status'] == 'RUNNING'}
    if follow:
        running_pairs |= {la.base_symbol for la in engine.agents.values()
                          if la.agent.strategy_id == follow and la.status == 'RUNNING'}
    if stale:
        with engine.store.connect() as db:
            db.executemany("UPDATE live_test_agents SET status='REMOVED' WHERE id=?", [(r['id'],) for r in stale])
        for r in stale:
            engine.agents.pop(r['id'], None)
    for agent, base in wanted:
        if agent is None:
            continue
        aid = f'{agent.strategy_id}|{base}|{agent.config_id}'
        if aid not in engine.agents:
            engine.register(agent, base, 'RUNNING' if base in running_pairs else 'PAUSED')


def register_new_version(engine, agent, base, live=()):
    """Register a changed agent once: it takes over Running from the pair's older versions, which are paused with
    their trades kept (an open one still runs to its exit). User-made variants and `live` ids (they trade live) are left alone."""
    if agent is None or f'{agent.strategy_id}|{base}|{agent.config_id}' in engine.agents:
        return
    old = [la for la in engine.agents.values() if la.agent.strategy_id == agent.strategy_id and la.base_symbol == base
           and la.status == 'RUNNING' and not live_test_variant.is_variant(la.agent.config)]
    engine.register(agent, base, 'RUNNING' if old else 'PAUSED')
    for la in old:
        if la.id not in live:
            engine.set_status(la.id, 'PAUSED')


def ensure_default_agents(engine, cfg=None, live=()):
    """Register the starting agents (paused) if not already present. The core agents run on
    every configured pair. The H4 Liquidity Sweep + FVG agent runs on every pair too, at the
    M5 baseline (plus any extra timeframes in cfg.h4_liq.timeframes). ORB (if available) stays
    on XAUUSD, its configured instrument."""
    cfg = cfg or {}
    h4_overrides = (cfg.get('h4_liq') or {}).get('symbol_overrides') or {}

    def _reg(agent, base):
        if agent is None:
            return
        aid = f"{agent.strategy_id}|{base}|{agent.config_id}"
        if aid not in engine.agents:
            engine.register(agent, base, 'PAUSED')

    # The all-symbol Live Test agents (one baseline config each; per-symbol overrides via
    # cfg[<key>].symbol_overrides). H4 Liquidity Sweep adds its optional timeframes.
    ew_wanted, cs_wanted, b6_wanted = [], [], []
    # A Confluence test agent at the score the live Confluence agent already uses on that pair would take
    # the same signals twice: skip it (it comes back on its own if the pair's live score changes).
    try:
        live_score = {base: int(a.config.get('min_score')) for a, base in live_strategy_agents(cfg, engine.store)
                      if a.strategy_id == 'LIVE_CONFLUENCE'}
    except Exception:
        live_score = {}
    ALL_SYMBOL_AGENTS = ('CRT_H1_M5', 'H4_SWING_SWEEP_FVG_ENGULF', 'NY_SWEEP_LONDON', 'INVERSE_FVG_RETEST')
    _key = {'CRT_H1_M5': 'crt', 'H4_SWING_SWEEP_FVG_ENGULF': 'h4_swing',
            'NY_SWEEP_LONDON': 'ny_london', 'INVERSE_FVG_RETEST': 'inverse_fvg'}
    for base in live_test_symbols(cfg):
        for cls in CORE_AGENTS:
            _reg(cls(), base)
        for tf in h4_liq_timeframes(cfg):
            _reg(build_agent('H4_LIQ_SWEEP_FVG', {'entry_timeframe': tf, **(h4_overrides.get(base) or {})}), base)
        for sid in ALL_SYMBOL_AGENTS:
            ov = (cfg.get(_key[sid]) or {}).get('symbol_overrides') or {}
            _reg(build_agent(sid, ov.get(base) or {}), base)
        # Inverse FVG XAUUSD with trail 1R/1R beside the baseline (6 Dec 2026), in the baseline's state.
        # Added once: a variant the user removed stays removed.
        # H4 Liquidity Sweep M5 XAUUSD with trail 1R/1R likewise (6 Dec 2026).
        if base == 'XAUUSD':
            ov = ((cfg.get('inverse_fvg') or {}).get('symbol_overrides') or {}).get(base) or {}
            _add_trail_variant(engine, 'INVERSE_FVG_RETEST', ov, base)
            # ... and the same trail agent that never re-arms a failed zone (8 Dec 2026, side-by-side test)
            _add_trail_variant(engine, 'INVERSE_FVG_RETEST', ov, base, {'skip_failed_zones': True})
            _add_trail_variant(engine, 'H4_LIQ_SWEEP_FVG', {'entry_timeframe': 'M5', **(h4_overrides.get(base) or {})},
                               base)
        # S&R Zones: one agent per mode, each with and without the regime filter (side-by-side test).
        for snr in snr_agent_configs(cfg, base):
            _reg(build_agent('SNR_ZONES', snr), base)
        # Elliott Wave impulse entries: wave 3 and wave 5 (regime filter variants optional).
        ew_wanted += [(build_agent('EW_IMPULSE', ew), base) for ew in elliott_agent_configs(cfg, base)]
        # B6 Guide (H4 baseline breakout + Safezone retest): one agent per entry mode x key-level filter, plus the three modes on D1 (paper).
        b6_wanted += [(build_agent('B6_GUIDE', b6), base) for b6 in b6_agent_configs(cfg, base)]
        # Confluence minimum-score comparison (Live Test only; never the live settings).
        cs_wanted += [(a, base) for a in confluence_score_agents(cfg)
                      if int(a.config['min_score']) != live_score.get(base)]
    replace_versions(engine, 'EW_IMPULSE', ew_wanted)
    replace_versions(engine, 'B6_GUIDE', b6_wanted, follow='B6_GUIDE')   # new B6 copies (D1) run where B6 runs
    replace_versions(engine, 'CONFLUENCE_SCORE', cs_wanted, follow='LIVE_CONFLUENCE')
    # Confluence "skip if extended" limit comparison (Live Test only), following the live agent's settings.
    try:
        sk_wanted = confluence_skip_agents(cfg, engine.store)
    except Exception:
        sk_wanted = None
    if sk_wanted is not None:
        replace_versions(engine, 'CONFLUENCE_SKIP', sk_wanted, follow='LIVE_CONFLUENCE')
    # Confluence with the H4/H1 RSI momentum check (Live Test only), low-cost pairs, following the live agent.
    try:
        rsi_wanted = confluence_rsi_agents(cfg, engine.store)
    except Exception:
        rsi_wanted = None
    if rsi_wanted is not None:
        replace_versions(engine, 'CONFLUENCE_RSI', rsi_wanted, follow='LIVE_CONFLUENCE')
    # Confluence without 09:00-15:00 MYT entries (Live Test only, 14 Dec hour study), following the live agent.
    try:
        session_wanted = confluence_session_agents(cfg, engine.store)
    except Exception:
        session_wanted = None
    if session_wanted is not None:
        replace_versions(engine, 'CONFLUENCE_SESSION', session_wanted, follow='LIVE_CONFLUENCE')
    # BBMA with the guide's H4 trend filter (Live Test only), following the live BBMA agent's settings.
    try:
        h4_wanted = bbma_h4_agents(cfg, engine.store)
    except Exception:
        h4_wanted = None
    if h4_wanted is not None:
        replace_versions(engine, 'BBMA_H4', h4_wanted, follow='LIVE_BBMA')
    # Gold ORB 09:30 NY is XAUUSD-only (SELL baseline).
    _reg(build_agent('ORB_BREAKOUT_RETEST', cfg.get('orb') or {}), 'XAUUSD')
    # Ported XAUUSD paper desks (gold-tuned ATR/sizing), XAUUSD-only like ORB.
    mom_cfg = cfg.get('momentum') or {}
    base_mom = build_agent('MOMENTUM_M5_M1', mom_cfg)
    # Momentum "NY only" variant (fills 13:00-21:00 UTC) beside the baseline. Both go through
    # replace_versions: a default-setting change (6 Dec 2026: trail 1R/0.5R) retires the old versions
    # (trades kept) and starts the new ones RUNNING where the old ones ran. A variant the user removed
    # stays removed while its settings are unchanged (Live Test only; never trades live unless promoted).
    if base_mom is not None:
        mom_wanted = [(base_mom, 'XAUUSD')]
        var = build_agent('MOMENTUM_M5_M1', {**mom_cfg, **type(base_mom).NY_ONLY})
        vid = f"{var.strategy_id}|XAUUSD|{var.config_id}"
        with engine.store.connect() as db:
            removed = db.execute("SELECT 1 FROM live_test_agents WHERE id=? AND status='REMOVED'", (vid,)).fetchone()
        if not removed:
            mom_wanted.append((var, 'XAUUSD'))
        replace_versions(engine, 'MOMENTUM_M5_M1', mom_wanted, follow='MOMENTUM_M5_M1')  # any running version
    adv_cfg = cfg.get('advocate') or {}
    base_adv = build_agent('ADVOCATE_EMA_PULLBACK', adv_cfg)
    _reg(base_adv, 'XAUUSD')
    # Advocate "no late/Fri" variant (no entries 16:00-24:00 UTC or on Fridays) beside the baseline.
    # A new variant starts in the baseline's state, so a running baseline gets a running comparison.
    if base_adv is not None:
        var = build_agent('ADVOCATE_EMA_PULLBACK', {**adv_cfg, **type(base_adv).NO_LATE_NO_FRIDAY})
        vid = f"{var.strategy_id}|XAUUSD|{var.config_id}"
        if vid not in engine.agents:
            parent = engine.agents.get(f"{base_adv.strategy_id}|XAUUSD|{base_adv.config_id}")
            engine.register(var, 'XAUUSD', parent.status if parent and parent.status == 'RUNNING' else 'PAUSED')
    # Trend Pullback M5 v1 (user's SOP, 4 Dec 2026): H4 EMA50/200 bias, M5 EMA8 pullback, XAUUSD-only.
    _reg(build_agent('TREND_PULLBACK_M5', cfg.get('trend_pullback') or {}), 'XAUUSD')
    # London ORB 08:00 + retest (user spec, 14 Dec 2026), XAUUSD-only, no time exit: one BUY, one SELL agent.
    for side in ('BUY', 'SELL'):
        _reg(build_agent('LONDON_ORB', {'side': side, 'time_exit_minutes': None}), 'XAUUSD')
    # London Asia-range break (16 Dec 2026, from the channel simulator's SCALP_LDN_ASIA_BREAK v1; 1-year tick
    # test +15.3R/136), XAUUSD-only paper agent.
    _reg(build_agent('ASIA_BREAK', cfg.get('asia_break') or {}), 'XAUUSD')
    # FRVP Value Area Rejection v1.0 (user's SOP, 22 Dec 2026): London 08:00-08:30 tick profile, M5 sweep back
    # inside VA, TP1 POC / TP2 opposite edge. Tick test 2023-26 -47.3R/302 (SOP window +5.9R); paper only.
    _reg(build_agent('FRVP_VA_REJECT', cfg.get('va_reject') or {}), 'XAUUSD')
    # ORB + FRVP POC pullback (23 Dec 2026, from the user's ORB Supply/Demand indicator v3): Asia 00-06 server tick
    # profile, M5 close beyond VAH/VAL, entry back at POC, 2R. Tick test 2023-26 +33.4R/195 (2025 carries it).
    _reg(build_agent('ORB_FRVP_POC', cfg.get('orb_frvp') or {}), 'XAUUSD')
    # Swing VP H4 (23 Dec 2026, user's SOP): weekly VWAP side + swing-leg profile, pullback to POC, 2R.
    # 2023-26 test +30.9R/108 trades (2024 -8R).
    _reg(build_agent('XAU_SWING_VP_H4', cfg.get('swing_vp') or {}), 'XAUUSD')
    # Same rules on M15 with a daily VWAP (user's request). Re-check: +14.4R/820 trades, no proven edge.
    _reg(build_agent('XAU_SWING_VP_M15', cfg.get('swing_vp_m15') or {}), 'XAUUSD')
    # 3EMA H1 (23 Dec 2026, user's "3EMA Expert" guide): EMA 8/21/125 trend, pullback + candle, 2R.
    # Tick test 2023-26 +76.9R/642 trades, mostly buys in gold's uptrend.
    _reg(build_agent('XAU_EMA3_H1', cfg.get('ema3') or {}), 'XAUUSD')
    # Confluence with a 3 ATR stop and one 3R target, 09:00-03:00 MYT (24 Dec 2026, user's request).
    # 4-year tick test +159.3R/785 trades vs live rules -81.2R; best of 7 versions, so expect less.
    _reg(build_agent('CONFLUENCE_WIDE', cfg.get('confluence_wide') or {}), 'XAUUSD')
    # Daily 55/20 breakout, 3 ATR stop (24 Dec 2026, user's request): D1 replay 2021-26 +27R/54 on BTC + ETH, but the
    # same rules lost on forex and the pairs were picked afterwards. Paper agents.
    for base in live_test_symbols(cfg):
        if base in ('BTCUSD', 'ETHUSD'):
            _reg(build_agent('D1_BREAKOUT', cfg.get('d1_breakout') or {}), base)
    # VIP signal tracker (18 Dec 2026): replays the V.I.P TRADES posts read by vip_feed, four versions,
    # Trade live allowed since 20 Dec 2026 (user's choice). Registered paused like every agent; Start it in Live Test.
    try:
        from live_test_vip import VipSignals, MODES
        VipSignals.store = engine.store
        for mode in MODES:
            _reg(build_agent('VIP_SIGNALS', {'mode': mode}), 'XAUUSD')
    except Exception:
        pass
    # VIP momentum-push clone 15/15/30 (18 Dec 2026; 1-year tick replay -20.8R/864), XAUUSD paper agent the
    # user asked to watch live.
    _reg(build_agent('VIP_CLONE', cfg.get('vip_clone') or {}), 'XAUUSD')
    # EMA 9/34 buy-on-pullback, H4, 1.5R (21 Dec 2026, user's Trade Knowledge posts; XAUUSD 2021-2026 M1 replay
    # +38.5R/114), XAUUSD paper agent.
    _reg(build_agent('EMA_PULLBACK', cfg.get('ema_pullback') or {}), 'XAUUSD')
    # User's SOP XAU_H4_D1PB_TRAIL_V1 (21 Dec 2026): D1 EMA50 trend, H4 EMA20 pullback, 2 ATR stop, 2.5 ATR
    # chandelier, no TP; XAUUSD 2021-2026 M1 replay +15.6R/208, last-year ticks +10.1R/35. XAUUSD paper agent.
    _reg(build_agent('XAU_D1PB_TRAIL', cfg.get('xau_d1pb') or {}), 'XAUUSD')
    # Gold Lab v2 lane 4, H1 Donchian swing (28 Dec 2026, user's request): 36-hour breakout with the H4 trend, 2.5 ATR
    # stop, 3.5 ATR trail; XAUUSD 2017-2026 M1 replay +95.1R/528, all from buys. Paper agent.
    _reg(build_agent('XAU_H1_DONCHIAN', cfg.get('xau_h1_donchian') or {}), 'XAUUSD')
    # Gold Lab v2 lanes 6 and 7 (28 Dec 2026, user's request), same replay: H4 30-candle breakout +47.6R/214 (+8R
    # without its best 5 trades); H1 EMA21 pullback +92.7R/901, hardly better than entering on any trend candle.
    _reg(build_agent('XAU_H4_WEEKLY_BRK', cfg.get('xau_h4_weekly_brk') or {}), 'XAUUSD')
    # Version 2 (31 Dec 2026, user's request): signal hours in London time instead of server time.
    register_new_version(engine, build_agent('XAU_H1_SESSION_MOM', cfg.get('xau_h1_session_mom') or {}), 'XAUUSD', live)
    # Four paper agents from the user's spec of 31 Dec 2026, rules in each module: narrowest-day breakout, 20-day
    # breakout with the weekly trend, 40-day momentum pullback (against XAU_D1PB_TRAIL), BTC order-block limit.
    _reg(build_agent('XAU_D1_NR7', cfg.get('xau_d1_nr7') or {}), 'XAUUSD')
    _reg(build_agent('XAU_D1_DONCHIAN_W1', cfg.get('xau_d1_donchian_w1') or {}), 'XAUUSD')
    _reg(build_agent('XAU_TSMOM40_PB', cfg.get('xau_tsmom40_pb') or {}), 'XAUUSD')
    if 'BTCUSD' in live_test_symbols(cfg):
        _reg(build_agent('BTC_OB_BREAKOUT', cfg.get('btc_ob_breakout') or {}), 'BTCUSD')
    # User's SOP XAU_M15_SARFLIP_V1 (21 Dec 2026): M15 Parabolic SAR flip + SMA10/20 + EMA200 + chop filter, SAR
    # trail, no TP; XAUUSD 2021-2026 M1 replay +53R/475 (2022 +32R), last-year ticks +9.4R/75. Paper agent.
    _reg(build_agent('XAU_SARFLIP', cfg.get('xau_sarflip') or {}), 'XAUUSD')
    # User's SOP XAU_WILLIAMS_VBO_V1 (21 Dec 2026): 01:00 server OCO at open +-0.5 x prior D1 range, 1R stop, flat
    # 23:00; XAUUSD 2021-2026 M1 replay +31R/1157 (2023 -11.5R), last-year ticks +26R/194. Paper agent.
    # Version 2 (31 Dec 2026, user's request): only the level on the D1 EMA50 side may trade.
    register_new_version(engine, build_agent('XAU_WILLIAMS_VBO', cfg.get('xau_williams_vbo') or {}), 'XAUUSD', live)
    # User's SOP XAU_M5_IMPULSE_PB_V1 (21 Dec 2026, SOP says paper/shadow only): London/NY open impulse pullback,
    # H1 EMA50 gate, 2 ATR SL, 2R, 2 h max; 2021-2026 +26R/1845 but 2021-24 negative, last-year ticks +56R/364.
    _reg(build_agent('XAU_M5_IMPULSE_PB', cfg.get('xau_m5_impulse_pb') or {}), 'XAUUSD')
    # OB Breakout H4/M30 limit (user spec v2, 4 Dec 2026, no leg-base fallback), XAUUSD-only.
    _reg(build_agent('OB_BREAKOUT_M30', cfg.get('ob_breakout') or {}), 'XAUUSD')
    # AMD / Power-of-Three (Market Cycle Guide model C1 + A1/B1 comparison triggers),
    # 06:00-10:00 UTC window, XAUUSD-only. One agent per entry model so the three can be
    # compared side by side as the guide intends.
    amd_cfg = cfg.get('amd') or {}
    amd_models = amd_cfg.get('models') or ['C1', 'A1', 'B1']
    for _m in amd_models:
        _reg(build_agent('AMD_PO3', {**{k: v for k, v in amd_cfg.items() if k != 'models'},
                                     'model': _m}), 'XAUUSD')
    # TrailFlip (tick stop-and-reverse) was removed from the desk on 2 Dec 2026: no tested version made
    # money (90-day tick study of 9 variants, best -0.055R per trade). Any version still registered is
    # retired (REMOVED: never runs again; its trades stay in the history).
    with engine.store.connect() as db:
        db.execute("UPDATE live_test_agents SET status='REMOVED' WHERE strategy_id='TRAILFLIP' AND status!='REMOVED'")
    for k in [k for k, la in engine.agents.items() if la.agent.strategy_id == 'TRAILFLIP']:
        engine.agents.pop(k, None)
    # The Trend Pullback H4 trend-gap paper copy (10 Dec 2026) was dropped the same day: the 1R/1R
    # dashboard trail, not the trend filter, explained the weak second half. Retire any registered copy.
    with engine.store.connect() as db:
        gap = [r['id'] for r in db.execute("SELECT id, config FROM live_test_agents WHERE strategy_id="
                                           "'TREND_PULLBACK_M5' AND status!='REMOVED'")
               if 'h4_min_gap_atr' in json.loads(r['config'] or '{}')]
        db.executemany("UPDATE live_test_agents SET status='REMOVED' WHERE id=?", [(g,) for g in gap])
    for g in gap:
        engine.agents.pop(g, None)
    # The live-execution strategies, simulated, on the current live dashboard settings.
    sync_live_strategy_agents(engine, cfg)


RETIRED_KEY = 'live_test_retired'


def apply_retired(engine, live=()):
    """Take the user's retired agents off the desk again after ensure_default_agents (REMOVED: never runs, its
    trades stay). meta[RETIRED_KEY] is a JSON list of agent ids, or 'STRATEGY|PAIR' for every version of a slot.
    One with an open simulated trade is only paused until that trade closes; `live` ids (they trade live) are never touched."""
    with engine.store.connect() as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', (RETIRED_KEY,)).fetchone()
        try:
            retired = set(json.loads(row['value'])) if row else set()
        except (ValueError, TypeError):
            retired = set()
        if not retired:
            return 0
        busy = {r['agent_id'] for r in db.execute('SELECT DISTINCT agent_id FROM live_test_positions')}
    hit = [i for i in engine.agents if i not in live and (i in retired or i.rsplit('|', 1)[0] in retired)]
    for i in [i for i in hit if i in busy]:
        engine.set_status(i, 'PAUSED')
    gone = [i for i in hit if i not in busy]
    with engine.store.connect() as db:
        db.executemany("UPDATE live_test_agents SET status='REMOVED' WHERE id=?", [(i,) for i in gone])
    for i in gone:
        engine.agents.pop(i, None)
    return len(gone)


LIVE_STRATEGY_IDS = ('LIVE_BBMA', 'LIVE_CONFLUENCE', 'LIVE_ORB')


def live_strategy_agents(cfg, store=None):
    """[(agent, base_symbol)] for the live-execution strategies: BBMA as one agent per setup and pair,
    Five-factor Confluence as one agent per pair (each on its own live pair list) and the live ORB on
    XAUUSD. Analysis values come from config.json; management, the BBMA TP mode, the Confluence minimum
    score and the ORB settings come from the live dashboard settings in `store` (when given)."""
    from live_test_bbma import LiveBBMA, SETUP_LABELS, dashboard_settings
    from live_test_confluence import LiveConfluence
    from live_test_live_orb import LiveORB
    cfg = cfg or {}
    settings = dashboard_settings(store, cfg) if store is not None else None
    extra = live_test_extra_symbols(cfg)          # Live Test only: simulated, never traded live
    out = []
    bbma_symbols = list(cfg.get('symbols') or []) + extra
    for base in live_test_symbols({'symbols': bbma_symbols}) if bbma_symbols else []:
        for setup in SETUP_LABELS:
            out.append((LiveBBMA.from_live_config(cfg, setup, settings, base), base))
    conf_symbols = list((cfg.get('confluence') or {}).get('symbols') or cfg.get('symbols') or []) + extra
    for base in live_test_symbols({'symbols': conf_symbols}) if conf_symbols else []:
        out.append((LiveConfluence.from_live_config(cfg, settings, base), base))
    if 'XAUUSD' in ((cfg.get('orb') or {}).get('symbols') or ['XAUUSD']):
        out.append((LiveORB.from_live_config(cfg, settings), 'XAUUSD'))
    return out


CURRENT_KEY = 'live_strategy_current'   # meta: ids of the live-strategy agent versions on today's settings


def current_live_versions(store):
    """Set of current live-strategy agent ids (written by sync_live_strategy_agents), or None if unknown."""
    try:
        with store.connect() as db:
            row = db.execute('SELECT value FROM meta WHERE key=?', (CURRENT_KEY,)).fetchone()
        return set(json.loads(row['value'])) if row else None
    except Exception:
        return None


def is_superseded(strategy_id, agent_id, current):
    """A live-strategy agent version replaced by a newer settings version (kept for its trades; the
    bot re-pauses it, so it cannot be started)."""
    return current is not None and strategy_id in LIVE_STRATEGY_IDS and agent_id not in current


def _live_slot(strategy_id, base, config):
    """One slot per live strategy x pair x BBMA setup; settings versions of a slot replace each other."""
    return strategy_id, base, config.get('setup', '')


def sync_live_strategy_agents(engine, cfg):
    """Keep the live-strategy agents on the CURRENT live dashboard settings.

    Unchanged settings give the same configs and ids, so nothing happens. When a setting changes,
    each affected slot gets a new agent version; it starts RUNNING if the version it replaces was
    running, and the replaced version is paused with its trades kept (it shows how the old settings
    did). Returns the ids that were registered or paused. Never raises: a failure here must not stop
    the bot or the other agents."""
    try:
        engine._sync()                               # fresh Start/Pause states from the dashboard
        wanted = {}
        for agent, base in live_strategy_agents(cfg, engine.store):
            wanted[f"{agent.strategy_id}|{base}|{agent.config_id}"] = (agent, base)
    except Exception:
        return []
    try:   # remembered for the dashboard: other versions show as OLD VERSION and cannot be started
        ids = json.dumps(sorted(wanted))
        with engine.store.connect() as db:
            row = db.execute('SELECT value FROM meta WHERE key=?', (CURRENT_KEY,)).fetchone()
            if row is None or row['value'] != ids:
                db.execute('INSERT OR REPLACE INTO meta VALUES (?,?)', (CURRENT_KEY, ids))
    except Exception:
        pass
    current = [la for la in engine.agents.values() if la.agent.strategy_id in LIVE_STRATEGY_IDS]
    changed = []
    for aid, (agent, base) in wanted.items():
        slot = _live_slot(agent.strategy_id, base, agent.config)
        versions = [la for la in current if _live_slot(la.agent.strategy_id, la.base_symbol, la.agent.config) == slot]
        if aid in engine.agents:
            # Settings switched back to a version that already exists (paused earlier): it takes over the
            # slot's running state, like a new version would (bug 1 Dec 2026: the slot was left all paused).
            la = engine.agents[aid]
            if la.status != 'RUNNING' and any(v.status == 'RUNNING' for v in versions if v.id not in wanted):
                engine.set_status(aid, 'RUNNING')
                changed.append(aid)
            continue
        if versions:
            running = any(la.status == 'RUNNING' for la in versions)
        else:
            # a brand-new slot (a pair just added to config) follows the pair's other agents
            running = any(la.status == 'RUNNING' for la in engine.agents.values()
                          if la.base_symbol == base and la.agent.strategy_id not in LIVE_STRATEGY_IDS)
        engine.register(agent, base, 'RUNNING' if running else 'PAUSED')
        changed.append(aid)
    for la in current:
        if la.id not in wanted and la.status == 'RUNNING':
            engine.set_status(la.id, 'PAUSED')       # superseded by the current-settings version
            changed.append(la.id)
    return changed
