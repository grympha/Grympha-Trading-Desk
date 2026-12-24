"""Live Five-factor Confluence (the strategy Live/DEMO execution trades) as a Live Test agent —
fully SIMULATED. One agent per pair.

The analysis is NOT re-implemented: the agent builds the same M15/H1/H4 frames as the live
runner (confluence_strategy.Runner) and calls the live `confluence_strategy.indicators` and
`confluence_strategy.evaluate`. A score >= min_score (live: 4/5, H4 and H1 trends required) enters at
market, once per closed M15 candle. Execution mirrors the live executor:
  * SL 1.5 ATR, broker TP = TP2 (3.5 ATR);
  * rejected if the spread exceeds 25% of the initial stop distance;
  * at TP1 (2 ATR): 50% partial close at the observed price and stop to break-even +50 points;
  * trailing stop 1R behind price once +1R is reached.
Not modelled: news blackouts, trade windows, the shared position cap, and the live runner's
5-minute schedule (live can enter up to 5 min after the M15 close; this agent enters at once).

READ-ONLY: it receives only the ReadOnlyMarketData adapter and never an order API.
"""
from __future__ import annotations
from datetime import datetime

from live_test import config_id, MYT
from live_test_bbma import live_frames, management_extra, pair_hours_utc, in_hours_utc

# Confluence keys copied from config.json's "confluence" block.
LIVE_KEYS = ('min_score', 'sr_lookback_h1', 'sr_near_pct', 'sl_atr', 'tp1_atr', 'tp2_atr',
             'max_spread_points')
FRAMES = (('M15', 900), ('H1', 3600), ('H4', 14400))


