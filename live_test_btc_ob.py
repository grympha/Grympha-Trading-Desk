"""BTC_OB_BREAKOUT — H4 bias, M30 break of structure, limit at the order block's midpoint. BTCUSD paper agent, 24/7
(user's spec, 31 Dec 2026). Separate from OB_BREAKOUT_M30 (gold).

  Swings  3-bar fractals: a high above both neighbours (lows mirror), on closed candles.
  Bias    last two H4 swing highs and lows: HH+HL = BUY only, LH+LL = SELL only, else no setup.
  BOS     an M30 close above the last M30 swing high (SELL: below the last swing low).
  Block   the nearest opposite-colour candle in the 10 bars before the BOS bar; none = no setup.
  Order   limit at the block's midpoint; stop 0.1 ATR14(M30) beyond the block; target 2R. Valid 12 M30 bars; cancelled
          if the stop price trades first. At most 2 fills per server day; one order or position at a time.
  Exit    stop, target, or the close of M30 bar 120 (the fill candle is number 1).
  Spread  skipped when $25 is more than 10% of the stop distance.
READ-ONLY: only returns a simulated signal and notes to state['_emit']; never an order API.
"""
from __future__ import annotations
import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

from live_test import config_id
from live_test_chandelier import H4, atr

M30 = 1800


def swings(bars):
    """Indices of the 3-bar swing highs and lows."""
    mid = range(1, len(bars) - 1)
    return ([i for i in mid if bars[i].high > max(bars[i - 1].high, bars[i + 1].high)],
            [i for i in mid if bars[i].low < min(bars[i - 1].low, bars[i + 1].low)])


def bias(bars):
    """1 (HH+HL), -1 (LH+LL) or 0."""
    hi, lo = swings(bars)
    if len(hi) < 2 or len(lo) < 2:
        return 0
    h, l = bars[hi[-1]].high - bars[hi[-2]].high, bars[lo[-1]].low - bars[lo[-2]].low
    return 1 if h > 0 and l > 0 else -1 if h < 0 and l < 0 else 0


class BtcObBreakout:
    strategy_id = 'BTC_OB_BREAKOUT'
    version = 'btc_ob_breakout@1'
    needs_market = True

    DEFAULTS = dict(entry_timeframe='M30', ob_scan_bars=10, sl_atr_pad=0.1, rr=2.0, valid_bars=12, max_fills_per_day=2,
                    max_hold_bars=120, guard_spread=25.0, max_spread_share=0.10, server_tz='Europe/Athens',
                    m30_lookback=400, h4_lookback=400, max_late_seconds=600, max_gap_seconds=1800, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']

    def label(self):
        return f"BTC order block H4/M30 · midpoint limit · {self.config['rr']:g}R"

    def _setup(self, m30, h4):
        """(direction, limit, stop) when the last closed M30 bar breaks structure with the H4 bias, else None."""
        c, i, d = self.config, len(m30) - 1, bias(h4)
        found = swings(m30)[0 if d > 0 else 1] if d else None
        if not found:
            return None
        level = m30[found[-1]].high if d > 0 else m30[found[-1]].low
        if d * (m30[i].close - level) <= 0:
            return None
        ob = next((b for b in reversed(m30[max(0, i - c['ob_scan_bars']):i]) if d * (b.close - b.open) < 0), None)
        if ob is None:
            return None
        return d, (ob.high + ob.low) / 2, (ob.low if d > 0 else ob.high) - d * c['sl_atr_pad'] * atr(m30)[-1]

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        if market is None:
            return None
        symbol = symbol or quote.symbol
        if state.get('pending'):
            return self._pending(state['pending'], now, quote, state)
        if state.pop('filled', None):
            state['busy_until'] = now                     # first look after a trade: a break during it is not taken
        m30 = market.candles(symbol, 'M30', c['m30_lookback'], now=now)
        if len(m30) < 60 or m30[-1].time == state.get('last_bar'):
            return None
        closed, s = m30[-1].time + M30, None
        if now - closed <= c['max_late_seconds'] and closed >= state.get('busy_until', 0):
            s = self._setup(m30, [b for b in market.candles(symbol, 'H4', c['h4_lookback'], now=now) if b.time + H4 <= closed])
        state['last_bar'] = m30[-1].time
        if s is None:
            return None
        d, limit, stop = s
        dg, risk = quote.digits, d * (limit - stop)
        order = dict(d=d, price=round(limit, dg), sl=round(stop, dg), tp=round(limit + d * c['rr'] * risk, dg), bos_time=closed,
                     signal_id=hashlib.sha1(f'{symbol}:{self.strategy_id}:{int(closed)}'.encode()).hexdigest()[:16])
        if c['guard_spread'] > c['max_spread_share'] * risk:
            self._note(state, 'SKIP', 'SPREAD_OVER_10PCT_OF_STOP', order, now)
        else:
            state['pending'] = order
        return None

    def _note(self, state, event, reason, o, now):
        state.setdefault('_emit', []).append(dict(event=event, reason=reason, epoch=now, setup=self.strategy_id,
                                                  side='BUY' if o['d'] > 0 else 'SELL', signal_id=o['signal_id'],
                                                  price=o['price'], sl=o['sl'], tp=o['tp']))

    def _pending(self, o, now, quote, state):
        c, d = self.config, o['d']
        px = quote.ask if d > 0 else quote.bid
        day = datetime.fromtimestamp(now, ZoneInfo(c['server_tz'])).strftime('%Y-%m-%d')
        fills = (state.get('fills') or {}).get(day, 0)
        if now >= o['bos_time'] + c['valid_bars'] * M30:
            event, reason = 'NO_FILL', 'LIMIT_EXPIRED_12_BARS'
        elif d * ((quote.bid if d > 0 else quote.ask) - o['sl']) <= 0:
            event, reason = 'CANCELLED', 'STOP_BEFORE_FILL'
        elif d * (px - o['price']) > 0:
            return None                                   # not at the limit yet
        elif fills >= c['max_fills_per_day']:
            event, reason = 'SKIP', 'MAX_FILLS_PER_DAY'
        else:
            event = None
        state['pending'] = None
        if event:
            if event != 'NO_FILL':
                state['busy_until'] = now
            self._note(state, event, reason, o, now)
            return None
        state['fills'], state['filled'] = {day: fills + 1}, True
        entry = round(px, quote.digits)                   # at the limit or better, as the executable quote shows
        side = 'BUY' if d > 0 else 'SELL'
        return dict(side=side, signal_reason=f"{side} limit at the order block's midpoint {o['price']} (M30 break, H4 trend)",
                    signal_time=o['bos_time'], trigger_price=o['price'], entry_price=entry, initial_sl=o['sl'],
                    initial_tp=o['tp'], session=None, timeframe=self.timeframe,
                    entry_candle_end=int(now) // M30 * M30 + c['max_hold_bars'] * M30, config_snapshot=dict(c),
                    extra=dict(signal_id=o['signal_id'], setup=self.strategy_id))
