# Confluence Strategy — Rules & Scanner Reference

Grympha Trading Desk · the five-factor Confluence strategy (magic **816002**).
Source of truth: `confluence_strategy.py` (rules), `confluence_scanner.py` (scan loop),
`strategy_settings.py` (dashboard settings), `demo_execution.py` + `risk_check.py` (orders),
`trade_monitor.py` + `strategy_monitors.py` (early exit).
This is an **independent** engine — it shares no inputs or votes with BBMA or ORB.

---

## 1. What Confluence is

A multi-timeframe (H4 → H1 → M15) **confluence scoring** engine. Once per new closed M15 candle it
grades a symbol on five factors (0–5). When the H4 direction is set, the score clears the minimum and
price has not already run too far, it publishes a trade plan with ATR-based levels.

The plan is a **market entry at the current quote** (`order_idea = QUOTE_REFERENCE`). There is no
pending stop/limit trigger. What happens next depends on the bot's execution mode:

- **Analysis only** (default): the plan is shown and tracked as a paper trade.
- **DEMO / REAL executor on**: the plan is sent as a **market order** with SL and TP (see §7).

---

## 2. Direction gate (H4) — required first

Direction comes only from the latest closed **H4** candle:

- **BUY** if `H4 close > EMA50 > EMA200`
- **SELL** if `H4 close < EMA50 < EMA200`
- otherwise **HOLD** (no side → cannot qualify, score still reported)

---

## 3. The five factors (score 0–5)

One point each. Factors 2–5 are evaluated in the H4 direction; with no H4 direction they fail.

| # | Factor | BUY passes when | SELL passes when |
|---|--------|-----------------|------------------|
| 1 | **H4 trend** | `close > EMA50 > EMA200` | `close < EMA50 < EMA200` |
| 2 | **H1 EMA alignment** | `EMA9 > EMA21 > EMA50` | `EMA9 < EMA21 < EMA50` |
| 3 | **M15 RSI(14)** | `40 < RSI < 65` | `35 < RSI < 60` |
| 4 | **M15 MACD** | `MACD line > signal` | `MACD line < signal` |
| 5 | **Near H1 level** | price at or above, and within `sr_near_pct` of, the H1 rolling-50-bar **low** | price at or below, and within `sr_near_pct` of, the H1 rolling-50-bar **high** |

- `score = number of factors passed` (0–5).
- **Qualified** when a direction is set **and** `score >= minimum score` for that pair.
- **Minimum score:** default **4**; can be set per pair (**3, 4 or 5**) — see §8.
- `sr_near_pct` default **0.004 = 0.4%**; S/R lookback = **H1 rolling 50 bars** (`sr_lookback_h1`).

---

## 4. Skip if extended (added 30 Nov 2026)

A qualified signal is **skipped** when price already moved more than `skip_extended_r` stop
distances in the signal's direction over the last hour:

```
moved_R = sign × (entry − open of the M15 candle 4 closed bars back) / |entry − stop_loss|
skip when moved_R > skip_extended_r      (default 1.5, 0 = off, allowed 0.5–5.0)
```

The result carries `skipped = {reason: 'EXTENDED_MOVE', moved_r, limit_r, detail}` and
`qualified = false`, so no plan is published. Reason: after a fast one-hour run the usual pullback
tends to hit the stop. A 1-year replay showed +28R over XAUUSD / XAGUSD / BTCUSD / ETHUSD
(better on 3 of 4).

---

## 5. Trade levels (only when qualified and not skipped)

Computed from **M15 ATR(14)** at the current quote (`entry = ask` for BUY, `bid` for SELL):

| Level | Formula | Default |
|-------|---------|---------|
| Stop loss | `entry − sign × sl_atr × ATR` | `sl_atr = 1.5` |
| TP1 | `entry + sign × tp1_atr × ATR` | `tp1_atr = 2.0` |
| TP2 | `entry + sign × tp2_atr × ATR` | `tp2_atr = 3.5` |
| RR1 / RR2 | `tp1_atr / sl_atr` · `tp2_atr / sl_atr` | **1.33R / 2.33R** |

(`sign = +1` BUY, `−1` SELL.) The broker order carries **SL and TP2**. TP1 is the level for the
optional partial close / break-even (§9). Also emitted: `confirmation_utc` = M15 close + 15 min,
`expires_utc` = M15 close + 30 min — the next-M15-close review time, not an order expiry.

