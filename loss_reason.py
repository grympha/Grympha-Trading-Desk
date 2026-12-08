"""Loss reason: why did a losing bot trade lose? Read-only extension of Trade Review (Module 5).

About LOOK_AFTER (4 h) after a losing trade closes, the M1 candles around it are read from MT5
(copy_rates_range only; never an order call) and the trade gets ONE descriptive label:

  EARLY_EXIT_SAVED  closed early (not at the stop) and price later went past the stop: the exit helped.
  GAVE_BACK         reached most of the way to TP1 (or +1R) first, then reversed into a loss.
  CHOPPY            price reached +1R later, but first went a further 1R past the stop (-2R or worse):
                    a stop twice as wide would also have been hit, so the direction was not clear.
  NOISE_STOP        direction was right: stopped fast and/or with a stop smaller than normal 1-minute
                    movement, then price reached +1R within an hour of the stop.
  EARLY_ENTRY       direction was right but the entry chased: price had already moved >= 1R in the
                    trade's direction in the hour before entry, pulled back to the stop, then reached +1R.
  WRONG_TIMING      direction was right but too soon: price reached +1R only later (within 4 h).
  WRONG_DIRECTION   price never reached +1R in the trade's direction within 4 h after the stop.
  NO_DATA           candles unavailable (market closed / history missing).

Times: the ledger's entry/exit epochs and MT5 candle times are both MT5 server time.
A label DESCRIBES one trade; it is not a cause and never changes a rule, order or setting. The weekly
counts per strategy only point at what is worth backtesting (Quant), as the 30 Nov 2026 review showed
(the obvious fixes for that day's losses all lost money over a year).
"""
from __future__ import annotations

import json
import math
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

LOOK_AFTER = 4 * 3600          # seconds of price after the close used for the label
GIVE_UP_AFTER = 3 * 86400      # label NO_DATA if candles still missing this long after the close
MAX_PER_RUN = 4
SCHEMA = '''CREATE TABLE IF NOT EXISTS trade_loss_reasons (
 key TEXT PRIMARY KEY, account_scope TEXT NOT NULL, strategy TEXT NOT NULL, symbol TEXT NOT NULL,
 closed_epoch REAL NOT NULL, notified INTEGER NOT NULL DEFAULT 0, payload TEXT NOT NULL);'''

