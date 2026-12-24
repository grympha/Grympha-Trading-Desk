"""Live BBMA (the strategy Live/DEMO execution trades) as a Live Test agent — fully SIMULATED.

One agent per BBMA setup and pair, so each combination gets its own R-based record:
  CSA_REENTRY, MOMENTUM_REENTRY, MHV_REVERSAL  (dashboard: Settings -> Strategy setups).

The analysis is NOT re-implemented: the agent builds the same H1/M15/M5 frames as the live
scanner (scanner.py) and calls the live `bbma_bot.indicators` and `bbma_bot.assess`, with the
setup filter and the structural-TP mode set exactly as the bot sets them. Execution mirrors the
live executor (risk_check.py / trade_management.py):
  * entry = a STOP order at the plan's trigger, valid until the plan's expiry (10 min default);
    it fills on the first quote that crosses the trigger, at that quote (Ask for BUY);
  * rejected if the spread exceeds 25% of the initial stop distance;
  * broker TP = TP2 (structural: the runner target when one exists);
  * at TP1: 50% partial close at the observed price and stop to break-even +50 points
    (only when there is a separate runner target — as live);
  * trailing stop 1R behind price once +1R is reached.
Pair hours: the pair's own BBMA hours from Settings (as live). Not modelled: news blackouts, trade windows, the shared position cap and the 15 s live poll.

READ-ONLY: it receives only the ReadOnlyMarketData adapter and never an order API.
"""
from __future__ import annotations
from datetime import datetime, timezone

import pandas as pd

from live_test import config_id, MYT

SETUP_LABELS = {'CSA_REENTRY': 'CSA re-entry', 'MOMENTUM_REENTRY': 'Momentum re-entry',
                'MHV_REVERSAL': 'MHV reversal'}

# BBMA analysis keys copied from config.json (same names the live scanner reads).
LIVE_KEYS = ('min_bb_width_atr', 'signal_lookback', 'touch_tolerance_atr', 'mhv_lookback',
             'confirmation_bars', 'buffer_points', 'buffer_atr', 'max_spread_atr', 'max_stop_atr',
             'entry_expiry_minutes', 'bar_grace_seconds')

FRAMES = (('H1', 3600), ('M15', 900), ('M5', 300))
_CACHE: dict = {}


def frame_from_bars(bars) -> pd.DataFrame:
    return pd.DataFrame([dict(time=int(b.time), open=b.open, high=b.high, low=b.low, close=b.close)
                         for b in bars])


def cached(kind, symbol, tf, bars, build):
    """Indicator frames are shared by the agents of one pair (3 BBMA setups) until a new bar closes."""
    key = (kind, symbol, tf, int(bars[0].time), int(bars[-1].time), len(bars))
    if key not in _CACHE:
        if len(_CACHE) > 256:
            _CACHE.clear()
        _CACHE[key] = build(frame_from_bars(bars))
    return _CACHE[key]


def live_frames(market, symbol, now, frames, count, minimum, grace, kind, build):
    """Closed, fresh frames with indicators — the live scanners' freshness rule:
    the last closed bar opened between 1 and 2 bar lengths (+ grace) ago."""
    out = []
    for name, seconds in frames:
        bars = market.candles(symbol, name, count + 1, now=now)[-count:]
        if len(bars) < minimum:
            raise ValueError(f'Insufficient {name} history ({len(bars)} bars)')
        age = now - int(bars[-1].time)
        if not seconds <= age <= 2 * seconds + grace:
            raise ValueError(f'Stale or unclosed {name} bar (open age {age:.0f}s)')
        out.append(cached(kind, symbol, name, bars, build))
    return out


def iso_epoch(text):
    return datetime.fromisoformat(text).timestamp()


def management_extra(c, tp1, single_target):
    """Live position management as Simulator fields (see trade_management.py). As live, the partial
    close and the break-even move both trigger when TP1 is reached (never with a single structural
    target); each can be off: partial_fraction 0, be_offset_points None, trail_activation_r None."""
    extra = {}
    if c.get('trail_activation_r') is not None and c.get('trail_distance_r') is not None:
        extra.update(trail_activation_r=c['trail_activation_r'], trail_distance_r=c['trail_distance_r'])
    fraction, be = c.get('partial_fraction') or 0, c.get('be_offset_points')
    if not single_target and (fraction > 0 or be is not None):
        extra.update(partial_price=tp1, partial_fraction=fraction)
        if be is not None:
            extra.update(be_on_partial=True, be_offset_points=be)
    return extra


