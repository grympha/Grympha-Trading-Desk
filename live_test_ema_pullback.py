"""EMA_PULLBACK — EMA 9/34 buy-on-pullback, XAUUSD H4 paper agent (21 Dec 2026).

From the user's Trade Knowledge folder (posts 001-014, #ZillionTrade "Buy on Pullback"), rules pinned to numbers:
  Trend   close > EMA9 > EMA34, both rising vs 5 candles ago, last swing low (2-bar fractal) above the one before.
  Pullback  in the 5 candles before the signal a low touched EMA9, and none closed below EMA34.
  Confirm   the closed candle is a bullish engulfing or a hammer and closes above EMA9.
  Entry     buy stop one point above that candle's high, valid 3 candles. Cancelled if the stop is hit first.
  Stop      lowest low of the pullback (signal candle + 5 before) - 0.1 ATR(14). Target 1.5R. Time exit 30 days.
Buys only, as taught. XAUUSD 2021-2026 M1 replay: +38.5R / 114 (5 of 6 years up); 2026 tick check -1.0R / 11.
The volume rule (+19.5R / 73, every year up) is not used: agent candles carry no volume.
READ-ONLY: never an order API.
"""
from __future__ import annotations
import hashlib

from live_test import config_id

TF_SECONDS = {'H1': 3600, 'H4': 14400, 'D1': 86400}


def ema(xs, n):
    a, out = 2 / (n + 1), []
    for x in xs:
        out.append(x if not out else a * x + (1 - a) * out[-1])
    return out


def setup(bars, c):
    """Signal on the last (closed) bar of `bars`, or None: dict(trigger, sl, atr)."""
    i = len(bars) - 1
    if i < 60:
        return None
    o = [b.open for b in bars]; h = [b.high for b in bars]; lo = [b.low for b in bars]; cl = [b.close for b in bars]
    e9, e34 = ema(cl, c['fast']), ema(cl, c['slow'])
    if not (cl[i] > e9[i] > e34[i] and e9[i] > e9[i - 5] and e34[i] > e34[i - 5]):
        return None
    sw = [lo[k] for k in range(2, i - 1) if lo[k] < lo[k - 1] and lo[k] < lo[k - 2]
          and lo[k] <= lo[k + 1] and lo[k] <= lo[k + 2]]       # fractal at k is known once bar k+2 closed
    if len(sw) < 2 or sw[-1] <= sw[-2]:
        return None
    w = range(i - c['pullback_bars'], i)
    if not any(lo[k] <= e9[k] for k in w) or any(cl[k] < e34[k] for k in w):
        return None
    body, prev = cl[i] - o[i], cl[i - 1] - o[i - 1]
    engulf = body > 0 and prev < 0 and cl[i] >= o[i - 1] and o[i] <= cl[i - 1]
    hammer = body != 0 and min(o[i], cl[i]) - lo[i] >= 2 * abs(body) and h[i] - max(o[i], cl[i]) <= abs(body)
    if not (engulf or hammer) or cl[i] <= e9[i]:
        return None
    tr = [max(h[k], cl[k - 1]) - min(lo[k], cl[k - 1]) for k in range(i - 13, i + 1)]
    atr = sum(tr) / len(tr)
    return dict(trigger=h[i], sl=min(lo[i - c['pullback_bars']:i + 1]) - c['sl_atr'] * atr, atr=atr,
                pattern='engulfing' if engulf else 'hammer')


class EmaPullback:
    strategy_id = 'EMA_PULLBACK'
    version = 'ema_pullback@1'
    needs_market = True

    DEFAULTS = dict(entry_timeframe='H4', fast=9, slow=34, pullback_bars=5, sl_atr=0.10, rr=1.5, stop_bars=3,
                    lookback=300, time_exit_days=30, max_late_seconds=900, max_gap_seconds=1800, max_positions=1)

    def __init__(self, config: dict | None = None):
        self.config = {**self.DEFAULTS, **(config or {})}
        self.config_id = config_id(self.config)
        self.timeframe = self.config['entry_timeframe']
        self.bar_seconds = TF_SECONDS[self.timeframe]

    def label(self):
        c = self.config
        return f"EMA {c['fast']}/{c['slow']} pullback ({self.timeframe} · buy · {c['rr']:g}R)"

    def evaluate(self, now, quote, candles, point, state, market=None, symbol=None):
        c = self.config
        if market is None:
            return None
        symbol = symbol or quote.symbol
        pend = state.get('pending')
        if pend:
            if quote.bid <= pend['sl']:
                state['pending'] = None                      # stop traded through before the buy stop filled
            elif now > pend['expires']:
                state['pending'] = None
            elif quote.ask >= pend['price']:
                state['pending'] = None
                return self._signal(pend, quote, now)
        try:
            bars = market.candles(symbol, self.timeframe, c['lookback'], now=now)
        except Exception as exc:
            state['_feed_note'] = f'{self.timeframe} data unavailable: {exc}'
            return None
        if len(bars) < 61 or bars[-1].time == state.get('last_bar'):
            return None
        first = state.get('last_bar') is None
        state['last_bar'] = bars[-1].time
        closed_at = bars[-1].time + self.bar_seconds
        if first or now - closed_at > c['max_late_seconds']:
            return None                                       # warm-up / restart: never trade an old candle
        s = setup(bars, c)
        if s is None:
            return None
        sid = hashlib.sha1(f"{symbol}:EMAPB:{int(bars[-1].time)}".encode()).hexdigest()[:16]
        state['pending'] = dict(price=round(s['trigger'] + point, quote.digits), sl=round(s['sl'], quote.digits),
                                expires=closed_at + c['stop_bars'] * self.bar_seconds, signal_time=closed_at,
                                signal_id=sid, pattern=s['pattern'], atr=round(s['atr'], quote.digits))
        return None

    def _signal(self, p, quote, now):
        c = self.config
        entry = quote.ask
        risk = entry - p['sl']
        if risk <= 0:
            return None
        dg = quote.digits
        return dict(side='BUY', signal_reason=f"EMA {c['fast']}/{c['slow']} pullback: {p['pattern']} closed above EMA "
                                              f"{c['fast']}, buy stop {p['price']} filled",
                    signal_time=p['signal_time'], trigger_price=p['price'],
                    initial_sl=p['sl'], initial_tp=round(entry + c['rr'] * risk, dg), session=None,
                    timeframe=self.timeframe, entry_candle_end=float(now + c['time_exit_days'] * 86400),
                    config_snapshot=dict(c),
                    extra=dict(signal_id=p['signal_id'], setup='EMA_PULLBACK', pattern=p['pattern'],
                               buy_stop=p['price'], fill_price=round(entry, dg), atr=p['atr']))