LABELS = {
    'EARLY_EXIT_SAVED': 'Early exit saved money',
    'GAVE_BACK': 'Gave back profit',
    'CHOPPY': 'Choppy, no clear direction',
    'NOISE_STOP': 'Stop too tight / noise',
    'EARLY_ENTRY': 'Entered too early (chased)',
    'WRONG_TIMING': 'Right direction, wrong timing',
    'WRONG_DIRECTION': 'Wrong direction',
    'NO_DATA': 'No price data',
}
SL_REASON = 'Stop loss'


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def classify(trade: dict, bars: list) -> dict:
    """trade: side, entry, sl (initial), tp1, entry_epoch, exit_epoch, exit_price, exit_reason.
    bars: [(time, open, high, low, close)] M1, server time, covering ~1 h before entry to LOOK_AFTER after exit."""
    side, entry, sl = trade.get('side'), trade.get('entry'), trade.get('sl')
    t_in, t_out = trade.get('entry_epoch'), trade.get('exit_epoch')
    if side not in ('BUY', 'SELL') or not all(_num(v) for v in (entry, sl, t_in, t_out)) or entry == sl:
        return dict(reason='NO_DATA', label=LABELS['NO_DATA'], detail='Entry, stop or times missing.')
    d = 1 if side == 'BUY' else -1
    risk = abs(entry - sl)
    fav = lambda b: d * ((b[2] if d == 1 else b[3]) - entry) / risk       # best point of a candle, in R
    adv = lambda b: d * ((b[3] if d == 1 else b[2]) - entry) / risk       # worst point of a candle, in R
    before = [b for b in bars if t_in - 3600 <= b[0] < t_in - 60]
    during = [b for b in bars if t_in - 60 < b[0] <= t_out]
    after = [b for b in bars if t_out < b[0] <= t_out + LOOK_AFTER]
    if not after:
        return dict(reason='NO_DATA', label=LABELS['NO_DATA'], detail='No candles after the close.')
    tp1 = trade.get('tp1')
    tp1_r = d * (tp1 - entry) / risk if _num(tp1) and d * (tp1 - entry) > 0 else None
    exit_r = d * (trade['exit_price'] - entry) / risk if _num(trade.get('exit_price')) else None
    m = dict(
        risk=risk,
        minutes_open=round((t_out - t_in) / 60, 1),
        mfe_r=round(max(map(fav, during)), 2) if during else None,
        exit_r=round(exit_r, 2) if exit_r is not None else None,
        tp1_r=round(tp1_r, 2) if tp1_r is not None else None,
        pre_move_r=round(d * (entry - before[0][1]) / risk, 2) if before else None,
        stop_vs_m1=round(risk / (sum(b[2] - b[3] for b in before[-30:]) / len(before[-30:])), 2)
        if before and sum(b[2] - b[3] for b in before[-30:]) > 0 else None,
        after_best_r=round(max(map(fav, after)), 2),
        after_worst_r=round(min(map(adv, after)), 2),
    )
    hit = lambda lvl: next((round((b[0] - t_out) / 60) for b in after if fav(b) >= lvl), None)
    m['min_to_1r'] = hit(1.0)
    m['min_to_tp1'] = hit(tp1_r) if tp1_r else None
    if m['min_to_1r'] is not None:   # how far price went against the trade after the stop, before it reached +1R
        upto = t_out + m['min_to_1r'] * 60
        m['worst_before_1r'] = round(min(adv(b) for b in after if b[0] <= upto), 2)

    stop_exit = trade.get('exit_reason') == SL_REASON
    near = max(1.0, 0.8 * tp1_r) if tp1_r else 1.0
    if not stop_exit and m['after_worst_r'] <= -1.0:
        reason = 'EARLY_EXIT_SAVED'
        why = f"Closed at {m['exit_r']:+.2f}R before the stop; price later reached {m['after_worst_r']:+.1f}R."
    elif m['mfe_r'] is not None and m['mfe_r'] >= near:
        reason = 'GAVE_BACK'
        why = f"Went {m['mfe_r']:+.2f}R in profit" + (f" (TP1 {tp1_r:.1f}R)" if tp1_r else '') + ', then reversed.'
    elif m['min_to_1r'] is not None and m['worst_before_1r'] <= -2.0:
        reason = 'CHOPPY'
        why = (f"Price went {m['worst_before_1r']:+.1f}R against the trade before it reached +1R {m['min_to_1r']} min after the stop; "
               "a stop twice as wide would also have been hit.")
    elif m['min_to_1r'] is not None and m['min_to_1r'] <= 60 and (
            m['minutes_open'] <= 10 or (m['stop_vs_m1'] is not None and m['stop_vs_m1'] < 1.5)):
        reason = 'NOISE_STOP'
        why = (f"Stopped after {m['minutes_open']:g} min" + (f" with a stop {m['stop_vs_m1']:g}x a normal 1-minute candle"
               if m['stop_vs_m1'] is not None else '') + f"; price reached +1R {m['min_to_1r']} min after the stop.")
    elif m['min_to_1r'] is not None and m['pre_move_r'] is not None and m['pre_move_r'] >= 1.0:
        reason = 'EARLY_ENTRY'
        why = (f"Price had already moved {m['pre_move_r']:+.1f}R this way in the hour before entry, pulled back to the stop, "
               f"then reached +1R {m['min_to_1r']} min later.")
    elif m['min_to_1r'] is not None:
        reason = 'WRONG_TIMING'
        why = f"Direction was right: price reached +1R {m['min_to_1r']} min after the stop" + (
            f" and TP1 after {m['min_to_tp1']} min." if m['min_to_tp1'] is not None else '.')
    else:
        reason = 'WRONG_DIRECTION'
        why = f"Price kept going against the trade: best +{max(m['after_best_r'], 0):.1f}R, worst {m['after_worst_r']:+.1f}R in the next 4 h."
    return dict(reason=reason, label=LABELS[reason], detail=why, metrics=m)


def _bars(mt5, symbol, start, end):
    """M1 candles between two server-time epochs. A timezone-aware UTC datetime keeps the epoch value
    unchanged (a naive one is read as the PC's local time)."""
    rates = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_M1, datetime.fromtimestamp(start, timezone.utc),
                                 datetime.fromtimestamp(end, timezone.utc))
    if rates is None:
        return []
    return [(int(r['time']), float(r['open']), float(r['high']), float(r['low']), float(r['close'])) for r in rates]