def pair_hours_utc(hours, cfg):
    """A pair's own entry hours {start, end} (HH:MM MT5 server time) as [start, end] UTC minutes."""
    off = int(round(float((cfg or {}).get('tick_timestamp_offset_hours') or 0) * 60))
    to_utc = lambda t: (int(t[:2]) * 60 + int(t[3:5]) - off) % 1440
    return [to_utc(hours['start']), to_utc(hours['end'])]


def in_hours_utc(hours, now):
    """True when `now` (epoch) is inside [start, end) UTC minutes (may wrap midnight); no hours = always."""
    if not hours:
        return True
    m = int(now // 60) % 1440
    a, b = hours
    return a <= m < b if a < b else (m >= a or m < b)


def _num(v):
    v = float(v)
    return int(v) if v.is_integer() else v


def dashboard_settings(store, cfg) -> dict:
    """The live dashboard settings the live-strategy agents mirror, read from the dashboard database:
    trade management (Settings -> Trade management), the BBMA TP mode, the Confluence minimum score
    and the ORB settings (Settings -> Strategy setups). Values are normalised so unchanged settings
    always give the same agent config (and so the same agent id)."""
    from structural_tp import mode
    from strategy_settings import load
    from trade_controls import controls
    t = controls(store, cfg)
    s = load(store, cfg)
    tp_mode = mode(store)
    management = dict(
        partial_fraction=round(float(t['partial_percent']) / 100, 4) if t['partial_enabled'] else 0.0,
        be_offset_points=_num(t['breakeven_offset_points']) if t['breakeven_enabled'] else None,
        trail_activation_r=float(t['trailing_start_r']) if t['trailing_enabled'] else None,
        trail_distance_r=float(t['trailing_distance_r']) if t['trailing_enabled'] else None)
    orb = s['orb']
    return dict(
        management=management,
        bbma=dict(tp_mode=tp_mode, structural_runner=bool(tp_mode == 'structural' and t['partial_enabled']),
                  **({'skip_late_atr': float(s['bbma']['skip_late_atr'])} if s['bbma'].get('skip_late_atr') else {})),
        confluence=dict(min_score=int(s['confluence']['min_score']),
                        **({'skip_extended_r': float(s['confluence']['skip_extended_r'])}
                           if s['confluence'].get('skip_extended_r') else {})),
        confluence_pairs=dict(s['confluence'].get('pair_scores') or {}),
        confluence_pair_hours=dict(s['confluence'].get('pair_hours') or {}),
        bbma_pair_hours=dict(s['bbma'].get('pair_hours') or {}),
        orb=dict(skip_weekdays=list(orb['skip_weekdays']), skip_months=list(orb['skip_months']),
                 signals_per_day=int(orb['signals_per_day']), sl_multiplier=float(orb['sl_multiplier']),
                 buy_sl_buffer_points=int(orb['buy_sl_buffer_points']),
                 sell_sl_buffer_points=int(orb['sell_sl_buffer_points']),
                 tp_mode=orb['tp_mode'], fixed_rr=float(orb['fixed_rr'])))


class LiveBBMA:
    strategy_id = 'LIVE_BBMA'
    server_hours = True              # entry_hours_utc comes from the pair's MT5 server hours (Quant follows the clock)
    version = 'bbma_live@1'
    needs_market = True

    DEFAULTS = dict(
        entry_timeframe='M5', setup='MOMENTUM_REENTRY',
        # analysis (defaults; registration copies the config.json values)
        min_bb_width_atr=2.0, signal_lookback=12, touch_tolerance_atr=0.1, mhv_lookback=30,
        confirmation_bars=4, buffer_points=2, buffer_atr=0.05, max_spread_atr=0.15,
        max_stop_atr=5.0, entry_expiry_minutes=10, bar_grace_seconds=120, history_bars=400,
        # targets + management (defaults; registration and sync_live_strategy_agents apply the
        # CURRENT live dashboard settings, see dashboard_settings)
        tp_mode='structural', structural_runner=True, max_spread_risk=0.25,
        partial_fraction=0.5, be_offset_points=50, trail_activation_r=1.0, trail_distance_r=1.0,
        max_gap_seconds=120, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        if self.config['setup'] not in SETUP_LABELS:
            raise ValueError('setup must be one of ' + ', '.join(SETUP_LABELS))
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    @classmethod
    def from_live_config(cls, cfg: dict, setup: str, settings: dict | None = None,
                         symbol: str | None = None) -> 'LiveBBMA':
        """config.json analysis values + (optionally) the live dashboard settings. With `symbol`, that
        pair's own BBMA entry hours (Settings, as live) limit new entries; absent = all hours."""
        s = settings or {}
        hours = (s.get('bbma_pair_hours') or {}).get(symbol)
        return cls({**{k: cfg[k] for k in LIVE_KEYS if k in (cfg or {})},
                    **(s.get('bbma') or {}), **(s.get('management') or {}), 'setup': setup,
                    **({'entry_hours_utc': pair_hours_utc(hours, cfg)} if hours else {})})

    def _in_hours(self, now):
        return in_hours_utc(self.config.get('entry_hours_utc'), now)

    def label(self):
        late, hours = self.config.get('skip_late_atr'), self.config.get('entry_hours_utc')
        fmt = lambda m: f'{m // 60:02d}:{m % 60:02d}'
        return (f"BBMA live · {SETUP_LABELS[self.config['setup']]}" + (f" · skip late {late:g} ATR" if late else '')
                + (f" · hours {fmt(hours[0])}-{fmt(hours[1])} UTC" if hours else ''))

    def _emit(self, state, event, **kw):
        state.setdefault('_emit', []).append(dict(event=event, **kw))

    def analysis_config(self, tick_size):
        c, setup = self.config, self.config['setup']
        cfg = {k: c[k] for k in LIVE_KEYS}
        cfg.update(enable_mhv=setup == 'MHV_REVERSAL',
                   _allowed_setups=[] if setup == 'MHV_REVERSAL' else [setup],
                   _tick_size=tick_size, _bbma_tp_mode=c['tp_mode'],
                   _structural_partial=bool(c['structural_runner']), _minimum_stop_distance=0.0)
        if c.get('skip_late_atr'):               # live "skip if late in trend" (absent = off, as before 1 Dec 2026)
            cfg['skip_late_atr'] = c['skip_late_atr']
        return cfg

    def _tick_size(self, market, symbol, point):
        try:
            return float(market.spec(symbol)['tick_size']) or point
        except Exception:
            return point

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        pend = state.get('pending')
        if pend:
            log = dict(signal_id=pend['id'], symbol=symbol, side=pend['side'], epoch=now, setup=pend['setup'])
            buy = pend['side'] == 'BUY'
            crossed = (quote.ask >= pend['entry']) if buy else (quote.bid <= pend['entry'])
            if now >= pend['expires']:
                self._emit(state, 'NO_FILL', reason='STOP_ORDER_EXPIRED', **log)
                state['pending'] = None
            elif crossed:
                state['pending'] = None
                # A broker stop fills at its trigger when price trades through it. Only if price was
                # already beyond the trigger at the previous look (a gap) does it fill at the quote.
                gapped = not pend.get('seen_before_trigger')
                return self._signal(pend, quote, now, state, log, at_trigger=not gapped)
            else:
                pend['seen_before_trigger'] = True    # price observed on the waiting side
                return None                       # stop order still waiting
        if not candles or market is None:
            return None
        if state.get('last_m5') == candles[-1].time:
            return None                           # analyse once per closed M5 candle, like the scanner
        from bbma_bot import assess, indicators
        h1, m15, m5 = live_frames(market, symbol, now, FRAMES, c['history_bars'], 150,
                                  c['bar_grace_seconds'], 'bbma', indicators)
        state['last_m5'] = candles[-1].time
        result = assess(h1, m15, m5, quote.bid, quote.ask, point, quote.digits,
                        self.analysis_config(self._tick_size(market, symbol, point)))
        result = self.filter_result(result, market, symbol, now)
        plan = result.get('entry_plan')
        sk = result.get('skipped')
        if sk and not plan and result.get('setup'):
            sid = f"{result['setup']['type']}:{result['setup']['bar_time']}"
            if sid != state.get('last_skip'):            # log each skipped setup once
                state['last_skip'] = sid
                self._emit(state, 'SKIP', reason=sk['reason'], detail=sk['detail'], symbol=symbol,
                           side=result['setup']['side'], epoch=now, setup=result['setup']['type'])
        if not plan or plan['id'] == state.get('last_plan'):
            return None
        state['last_plan'] = plan['id']
        if not self._in_hours(now):              # the pair's own BBMA hours (as live)
            self._emit(state, 'SKIP', reason='OUTSIDE_PAIR_HOURS', signal_id=plan['id'], symbol=symbol,
                       side=plan['side'], epoch=now, setup=plan['setup'])
            return None
        structural = plan.get('structural_tp') or {}
        pend = dict(id=plan['id'], side=plan['side'], setup=plan['setup'], entry=plan['entry'],
                    stop_loss=plan['stop_loss'], tp1=plan['tp1'], tp2=plan['tp2'],
                    single_target=bool(structural.get('single_target', False)) if structural else False,
                    expires=iso_epoch(plan['expires_utc']), created=now)
        risk = abs(pend['entry'] - pend['stop_loss'])
        if quote.ask - quote.bid > c['max_spread_risk'] * risk:
            self._emit(state, 'NO_FILL', reason='SPREAD_OVER_25PCT_OF_RISK', signal_id=pend['id'],
                       symbol=symbol, side=pend['side'], epoch=now, setup=pend['setup'])
            return None
        state['pending'] = pend
        return None

    def filter_result(self, result, market, symbol, now):
        """Hook for Live-Test-only variants; the live mirror takes every plan as live does."""
        return result

    def _signal(self, pend, quote, now, state, log, at_trigger=False):
        c, side = self.config, pend['side']
        fill = pend['entry'] if at_trigger else (quote.ask if side == 'BUY' else quote.bid)
        sl, tp1, tp2 = pend['stop_loss'], pend['tp1'], pend['tp2']
        ordered = (sl < fill < tp2) if side == 'BUY' else (tp2 < fill < sl)
        if not ordered:
            self._emit(state, 'NO_FILL', reason='FILL_BEYOND_TARGET_OR_STOP', **log)
            return None
        extra = dict(signal_id=pend['id'], setup=pend['setup'], config_variant=c['setup'],
                     target_level=tp2, tp1_level=tp1, fill_price=round(fill, quote.digits),
                     trigger_level=pend['entry'], single_target=pend['single_target'])
        extra.update(management_extra(c, tp1, pend['single_target']))
        day = datetime.fromtimestamp(now, MYT).strftime('%Y-%m-%d')
        return dict(side=side, signal_reason=f"BBMA {SETUP_LABELS[c['setup']]} {side} stop {pend['entry']}",
                    signal_time=pend['created'], trigger_price=pend['entry'], entry_price=fill,
                    initial_sl=sl, initial_tp=tp2, session=f'{day}@bbma', timeframe=self.timeframe,
                    entry_candle_end=None, config_snapshot=dict(c), extra=extra)


H4_SETUPS = ('CSA_REENTRY', 'MOMENTUM_REENTRY')


class BbmaH4(LiveBBMA):
    """Live-Test-ONLY copy of a live BBMA agent (same pair, setup, analysis and management from the live
    dashboard) that also needs the bigger-timeframe trend of the Oma Ali BBMA guide (p18/p29): the last
    closed H4 candle's close AND mid BB on the trade side of the H4 EMA50 (BUY above, SELL below).
    Plans against it are skipped (GUIDE_H4_TREND). 1-year tick replay on XAU/XAG/XAUEUR/BTC/ETH, 5 Dec
    2026: CSA re-entry -9.4R -> +1.2R; Momentum re-entry +23.3R -> +21.2R on 375 vs 597 trades, about
    half the drawdown. Never part of live trading."""
    strategy_id = 'BBMA_H4'
    version = 'bbma_h4@1'

    @classmethod
    def for_live(cls, live: LiveBBMA) -> 'BbmaH4':
        return cls(dict(live.config, h4_trend=True))

    def label(self):
        return super().label().replace('BBMA live', 'BBMA test', 1) + ' · H4 trend'

    def filter_result(self, result, market, symbol, now):
        plan, setup = result.get('entry_plan'), result.get('setup')
        if not plan or not setup:
            return result
        from bbma_bot import indicators
        bars = market.candles(symbol, 'H4', 300, now=now)
        if len(bars) < 60:
            ok, why = False, f'Insufficient H4 history ({len(bars)} bars)'
        else:
            r = cached('bbma', symbol, 'H4', bars, indicators).iloc[-1]
            buy = setup['side'] == 'BUY'
            ok = (r.close > r.ema50 and r.mid > r.ema50) if buy else (r.close < r.ema50 and r.mid < r.ema50)
            why = (f"H4 close {r.close:g} / mid BB {r.mid:g} not {'above' if buy else 'below'} "
                   f"EMA50 {r.ema50:g}")
        if ok:
            return result
        return dict(result, entry_plan=None, skipped=dict(reason='GUIDE_H4_TREND', detail=why))