class LiveConfluence:
    strategy_id = 'LIVE_CONFLUENCE'
    server_hours = True              # entry_hours_utc comes from the pair's MT5 server hours (Quant follows the clock)
    version = 'confluence_live@1'
    needs_market = True

    DEFAULTS = dict(
        entry_timeframe='M15',
        min_score=4, sr_lookback_h1=50, sr_near_pct=0.004, sl_atr=1.5, tp1_atr=2.0, tp2_atr=3.5,
        max_spread_points=0, history_bars=500, bar_grace_seconds=120,
        max_spread_risk=0.25, partial_fraction=0.5, be_offset_points=50,
        trail_activation_r=1.0, trail_distance_r=1.0, max_gap_seconds=120, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    @classmethod
    def from_live_config(cls, cfg: dict, settings: dict | None = None, symbol: str | None = None) -> 'LiveConfluence':
        """config.json values + (optionally) the live dashboard settings (minimum score, management).
        With `symbol`, that pair's own minimum score (if set in the dashboard) replaces the default."""
        conf = (cfg or {}).get('confluence') or {}
        extra = {k: conf[k] for k in LIVE_KEYS if k in conf}
        if 'bar_grace_seconds' in (cfg or {}):
            extra['bar_grace_seconds'] = cfg['bar_grace_seconds']
        s = settings or {}
        extra.update(s.get('confluence') or {})
        extra.update(s.get('management') or {})
        own = (s.get('confluence_pairs') or {}).get(symbol)
        if own is not None:
            extra['min_score'] = int(own)
        hours = (s.get('confluence_pair_hours') or {}).get(symbol)
        if hours:   # the pair's own entry hours (MT5 server time) as UTC minutes; absent = all hours, as before
            extra['entry_hours_utc'] = pair_hours_utc(hours, cfg)
        return cls(extra)

    def label(self):
        skip, hours = self.config.get('skip_extended_r'), self.config.get('entry_hours_utc')
        fmt = lambda m: f'{m // 60:02d}:{m % 60:02d}'
        return (f"Confluence live · score {self.config['min_score']}/5+" + (f" · skip {skip:g}R" if skip else '')
                + (f" · hours {fmt(hours[0])}-{fmt(hours[1])} UTC" if hours else ''))

    def _in_hours(self, now):
        return in_hours_utc(self.config.get('entry_hours_utc'), now)


    def _emit(self, state, event, **kw):
        state.setdefault('_emit', []).append(dict(event=event, **kw))

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        symbol = symbol or quote.symbol
        if not candles or market is None:
            return None
        if state.get('last_m15') == candles[-1].time:
            return None                           # one analysis per closed M15 candle, like the runner
        from confluence_strategy import evaluate as score, indicators
        m15, h1, h4 = live_frames(market, symbol, now, FRAMES, c['history_bars'], 250,
                                  c['bar_grace_seconds'], 'confluence', indicators)
        state['last_m15'] = candles[-1].time
        conf = {k: c[k] for k in LIVE_KEYS}
        if c.get('skip_extended_r'):              # live "skip if extended" (absent = off, as before 30 Nov 2026)
            conf['skip_extended_r'] = c['skip_extended_r']
        result = score(m15, h1, h4, quote.bid, quote.ask, point, quote.digits,
                       {'symbols': [symbol], 'confluence': dict(conf, symbols=[symbol])}, now)
        plan = result.get('entry_plan')
        if not plan:
            sk = result.get('skipped')
            if sk:
                self._emit(state, 'SKIP', reason=sk['reason'], detail=sk['detail'], symbol=symbol,
                           side=result['condition']['side'], epoch=now,
                           signal_id=f"{symbol}:{result['analysis_id']}", setup=f"CONFLUENCE_{result['score']}of5")
            return None
        side = plan['side']
        log = dict(signal_id=f"{symbol}:{plan['id']}", symbol=symbol, side=side, epoch=now,
                   setup=f"CONFLUENCE_{result['score']}of5")
        if not self._in_hours(now):              # the pair's own Confluence hours (as live)
            self._emit(state, 'SKIP', reason='OUTSIDE_PAIR_HOURS', **log)
            return None
        fill = quote.ask if side == 'BUY' else quote.bid
        sl, tp1, tp2 = plan['stop_loss'], plan['tp1'], plan['tp2']
        risk = abs(fill - sl)
        if quote.ask - quote.bid > c['max_spread_risk'] * risk:
            self._emit(state, 'NO_FILL', reason='SPREAD_OVER_25PCT_OF_RISK', **log)
            return None
        factors = ', '.join(f['name'] for f in result['factors'] if f['passed'])
        extra = dict(signal_id=log['signal_id'], setup=log['setup'], config_variant=f"min{c['min_score']}",
                     target_level=tp2, tp1_level=tp1, fill_price=round(fill, quote.digits),
                     score=result['score'], factors_passed=factors)
        extra.update(management_extra(c, tp1, single_target=False))
        day = datetime.fromtimestamp(now, MYT).strftime('%Y-%m-%d')
        return dict(side=side, signal_reason=f"Confluence {result['score']}/5 {side} ({factors})",
                    signal_time=now, trigger_price=plan['entry'], initial_sl=sl, initial_tp=tp2,
                    session=f'{day}@confluence', timeframe=self.timeframe, entry_candle_end=None,
                    config_snapshot=dict(c), extra=extra)


class ConfluenceScore(LiveConfluence):
    """Live-Test-ONLY comparison of the minimum score: the same live Confluence analysis and trade
    management as `LiveConfluence`, but at a FIXED minimum score (3/5 or 5/5 by default) on every Live
    Test pair, whatever the live dashboard uses. Analysis values come from config.json only, so a live
    settings change never touches these agents. They are never part of live trading."""
    strategy_id = 'CONFLUENCE_SCORE'
    version = 'confluence_score@1'

    @classmethod
    def for_score(cls, cfg: dict, score: int) -> 'ConfluenceScore':
        base = LiveConfluence.from_live_config(cfg)
        return cls(dict(base.config, min_score=int(score)))

    def label(self):
        return f"Confluence test · score {self.config['min_score']}/5+"


class ConfluenceSkip(LiveConfluence):
    """Live-Test-ONLY comparison of the "skip if extended" limit: the pair's live Confluence agent (same
    score, hours, analysis and management from the live dashboard) with only `skip_extended_r` changed
    (default 1.25R; 1-year replay on XAU/XAG/BTC/ETH, 3 Dec 2026: 1.25R +207.8R vs 1.5R +191.1R).
    Never part of live trading."""
    strategy_id = 'CONFLUENCE_SKIP'
    version = 'confluence_skip@1'

    @classmethod
    def for_limit(cls, live: LiveConfluence, limit: float) -> 'ConfluenceSkip':
        return cls(dict(live.config, skip_extended_r=float(limit)))

    def label(self):
        return f"Confluence test · skip {self.config['skip_extended_r']:g}R"


RSI_PAIRS = ('XAUUSD', 'BTCUSD', 'XAUEUR', 'XAGUSD', 'ETHUSD')


def rsi_ok(side, h4_rsi, h1_rsi, c):
    """Momentum agrees with the trade: BUY needs H4 RSI >= h4_rsi_min and H1 RSI >= h1_rsi_min;
    SELL the mirror (<= 100 - min)."""
    if side == 'BUY':
        return h4_rsi >= c['h4_rsi_min'] and h1_rsi >= c['h1_rsi_min']
    return h4_rsi <= 100 - c['h4_rsi_min'] and h1_rsi <= 100 - c['h1_rsi_min']


class ConfluenceRsi(LiveConfluence):
    """Live-Test-ONLY: the pair's live Confluence agent (same score, skip, hours, analysis and management)
    that only enters when H4 and H1 RSI (last closed bars, RSI 14) agree with the trade. 1-year tick replay,
    10 Dec 2026, on XAUUSD/BTCUSD/XAUEUR/XAGUSD/ETHUSD: -50.4R -> +80.0R, max drawdown 258R -> 55R, both
    half-years positive. Forex pairs were not helped (spread too large for the stop). Never part of live trading."""
    strategy_id = 'CONFLUENCE_RSI'
    version = 'confluence_rsi@1'
    # skip_hours_utc: no new entries 04:00-08:00 UTC (12:00-16:00 MYT), the only block negative in both
    # half-years of the 10 Dec study (-26.5R over 220 trades; +80R -> ~+106R without it).
    DEFAULTS_RSI = dict(h4_rsi_min=62, h1_rsi_min=60, skip_hours_utc=[240, 480])

    @classmethod
    def for_live(cls, live: LiveConfluence) -> 'ConfluenceRsi':
        return cls(dict(live.config, **cls.DEFAULTS_RSI))

    def label(self):
        skip = self.config.get('skip_hours_utc')
        myt = lambda m: f"{(m // 60 + 8) % 24}"
        return (f"Confluence test · RSI H4 {self.config['h4_rsi_min']:g} / H1 {self.config['h1_rsi_min']:g}"
                + (f" · skip {myt(skip[0])}-{myt(skip[1])} MYT" if skip else ''))

    def _rsi(self, market, symbol, now):
        from confluence_strategy import indicators
        c = self.config
        _, h1, h4 = live_frames(market, symbol, now, FRAMES, c['history_bars'], 250,
                                c['bar_grace_seconds'], 'confluence', indicators)   # cached: same frames as the analysis
        return float(h4.rsi.iloc[-1]), float(h1.rsi.iloc[-1])

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        sig = super().evaluate(now, quote, candles, point, state, market=market, symbol=symbol)
        if not sig:
            return None
        symbol = symbol or quote.symbol
        log = dict(symbol=symbol, side=sig['side'], epoch=now, signal_id=sig['extra']['signal_id'], setup=sig['extra']['setup'])
        skip = self.config.get('skip_hours_utc')
        if skip and skip[0] <= int(now // 60) % 1440 < skip[1]:
            self._emit(state, 'SKIP', reason='SKIP_HOURS', detail='12:00-16:00 MYT is skipped', **log)
            return None
        h4, h1 = self._rsi(market, symbol, now)
        if rsi_ok(sig['side'], h4, h1, self.config):
            return sig
        self._emit(state, 'SKIP', reason='RSI_MOMENTUM', **log,
                   detail=f"H4 RSI {h4:.1f}, H1 RSI {h1:.1f} do not agree with {sig['side']}")
        return None


SESSION_PAIRS = ('XAUUSD', 'XAGUSD', 'BTCUSD', 'ETHUSD')


class ConfluenceSession(LiveConfluence):
    """Live-Test-ONLY: the pair's live Confluence agent (same score, skip, hours, analysis and management)
    that opens no new entry 01:00-07:00 UTC (09:00-15:00 MYT). 1-year tick replay, 14 Dec 2026, live
    Confluence on XAUUSD/XAGUSD/BTCUSD/ETHUSD: that window -60.9R over 1,068 trades, negative in both
    half-years. Never part of live trading."""
    strategy_id = 'CONFLUENCE_SESSION'
    version = 'confluence_session@1'
    DEFAULTS_SESSION = dict(skip_hours_utc=[60, 420])

    @classmethod
    def for_live(cls, live: LiveConfluence) -> 'ConfluenceSession':
        return cls(dict(live.config, **cls.DEFAULTS_SESSION))

    def label(self):
        a, b = self.config['skip_hours_utc']
        myt = lambda m: f"{(m // 60 + 8) % 24:02d}"
        return f"Confluence test · skip {myt(a)}-{myt(b)} MYT"

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        sig = super().evaluate(now, quote, candles, point, state, market=market, symbol=symbol)
        if not sig:
            return None
        if in_hours_utc(self.config['skip_hours_utc'], now):
            self._emit(state, 'SKIP', reason='SKIP_HOURS', detail=self.label().split(' · ')[-1] + ' is skipped',
                       symbol=symbol or quote.symbol, side=sig['side'], epoch=now,
                       signal_id=sig['extra']['signal_id'], setup=sig['extra']['setup'])
            return None
        return sig


class ConfluenceWide(LiveConfluence):
    """Live-Test-ONLY, XAUUSD: the live five-factor entry with a stop twice as wide (3 ATR of M15) and one fixed
    3R target; no partial close, break-even or trailing; entries 01:00-19:00 UTC (09:00-03:00 MYT). The settings
    are fixed here and do not follow the live dashboard. 4-year tick replay 2023-26 (24 Dec 2026): +159.3R over 785
    trades, max drawdown 22R, every year positive; the live rules -81.2R over 3,697, 181R. Best of 7 versions, and
    gold's 2025-26 uptrend carries most of it."""
    strategy_id = 'CONFLUENCE_WIDE'
    server_hours = False             # its hours are fixed in UTC / MYT
    version = 'confluence_wide@1'
    # skip_extended_r .75 of the wide stop = the same price distance as live's 1.5R.
    DEFAULTS = dict(LiveConfluence.DEFAULTS, min_score=3, sl_atr=3.0, tp1_atr=9.0, tp2_atr=9.0, partial_fraction=0,
                    be_offset_points=None, trail_activation_r=None, trail_distance_r=None, skip_extended_r=0.75,
                    entry_hours_utc=[60, 1140], max_gap_seconds=1800)

    def label(self):
        c = self.config
        myt = lambda m: f"{(m // 60 + 8) % 24:02d}"
        return (f"Confluence test · wide stop {c['sl_atr']:g} ATR · {c['tp2_atr'] / c['sl_atr']:g}R"
                f" · {myt(c['entry_hours_utc'][0])}-{myt(c['entry_hours_utc'][1])} MYT")