def update(db, mt5, scope, now_server, limit=MAX_PER_RUN) -> int:
    """Label up to `limit` losing reviewed trades whose LOOK_AFTER window has passed. Returns labels written."""
    db.executescript(SCHEMA)
    done = {r['key'] for r in db.execute('SELECT key FROM trade_loss_reasons WHERE account_scope=?', (scope,))}
    rows = db.execute("SELECT key, strategy, symbol, closed_epoch, payload FROM trade_reviews WHERE account_scope=? "
                      "ORDER BY closed_epoch DESC LIMIT 400", (scope,)).fetchall()
    n = 0
    for row in rows:
        if n >= limit:
            break
        if row['key'] in done:
            continue
        r = json.loads(row['payload'])
        if r.get('outcome') != 'LOSS' or not _num(r.get('exit_epoch')) or now_server < r['exit_epoch'] + LOOK_AFTER:
            continue
        trade = dict(side=r.get('side'), entry=r.get('entry'), sl=r.get('sl'), tp1=r.get('tp1'),
                     entry_epoch=r.get('entry_epoch'), exit_epoch=r.get('exit_epoch'),
                     exit_price=r.get('exit_price'), exit_reason=r.get('exit_reason'))
        bars = _bars(mt5, row['symbol'], (trade['entry_epoch'] or r['exit_epoch']) - 3700, r['exit_epoch'] + LOOK_AFTER + 60)
        res = classify(trade, bars)
        if res['reason'] == 'NO_DATA' and now_server < r['exit_epoch'] + GIVE_UP_AFTER:
            continue                                   # try again later (weekend / history catching up)
        try:                                           # a promoted agent's name, from the ledger row
            src = db.execute('SELECT payload FROM demo_orders WHERE key=?', (row['key'],)).fetchone()
            agent = (json.loads(src['payload']).get('agent_label') if src else None) or None
        except Exception:
            agent = None
        res.update(key=row['key'], strategy=row['strategy'], symbol=row['symbol'], side=r.get('side'), agent=agent,
                   setup=r.get('setup'), realised=r.get('realised'), currency=r.get('currency'),
                   exit_epoch=r.get('exit_epoch'), labelled_epoch=time.time())
        old = now_server - r['exit_epoch'] > 86400       # back-filled history: label it, but no Telegram alert
        db.execute('INSERT OR REPLACE INTO trade_loss_reasons VALUES (?,?,?,?,?,?,?)',
                   (row['key'], scope, row['strategy'], row['symbol'], row['closed_epoch'], int(old),
                    json.dumps(res, allow_nan=False)))
        n += 1
    return n


def load(db, scope) -> dict:
    """{trade key: label dict} for the account scope."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='trade_loss_reasons'").fetchone():
        return {}
    return {r['key']: json.loads(r['payload'])
            for r in db.execute('SELECT key, payload FROM trade_loss_reasons WHERE account_scope=?', (scope,))}


def weekly(reasons: dict, now_epoch, days=7) -> list:
    """Per strategy, losing trades closed in the last `days` (by exit time): counts per label, most common first."""
    by = defaultdict(Counter)
    for r in reasons.values():
        if _num(r.get('exit_epoch')) and now_epoch - r['exit_epoch'] <= days * 86400 + 14 * 3600:  # server-time slack
            by[r.get('agent') or r['strategy']][r['reason']] += 1
    out = []
    for strategy, c in by.items():
        total = sum(c.values())
        top, k = c.most_common(1)[0]
        out.append(dict(strategy=strategy, losses=total, counts=dict(c.most_common()),
                        top=top, top_label=LABELS[top], top_share=round(k / total, 2)))
    return sorted(out, key=lambda x: -x['losses'])


def telegram_messages(store, name=None) -> list:
    """Texts for labels not yet announced; marks them announced. `name`: strategy -> display name."""
    out = []
    with store.connect() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='trade_loss_reasons'").fetchone():
            return out
        for row in db.execute('SELECT key, payload FROM trade_loss_reasons WHERE notified=0 ORDER BY closed_epoch').fetchall():
            r = json.loads(row['payload'])
            who = r.get('agent') or (name or (lambda s: s))(r['strategy'])
            money = f" ({r['realised']:+.2f} {r.get('currency') or ''})".rstrip() if _num(r.get('realised')) else ''
            out.append(f"🔍 Loss review · {who} · {r['symbol']} {r.get('side') or ''}{money}\n"
                       f"{r['label']}: {r['detail']}\nDescriptive only — no rule or order was changed.")
            db.execute('UPDATE trade_loss_reasons SET notified=1 WHERE key=?', (row['key'],))
    return out
