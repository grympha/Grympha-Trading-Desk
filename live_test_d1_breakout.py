"""D1_BREAKOUT — 55/20 daily breakout, BTCUSD and ETHUSD paper agents (24 Dec 2026, user's request).

On each closed D1 candle (market entry right after it closes, BUY at Ask / SELL at Bid):
  Entry  close above the high of the prior 55 days = BUY; below their low = SELL. A wick is not enough.
  Stop   3 x ATR20 (simple average true range), fixed. No take-profit, no trail.
  Exit   at market after a day closes beyond the prior 20 days' opposite extreme (manage_position).
D1 replay 2021-2026 with spread and swap: +27R / 54 trades, max drawdown 6R. The two pairs were picked AFTER seeing
that the same rules lose on forex (-141R / 1,250 trades), so this is a lead to watch, not a proven edge.
Simulated results here leave swap out, as for every Live Test agent.
READ-ONLY: never an order API.
"""
from __future__ import annotations
import hashlib

from live_test import config_id

D1 = 86400


def breakout(bars, n):
    """1 / -1 when the last bar closes beyond the high / low of the `n` bars before it, else 0."""
    prior, close = bars[-n - 1:-1], bars[-1].close
    if len(prior) < n:
        return 0
    return 1 if close > max(b.high for b in prior) else -1 if close < min(b.low for b in prior) else 0


def mean_atr(bars, n):
    w = bars[-n - 1:]
    return sum(max(b.high, p.close) - min(b.low, p.close) for p, b in zip(w, w[1:])) / n


class DailyBreakout:
    strategy_id = 'D1_BREAKOUT'
    version = 'd1_breakout@1'
    needs_market = True

    # max_gap_seconds: trades last weeks to months; a few hours without the bot is not a data gap here.
    DEFAULTS = dict(entry_timeframe='D1', entry_days=55, exit_days=20, atr_period=20, sl_atr=3.0, lookback=400,
                    max_late_seconds=3600, max_gap_seconds=21600, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        c = self.config
        return f"Daily breakout {c['entry_days']}/{c['exit_days']} · {c['sl_atr']:g} ATR stop"

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        if market is None:
            return None
        symbol = symbol or quote.symbol
        try:
            bars = market.candles(symbol, 'D1', c['lookback'], now=now)
        except Exception as exc:
            state['_feed_note'] = f'D1 data unavailable: {exc}'
            return None
        if len(bars) <= c['entry_days'] or bars[-1].time == state.get('last_bar'):
            return None
        first = state.get('last_bar') is None
        state['last_bar'] = bars[-1].time
        opened = bars[-1].time + D1
        if first or now - opened > c['max_late_seconds']:
            return None                                   # warm-up / restart: never trade an old candle
        d = breakout(bars, c['entry_days'])
        if not d:
            return None
        atr = mean_atr(bars, c['atr_period'])
        entry = quote.ask if d > 0 else quote.bid
        side = 'BUY' if d > 0 else 'SELL'
        dg = quote.digits
        return dict(side=side, signal_reason=f"Daily close beyond the {c['entry_days']}-day {'high' if d > 0 else 'low'}, ATR {atr:.2f}",
                    signal_time=opened, trigger_price=entry,
                    initial_sl=round(entry - d * c['sl_atr'] * atr, dg), initial_tp=None, session=None,
                    timeframe=self.timeframe, entry_candle_end=None, config_snapshot=dict(c),
                    extra=dict(signal_id=hashlib.sha1(f'{symbol}:D1BRK:{int(bars[-1].time)}'.encode()).hexdigest()[:16],
                               setup='D1_BREAKOUT', entry_bar=int(opened), atr=round(atr, dg)))

    def manage_position(self, pos, market, symbol, now):
        """Close at market once any day since entry closed beyond the prior 20 days' opposite extreme."""
        start = pos.get('entry_bar')
        if not start or pos.get('entry_candle_end'):
            return
        bars = market.candles(symbol, 'D1', self.config['lookback'], now=now)
        if not bars or bars[-1].time == pos.get('exit_bar'):
            return
        pos['exit_bar'] = bars[-1].time
        against = -1 if pos['side'] == 'BUY' else 1
        if any(b.time >= start and breakout(bars[:i + 1], self.config['exit_days']) == against
               for i, b in enumerate(bars)):
            pos['entry_candle_end'] = now                 # closes at market on this check (CANDLE_END)
