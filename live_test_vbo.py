"""XAU_WILLIAMS_VBO — the user's SOP XAU_WILLIAMS_VBO_V1, XAUUSD paper agent (21 Dec 2026).

Mon-Fri, MT5 server time (Europe/Athens). At 01:00 server: R = prior closed D1 high - low, O = bid open of the
01:00 candle. OCO: BUY at Ask once Ask >= O + 0.5 R, SELL at Bid once Bid <= O - 0.5 R; both at once -> skip the
day; none by 23:00 -> expire. Stop 1.0 R from entry, no take-profit, flat at 23:00 server (CANDLE_END).
Version 2 (31 Dec 2026): the prior closed D1 close above its D1 EMA50 allows only the BUY level, else only SELL; the
other level trading first ends the day. Version 1 traded both sides.
One trade a day. On a restart mid-day the levels are rebuilt from M1 history, and a level already touched since
01:00 marks the day done (never a late entry).
Version 1, XAUUSD Jan 2021 - Dec 2026 M1 replay (spread capped at $0.30): +31.1R / 1157 (2023 -11.5R);
last year real ticks +26.0R / 194. READ-ONLY: never an order API.
"""
from __future__ import annotations
import hashlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from live_test import config_id
from live_test_d1pb import ema


class WilliamsVbo:
    strategy_id = 'XAU_WILLIAMS_VBO'
    version = 'xau_williams_vbo@2'
    needs_market = True

    DEFAULTS = dict(entry_timeframe='M1', k=0.5, stop_r=1.0, arm_hour=1, flat_hour=23, server_tz='Europe/Athens',
                    d1_ema=50, max_gap_seconds=1800, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        if config and 'entry_timeframe' in config and 'd1_ema' not in config:       # stored version 1: same rules and id
            self.config, self.version = dict(config), 'xau_williams_vbo@1'
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        c = self.config
        trend = f" · D1 EMA{c['d1_ema']} side only" if c.get('d1_ema') else ''
        return f"XAU Williams breakout · open ±{c['k']:g}×day range{trend} · flat {c['flat_hour']}:00 server"

    def _arm(self, market, symbol, now, arm, flat):
        """Levels for today, or None while the 01:00 M1 candle has not closed. Marks the day done if a level
        was already touched (restart mid-day)."""
        c = self.config
        d1 = [b for b in market.candles(symbol, 'D1', 400, now=now) if b.time < arm - 3600]
        m1 = [b for b in market.candles(symbol, 'M1', 1400, now=now) if b.time >= arm]
        n = c.get('d1_ema') or 0
        if len(d1) <= n or not m1 or m1[0].time != arm:
            return None
        r = d1[-1].high - d1[-1].low
        o = m1[0].open
        lv = dict(day=arm, r=r, hi=o + c['k'] * r, lo=o - c['k'] * r, flat=flat, done=r <= 0)
        if n:
            lv['trend'] = 1 if d1[-1].close > ema([b.close for b in d1], n)[-1] else -1
        if any(b.high >= lv['hi'] or b.low <= lv['lo'] for b in m1[1:]):
            lv['done'] = True                             # bid-based check; shortcut: ignores the ask on old candles
        return lv

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        if market is None:
            return None
        symbol = symbol or quote.symbol
        tz = ZoneInfo(c['server_tz'])
        srv = datetime.fromtimestamp(now, tz)
        if srv.weekday() > 4 or not (c['arm_hour'] <= srv.hour < c['flat_hour']):
            return None
        midnight = srv.replace(hour=0, minute=0, second=0, microsecond=0)
        arm = int((midnight + timedelta(hours=c['arm_hour'])).timestamp())
        lv = state.get('vbo')
        if not lv or lv['day'] != arm:
            try:
                lv = self._arm(market, symbol, now, arm, int((midnight + timedelta(hours=c['flat_hour'])).timestamp()))
            except Exception as exc:
                state['_feed_note'] = f'D1/M1 data unavailable: {exc}'
                return None
            if lv is None:
                return None
            state['vbo'] = lv
        if lv['done']:
            return None
        up, dn = quote.ask >= lv['hi'], quote.bid <= lv['lo']
        if not (up or dn):
            return None
        lv['done'] = True                                 # OCO: the other leg is cancelled either way
        if up and dn:
            return None                                   # SOP: both legs at once -> skip the day
        d = 1 if up else -1
        if lv.get('trend', d) != d:
            return None                                   # against the daily trend: the day is over
        entry = quote.ask if up else quote.bid
        side, dg = ('BUY' if up else 'SELL'), quote.digits
        sid = hashlib.sha1(f"{symbol}:VBO:{arm}".encode()).hexdigest()[:16]
        return dict(side=side, signal_reason=f"{side} breakout of day open ±{c['k']:g}×range {lv['r']:.2f}",
                    signal_time=now, trigger_price=lv['hi'] if up else lv['lo'],
                    initial_sl=round(entry - d * c['stop_r'] * lv['r'], dg), initial_tp=None, session=None,
                    timeframe=self.timeframe, entry_candle_end=lv['flat'], config_snapshot=dict(c),
                    extra=dict(signal_id=sid, setup='XAU_WILLIAMS_VBO', day_range=round(lv['r'], dg)))