---

## 6. Indicators (per timeframe, via the `ta` library, default params)

`EMA 9 / 21 / 50 / 200`, `RSI(14)`, `MACD(12,26,9)`, `ATR(14)`, `BollingerBands(20,2)` on Close.
Computed independently on M15, H1 and H4. Warm-up / non-finite values or `ATR ≤ 0` → the symbol is
blocked for that cycle (never scored on bad data).

---

## 7. From signal to order (`demo_execution.py`)

Only when the DEMO/REAL executor is on. A qualified plan becomes an order only if **every** check passes;
otherwise the attempt is recorded with the reason and nothing is sent:

1. **Fresh setup only** — a new analysis (`new_analysis = true`) created after the bot started, with no
   tracking gap. Cached or resumed setups → `SKIPPED_OLD_SETUP` (never a late entry).
2. **Pair on** for Confluence in **Pairs on/off**.
3. **One at a time** — no other active or uncertain Confluence attempt on the same pair → else `SKIPPED_BUSY`.
4. **Trade hours** — the pair's own Confluence hours if set (`pair_hours`, MT5 server time), else the
   Confluence trade window → else `SKIPPED_WINDOW`. Open positions keep running outside the hours.
5. **Weekend rule** — no new non-crypto entries from the Friday close time → `SKIPPED_WEEKEND`.
6. **Duplicate-bot pause** — if another bot copy trades the account → `BLOCKED`.
7. **Position cap** — open positions + pending orders (all pairs, manual included) below the dashboard cap
   → else `SKIPPED_CAPACITY`.
8. **News filter** — MT5-calendar blackout, **fail-closed** when the feed is unavailable → `BLOCKED_NEWS`.
9. **Risk / request checks** (`risk_check.py`) — valid prices, SL/TP on the right side, broker minimum stop
   distance, lot from the risk settings → else `BLOCKED`.
10. **Portfolio guard** — total / per-pair / per-currency exposure → else `BLOCKED_PORTFOLIO`.
11. **Reserve, then send once** — the attempt is saved before the broker send and is **never resent**.

REAL mode also requires the exact saved account, hedging and algo-trading permissions.

---

## 8. Dashboard settings (Settings → Strategy setups → Confluence)

Stored in the dashboard database (meta key `strategy_settings`) and read by the bot every cycle — no
restart needed.

| Setting | Values | Default | Effect |
|---------|--------|---------|--------|
| `min_score` | 3, 4, 5 | 4 | Minimum score for all pairs (H4 direction always required) |
| `pair_scores` | `{symbol: 3/4/5}` | none | Overrides the minimum for that pair |
| `skip_extended_r` | 0 or 0.5–5.0 | 1.5 | §4; 0 = off |
| `pair_hours` | `{symbol: {start, end}}` HH:MM server | none | That pair enters only inside its own hours, instead of the Confluence trade window |

Until the first save, defaults come from `config.json → "confluence"`.

---

## 9. Managing open trades

- **Optional management** (shared with BBMA/ORB, from Settings): partial close and break-even at TP1,
  trailing stop. Off unless turned on.
- **Trade Monitor / early exit** (`trade_monitor.py`), on each closed M15 candle:
  - Invalidation level = the **low (BUY) / high (SELL) of the preceding five M15 bars**.
  - **EXIT_CONFIRMED** = two post-fill M15 closes beyond that level → the position is closed only if the
    Confluence **auto early-exit** switch is on (Settings popup; one switch for DEMO and REAL).
  - **WATCH** = one close beyond it, or momentum weakening. **HOLD** = nothing confirmed.
- **Close-review flag:** if a later analysis loses the qualification or flips side, the position is flagged
  `CLOSE_REVIEW`. This flag is review-only; it does not close the trade.
- **Paper tracking** (analysis-only mode): the paper trade is closed by rule (`PAPER_CLOSED_RULE`) when the
  H4 direction changes or the score falls below the minimum.
- **Weekend close** (`weekend_close.py`): positions are closed from Friday 20:00 MT5 server time
  (`weekend_close.friday_time`); BTCUSD / ETHUSD stay open by default.

---

## 10. The scanner (`confluence_scanner.py`)

Runs on its **own cadence**, separate from BBMA:

