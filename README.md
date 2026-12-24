# Grympha Trading Desk

**A trading desk for MetaTrader 5 that runs on your own Windows PC.** It watches the markets, runs a set of
trading strategies, tests new ideas on paper before they touch real money, and shows all of it in one browser
dashboard.

You stay in control. The desk starts in **analysis only** mode and sends no orders. Placing trades is switched
on step by step: per account (DEMO or REAL), per strategy, per pair and per agent. It never asks for or stores
your broker password. It connects to an MT5 terminal you have already logged in to.

> **Risk warning.** Trading forex, gold, indices and crypto on margin is high risk and is not suitable for
> everyone. Leverage makes losses grow as fast as gains, and you can lose some or all of the money in your
> account. Only trade money you can afford to lose. Grympha is a tool, not financial advice. Past and
> simulated results do not promise future results. Try everything on a DEMO account first.

## Broker

Grympha has been built and tested **only with RoboForex** (MetaTrader 5). Other MT5 brokers can work too, but
they are **not tested**: check the symbol names (suffixes), the server clock offset, spreads and the MT5 news
calendar in the launcher's **Check requirements** before trading, and start on DEMO.

If you would like to support this project and use the same broker as me, please register with this link
(it is my referral link): **[https://my.roboforex.com/en/?a=uvdd](https://my.roboforex.com/en/?a=uvdd)**

## Getting a licence

Grympha runs only with a **licence**. Each licence is made for one MT5 account number and comes with a
temporary password.

1. Send me a licence request by Telegram (**[@Grympha](https://t.me/Grympha)**) or email (**[grympha@gmail.com](mailto:grympha@gmail.com)**) with your name and
   your **MT5 account number** (never your MT5 password: I never need it).
2. I send you a licence file (`grympha_licence_<account>.json`) and a temporary password.
3. Put the licence file in the Grympha folder and start the launcher (`START_APP.cmd`).
4. Log in with your account number and the temporary password, then choose your own new password.
5. Open MT5 logged in to that same account. The bot starts only when the account matches the licence.

<img src="assets/telegram_qr.png" alt="Telegram QR code for @Grympha" width="160">

Your licence says which strategies, agents and dashboard tabs you get and until when. Renewals and changes
reach your launcher by themselves; you do not need a new file. Please do not post your account number in a
public GitHub issue.

## What it does

| Area | What you get |
|---|---|
| **Live strategies** | Three independent engines (BBMA, five-factor Confluence and an opening-range breakout) scan every 15 seconds across up to 20 pairs, metals and crypto. |
| **Live Test** | Paper "agents" trade new strategy ideas in a full simulation, checked against every price tick like a real broker. They build a forward record before any real money is involved. |
| **Trade live, one agent at a time** | When an agent has earned it, you switch on **Trade live** for that agent and pair. The real trade then copies the simulation's entry, stop moves and exit. |
| **Quant Agent** | Replays MT5 history through the same engine to backtest a strategy over months or years before you build or trust it. |
| **Signal Agent** | Grades each new setup A, B, C or X from its backtest and forward record. |
| **Market Scout** | An hourly read of each market: trend, volatility, spread cost and upcoming news. |
| **Trade Review** | Every closed trade is reviewed, and each losing trade gets a plain-language reason (wrong direction, choppy market, stop too tight and so on). |
| **Safety checks** | MT5 calendar news filter, weekend close, risk-based lot sizing, daily targets and loss limits, portfolio limits, a pair-record validator, and a duplicate-bot guard. |
| **System health** | An external watchdog, MT5 reconnects, automatic database backups and Telegram alerts when something needs your attention. |
| **Dashboard** | Overview, positions, execution ledger, trading history, Live Test, backtests, settings and a 3D home view. You can also view it from your phone over a private Tailscale link. |
| **Admin and Users** | The Admin desk issues signed licences that set what each User desk can see and trade. User desks send back encrypted result reports. |

## How it fits together

```
MetaTrader 5 (your logged-in terminal)
        |  prices, history, calendar
        v
  Bot loop (every 15 s) --> live strategies --> checks (news, risk, limits) --> executor --> MT5 orders
        |                                                               ^
        +--> Live Test paper agents ---- Trade live (opt-in) -----------+
        |
        v
  Database --> dashboard (browser), Telegram alerts, Trade Review, Quant / Signal Agent, Market Scout
```

Only the executor can send orders. Research parts (Live Test, Quant Agent, Market Scout and the AI scoring)
are read-only and have no order authority.

## Getting started

1. Install **Python 3.11 (64-bit)** and your broker's **MetaTrader 5**, then log in to your account in MT5.
2. Put this folder somewhere writable (not Program Files), add your licence file (see
   [Getting a licence](#getting-a-licence)) and double-click **`START_APP.cmd`**. Log in with your account
   number and password.
3. In the launcher: **Setup / Install requirements**, **Choose MT5 terminal**, **Configure pairs**, install
   the **Calendar EA** and **Check requirements**.
4. Keep **Analysis only** selected and press **Start bot**. The dashboard opens in your browser.
5. Move to DEMO execution only when you are ready. Then consider REAL.

The full walk-through, including every launcher button, is in **[LAUNCHER_GUIDE.md](LAUNCHER_GUIDE.md)**.

## Guides

| Guide | Covers |
|---|---|
| [STRATEGIES.md](STRATEGIES.md) | Index of all strategies, Live Test, Quant Agent, Signal Agent and Market Scout |
| [BBMA_RULES_AND_SCANNER.md](BBMA_RULES_AND_SCANNER.md), [CONFLUENCE_RULES_AND_SCANNER.md](CONFLUENCE_RULES_AND_SCANNER.md), [ORB_RULES_AND_SCANNER.md](ORB_RULES_AND_SCANNER.md) | Rules of the three live engines |
| [SNR_RULES.md](SNR_RULES.md), [ELLIOTT_RULES.md](ELLIOTT_RULES.md) | Rules of two Live Test agents |
| [DASHBOARD_SETUP.md](DASHBOARD_SETUP.md) | Dashboard, risk sizing and trade management |
| [DEMO_EXECUTION.md](DEMO_EXECUTION.md) | How orders are placed and checked |
| [PORTFOLIO_EXECUTION_HEALTH.md](PORTFOLIO_EXECUTION_HEALTH.md) | Portfolio limits, execution audit and health |
| [TRADE_REVIEW.md](TRADE_REVIEW.md), [DAILY_HISTORY.md](DAILY_HISTORY.md) | Trade Review and daily history |
| [AI_SHADOW.md](AI_SHADOW.md) | AI entry scoring (shadow only, no order authority) |
| [SYNC.md](SYNC.md) | Keeping the desk in step across PCs |
| [INSTALL.txt](INSTALL.txt), [INSTALL_PC_BARU_TANPA_LAUNCHER.txt](INSTALL_PC_BARU_TANPA_LAUNCHER.txt) | Manual install without the launcher |

## Running tests

```powershell
.venv\Scripts\python.exe -m unittest discover -p "test_*.py"
```

The tests use scripted prices and temporary databases. They need no MT5 connection and send no orders.

## Operating notes

## ORB agent (third strategy, v1.26)

`orb_core.py` is the unchanged engine from *Grympha ORB Scanner v1* (opening-range breakout + later retest, XAUUSD M5, EMA200 M5, H4 EMA20 trend, dynamic RR 1.5–3R, one signal per day, skips Wednesday/Thursday and December). `orb_strategy.py` adapts it to this bot (UTC conversion, one-signal-per-day state in `orb_state.json`, plan with TP1 at 1R and ORB's target as TP2) and `orb_scanner.py` runs it each cycle. Trades use magic 816003 and comments like `ORB Retest #a1b2c3`.

Differences from the standalone package: the range is **01:00–06:00 server time** (RoboForex XAUUSD opens at 01:00, so 00:00–06:00 would never be complete); the server offset defaults to `bar_timestamp_offset_hours` (update at DST changes); news uses this bot's shared MT5 calendar filter with the same window as BBMA and Confluence.

**ORB starts in analysis only.** It scans and shows setups but sends no orders until *Settings → Strategy setups → Allow ORB to place trades* is ticked. It has no backtest or live track record yet; run it on DEMO first. **ORB rules in the dashboard (v1.27):** *Settings → Strategy setups → ORB* sets trading days (default skips Wed/Thu), skipped months (default December), signals per day (1–3), the stop-loss buffer beyond the range (BUY/SELL points) and distance factor (default 60/100 pts ×0.9), and take-profit (dynamic 1.5–3R or a fixed 1–5R). Changes apply from the bot's next check. Range/session hours and symbols stay in `config.json` under `"orb"`.

## Automatic database backup (v1.29)

Every 24 hours (and shortly after the first start) the bot saves a verified copy of `dashboard.sqlite3` (trade ledger, history, reviews and dashboard settings) plus `config.json` and `launcher_settings.json` into `backups/<date_time>/`, keeping the newest 14. It uses SQLite's online backup, so the bot keeps running, and checks each copy before keeping it. `.env` (Telegram token) is not copied. Status and a **Back up now** button are on the dashboard's System Health page. Change the schedule in `config.json`: `"backup": {"enabled": true, "every_hours": 24, "keep": 14, "folder": "backups"}` (an absolute folder such as `C:/GrymphaBackups` is allowed, e.g. to keep copies on another drive).

**Restore:** stop the bot, copy `backups/<date_time>/dashboard.sqlite3` over `dashboard.sqlite3`, delete `dashboard.sqlite3-wal` and `dashboard.sqlite3-shm` if present, then start the bot.

## Weekend rule: no positions over the weekend

Every Friday from **20:00 MT5 server time** (the broker's own clock, read from the pair's latest tick, so summer/winter time follows the broker) the bot closes its open positions on every pair except **BTCUSD and ETHUSD**, cancels its pending entry orders on those pairs, and opens no new entries on them until the market reopens. Crypto keeps trading through the weekend. Only the bot's own trades are touched, never manual ones. Each close is sent once; an unconfirmed reply is shown in the Execution Ledger ("Weekend close · UNCONFIRMED") for checking in MT5 and is never resent automatically. Change it in `config.json`: `"weekend_close": {"enabled": true, "friday_time": "20:00", "keep_open": ["BTCUSD", "ETHUSD"]}`.

## Live Test agents trading live (opt-in per agent × pair)

Each Live Test agent card has a **Trade live** switch (off by default; a confirmation shows the agent's
Live Test record and warns on a REAL account). Switched-on agents are listed in **Settings → Live Test
agents trading live**, where **Stop trading live** removes them; the section is hidden when none are on.

- The agent keeps running as a simulation; `agent_execution.py` hands each NEW simulated entry (seen
  within 90 s of the simulated fill) to the executor, which places it at market with every usual check:
  REAL-account check, risk sizing (Settings → Trade management), position cap, news filter, weekend rule,
  duplicate-bot guard, portfolio guard, broker pre-check. Refused if price moved > 0.25R from the
  simulated fill. Strategy trade windows and pair on/off switches do not apply (the agent's own rules do).
- After entry the live trade **mirrors the simulation**: a tighter simulated stop (break-even / trail)
  moves the broker SL, a simulated partial close is copied once, and when the simulated trade closes the
  live position is closed at market. Broker SL/TP stay as a safety net (initial levels; TP capped at 20R
  for agents with no take-profit). Exits follow up to one bot cycle (~15 s) after the simulation.
- Magic number 816004; comments `LT <Agent> #id`, `LT agent mirror close` and so on. The ledger shows
  `LT · <agent>`. One live trade per agent and pair at a time.
- Switching off stops new entries only; an open live trade keeps mirroring until it closes. A paused
  Live Test agent opens no trades. BBMA / Confluence / ORB live-copy agents cannot be switched on: they
  already trade live as their strategy.
- A licensed User whose licence has the Live Test tab can switch Trade live on and off for any agent except the
  ones Admin's licence set live. Their choice survives a restart and a licence update, and ends when Admin
  takes the Live Test tab away.
- Live Test modules never import the bridge (tested); only the executor sends orders.

## View the dashboard from your phone (Tailscale, view only)

The dashboard still listens on this PC only (`127.0.0.1`). Tailscale gives your own devices a private,
encrypted link to it; nothing is opened to the internet.

1. Install Tailscale on this PC and on your phone, signed in to the same account.
2. On this PC: `tailscale serve --bg 8765` (second desk: its own port). It prints
   `https://<pc>.<tailnet>.ts.net`.
3. Put that name in `config.json`: `"dashboard_remote_hosts": ["<pc>.<tailnet>.ts.net"]`, then restart
   the bot (or `dashboard_server.py`).
4. On the phone (Tailscale on): open `https://<pc>.<tailnet>.ts.net/home`.

Only `*.ts.net` names are accepted. Remote pages are read-only: every button that changes something
(controls, settings, Trade live, backtests) is refused unless it comes from this PC. Turn it off with
`tailscale serve --https=443 off`. Never use `tailscale funnel` here: that publishes to the internet.

## Two desks on one PC (two MT5 accounts)

Each desk is its own project folder with its own MT5 installation, `config.json`, database and port:
install MT5 a second time in another folder and log in to the second account there; copy the project
folder and delete `dashboard.sqlite3` in the copy (the launcher rebuilds the copied `.venv` on
Install/Repair); in the second launcher pick that MT5's `terminal64.exe` and port 8766. The launcher
lock is per folder, so both run side by side.

- **Desk name** (launcher, top row; saved in that folder's `launcher_settings.json`): shown in the
  launcher title and tray tooltip, the dashboard header and browser tab, the home page header, and in
  front of every Telegram alert as `[name]`. Without a name the dashboard and home page show the MT5
  server and account type and Telegram alerts are unchanged (`desk_identity.py`).
- **Start with Windows** writes one Startup entry per folder, `Grympha Trading Desk (<folder>).cmd`; an
  older shared `Grympha Trading Desk.cmd` is renamed by the desk it starts. A desk switched on while
  another already starts with Windows waits 20 s per other desk, so the two do not open MT5 together.
