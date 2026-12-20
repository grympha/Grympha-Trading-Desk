"""VIP_SIGNALS — paper agent that replays V.I.P TRADES gold posts (18 Dec 2026).

Posts come from vip_feed (meta `vip_signals`). Four versions (config `mode`):
  market_be       enter at the quote when the post arrives (<= 5 min old); half off at TP1, stop to
                  break-even, the rest to the last TP.
  zone_be         wait for the zone's near edge (SELL: bid >= low, BUY: ask <= high), 6 h expiry; same exits.
  market_tp1      enter at once, all off at TP1.
  market_be_cap2  market_be, but no new entry after 2 losing trades in the server day (from 22:00 UTC).
Skipped when the price is already past TP1 or the stop. Time exit 24 h after entry.
Why: a replay of 57 posts (Aug-Dec 2026) was positive only with early profit-taking; this tests them forward.
READ-ONLY feed. Paper by default; since 20 Dec 2026 the user may switch Trade live on like any agent.
"""
from __future__ import annotations
import json

from live_test import config_id
import vip_feed

MODES = ('market_be', 'zone_be', 'market_tp1', 'market_be_cap2')


class VipSignals:
    strategy_id = 'VIP_SIGNALS'
    version = 'vip_signals@1'
    needs_market = True
    store = None                     # set at registration (the bot's Store)

    DEFAULTS = dict(mode='market_be', entry_timeframe='M5', market_max_age=300, zone_hours=6,
                    partial_fraction=0.5, hold_hours=24, max_losses=2, max_gap_seconds=120, max_positions=3)

    def __init__(self, config: dict | None = None, store=None):
        self.config = {**self.DEFAULTS, **(config or {})}
        if self.config['mode'] not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']
        if store is not None:
            self.store = store

    def label(self):
        return {'market_be': 'VIP signals · market, half at TP1 + break-even',
                'zone_be': 'VIP signals · wait for zone, half at TP1 + break-even',
                'market_tp1': 'VIP signals · market, all at TP1',
                'market_be_cap2': 'VIP signals · market + break-even, stop after 2 losses/day'}[self.config['mode']]

    def _losses_today(self, now, symbol):
        start = (now - 22 * 3600) // 86400 * 86400 + 22 * 3600
        aid = f'{self.strategy_id}|{symbol}|{self.config_id}'
        try:
            with self.store.connect() as db:
                rows = db.execute('SELECT payload FROM live_test_trades WHERE agent_id=? AND closed_epoch>=?',
                                  (aid, start)).fetchall()
        except Exception:
            return 0
        return sum(1 for r in rows if (json.loads(r['payload']).get('pnl_r') or 0) < 0)

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        if self.store is None:
            return None
        c, mode = self.config, self.config['mode']
        symbol = symbol or quote.symbol
        zone = mode == 'zone_be'
        window = c['zone_hours'] * 3600 if zone else c['market_max_age']
        seen = state.setdefault('seen', [])
        for s in vip_feed.recent(self.store, now - window):
            if s['id'] in seen:
                continue
            buy = s['side'] == 'BUY'
            px = quote.ask if buy else quote.bid
            d = 1 if buy else -1
            if d * (px - s['tps'][0]) >= 0 or d * (px - s['sl']) <= 0:
                seen.append(s['id'])                       # already past TP1 or the stop: skip it
                continue
            if zone and not (px <= s['hi'] if buy else px >= s['lo']):
                continue                                   # still waiting for the zone
            seen.append(s['id'])
            del seen[:-100]
            if mode == 'market_be_cap2' and self._losses_today(now, symbol) >= c['max_losses']:
                continue
            extra = dict(signal_id=f"vip:{s['id']}", setup='VIP_SIGNALS', vip_post_epoch=s['epoch'],
                         vip_zone=[s['lo'], s['hi']], vip_tps=s['tps'])
            if mode == 'market_tp1':
                tp = s['tps'][0]
            else:
                tp = s['tps'][-1]
                extra.update(partial_price=s['tps'][0], partial_fraction=c['partial_fraction'], be_on_partial=True)
            return dict(side=s['side'], signal_reason=f"VIP {s['side']} {s['lo']:g}-{s['hi']:g} SL {s['sl']:g}",
                        signal_time=now, trigger_price=px, initial_sl=s['sl'], initial_tp=tp,
                        session=f"vip:{s['id']}", timeframe=self.timeframe,
                        entry_candle_end=now + c['hold_hours'] * 3600, config_snapshot=dict(c), extra=extra)
        return None