1. **Enabled?** Skips entirely if Confluence is disabled in config.
2. **Due?** Only runs when `time.monotonic() >= next_due`; then sets `next_due += check_seconds`
   (default **300 s** = every 5 minutes).
3. **Per symbol** in `confluence.symbols` (default: the XAU/GOLD symbols, else the configured list):
   - Skipped if that pair is turned off for Confluence in **Pairs on/off** (`pair_controls`).
   - Runs `Runner.check(...)`, publishes the result, appends a line to
     `confluence_decisions.jsonl`, and prints `CONFLUENCE <symbol> <score>/5 <reason>`.
4. **Counters returned:** `checked`, `blocked`, `closed`.
5. **MarketClosed** → published as `health = MARKET_CLOSED` (logged once, not spammed).
   Any other error → `health = BLOCKED` with the reason (fail-safe; no scoring on bad data).

---

## 11. Data-quality gates (`Runner.check`) — all must pass

Before any scoring, every cycle verifies:

- **MT5 connected**; symbol selectable; tick & symbol info present.
- **Quote freshness:** `age = now − (tick.time − tick_timestamp_offset_hours × 3600)`.
  Must be `−5 ≤ age ≤ max_tick_age_seconds` (default **180 s** for Confluence).
  `age ≥ −5` runs the market-closed check (weekend/rollover → `MarketClosed`).
- **Valid quote:** `bid > 0`, `ask ≥ bid`, `point > 0`; spread ≤ `max_spread_points` (default 0 = off).
- **Bars per timeframe (M15, H1, H4):** fetch 500 closed bars, require **≥ 250**; confirm bar 0 is
  newer than the last closed bar (closed-bar verification); no duplicate timestamps; finite OHLC;
  valid OHLC geometry.
- **Bar timestamp offset** `bar_timestamp_offset_hours` subtracted; last closed bar age must be within
  `[tf_seconds, 2 × tf_seconds + bar_grace_seconds]` (grace default 120 s), else stale/unclosed.
- **Dedup:** keyed by the last **M15** candle time, cached in `confluence_state.json`. If no new M15
  candle since last run (and the pair's minimum score and skip limit are unchanged), the previous result
  is re-served with `new_analysis = false` and "No new closed M15 candle" prepended — it never re-scores
  the same candle. The cache is cleared automatically if strategy settings or the bar-offset basis change.

---

## 12. Config keys (`config.json → "confluence"`)

```json
"confluence": {
  "enabled": true,
  "symbols": ["XAUUSD", "..."],
  "check_seconds": 300,        // scan cadence
  "min_score": 4               // starting value until the dashboard saves Strategy setups
}
```

Internal defaults not usually surfaced: `sr_lookback_h1 = 50`, `sr_near_pct = 0.004`,
`sl_atr = 1.5`, `tp1_atr = 2.0`, `tp2_atr = 3.5`, `max_spread_points = 0`,
`max_tick_age_seconds = 180`. `skip_extended_r`, `pair_scores` and `pair_hours` live in the dashboard
settings (§8).

---

## 13. Output shape (per symbol, each cycle)

```
strategy=CONFLUENCE, health=OK|MARKET_CLOSED|BLOCKED,
condition={name: BULLISH|BEARISH|HOLD, side},
score=N, max_score=5, min_score, qualified=bool,
factors=[{name, passed, detail} × 5],
skipped= null | {reason: 'EXTENDED_MOVE', moved_r, limit_r, detail},
support, resistance, atr,
entry_plan= null | {side, entry, stop_loss, tp1, tp2, score, rr1, rr2,
                    setup: 'FIVE_FACTOR_CONFLUENCE', order_idea: 'QUOTE_REFERENCE', ...},
reason="N/5 factors passed. ...",
new_analysis=bool,
quote={bid, ask, spread, spread_points, digits, age_seconds},
chart=[last 80 M15 bars], charts={H4,H1,M15}
```

Every decision is appended to `confluence_decisions.jsonl`; the dashboard reads the latest per
symbol for the Confluence view.

---

## 14. Live Test copy

`LIVE_CONFLUENCE` (Live Test agent, one per Confluence pair) runs the same `evaluate` in simulation:
score ≥ the live minimum enters at market once per M15 close; SL 1.5 ATR, TP = TP2 3.5 ATR;
50 % partial + break-even at TP1 (2 ATR); trail 1R from +1R. Paper only — it never sends orders unless
promoted with **Trade live** (magic 816004, not 816002).
