// Grympha Trading Desk dashboard · js/livetest.js
// Live Test tab: forward-test agents on live MT5 data. Everything shown is SIMULATED.
// Shares the global scope (core.js helpers: $, esc, fmt, date, chip, paginate, setHTML).
'use strict';
let liveTestData = null, liveTestReq = 0, liveTestBusy = false;

// force: after a start/pause click. The 5 s page poll never starts a second request while one is
// still running (a newer request used to discard every slower answer, leaving "No agents yet").
async function refreshLiveTest(force = false) {
 if (liveTestBusy && !force) return;
 const req = ++liveTestReq; liveTestBusy = true;
 try {
  if (demo) { liveTestData = { agents: [], recent_trades: [], simulation: true }; renderLiveTest(); return; }
  const res = await fetch('api/live-test' + ltRange(), { cache: 'no-store' });
  if (!res.ok) throw Error('HTTP ' + res.status);
  const r = await res.json(); if (req !== liveTestReq) return;
  liveTestData = r; renderLiveTest();
  refreshSignalAgent();
  if (Date.now() - ltHistAt > 60000) refreshLtHistory();
 } catch (e) { if (req !== liveTestReq) return; liveTestData = { error: e.message, agents: [], recent_trades: [] }; renderLiveTest(); }
 finally { if (req === liveTestReq) liveTestBusy = false; }
}

// Agents date filter: whole days in Malaysia time (UTC+8); "To" includes that day. Empty = all time.
function ltRange() {
 const day = id => { const v = ($(id) || {}).value; return v ? Date.parse(v + 'T00:00:00+08:00') / 1000 : null; };
 const f = day('lt-agent-from'), t = day('lt-agent-to'), q = [];
 if (f != null) q.push('from=' + f);
 if (t != null) q.push('to=' + (t + 86400));
 return q.length ? '?' + q.join('&') : '';
}

// History date filter: whole days on the clock the table shows (MT5, or local if chosen in Settings). The page
// holds only the newest 1,000 trades, so chosen days are fetched on their own, again each minute.
let ltHist = null, ltHistReq = 0, ltHistAt = 0, ltHistNote = '';
function ltHistRange() {
 const day = (id, add) => {
  const v = $(id).value; if (!v) return null;
  const d = new Date(v + 'T00:00:00' + (timeMode === 'LOCAL' ? '' : 'Z')); d.setDate(d.getDate() + add);
  return d / 1000 - tzShift();
 };
 const f = day('lt-history-from', 0), t = day('lt-history-to', 1), q = [];
 if (f != null) q.push('from=' + f);
 if (t != null) q.push('to=' + t);
 return q.length ? '?' + q.join('&') : '';
}
async function refreshLtHistory() {
 const range = ltHistRange(), req = ++ltHistReq; ltHistAt = Date.now();
 if (!range || demo) { ltHist = null; ltHistNote = ''; renderLiveTest(); return; }
 try {
  const res = await fetch('api/live-test-trades' + range, { cache: 'no-store' });
  if (!res.ok) throw Error(res.status === 404 ? 'Restart the bot to use the date filter.' : 'Dates not loaded: HTTP ' + res.status);
  const r = await res.json(); if (req !== ltHistReq) return;
  ltHist = r.trades; ltHistNote = '';
 } catch (e) { if (req !== ltHistReq) return; ltHist = []; ltHistNote = e.message; }
 renderLiveTest();
}

function ltControl(agentId, action) {
 fetch('api/live-test-control', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Dashboard-Request': 'controls' }, body: JSON.stringify({ action, agent_id: agentId }) })
  .then(async res => { if (!res.ok) throw Error(res.status === 409 || res.status === 403 ? await res.text() : 'HTTP ' + res.status); return refreshLiveTest(true); })
  .catch(err => { const n = $('lt-note'); if (n) n.textContent = 'Control failed: ' + err.message; });
}

function ltBulk(action) {
 fetch('api/live-test-control', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Dashboard-Request': 'controls' }, body: JSON.stringify({ action }) })
  .then(res => { if (!res.ok) throw Error('HTTP ' + res.status); return refreshLiveTest(true); })
  .catch(err => { const n = $('lt-note'); if (n) n.textContent = 'Control failed: ' + err.message; });
}

// v1.59 readable names and MT5 time for the Live Test tables
const ltMt5 = e => e == null ? '—' : mt5Time(e);
const ltCode = v => { v = String(v ?? ''); return !v ? '—' : v.length <= 3 ? v : v.replaceAll('_', ' ').toLowerCase().replace(/(\d+)pct/g, '$1%').replace(/^./, c => c.toUpperCase()); };
const ltAge = sec => { const m = Math.round((sec || 0) / 60), d = Math.floor(m / 1440), h = Math.floor(m % 1440 / 60); return d ? `${d}d ${h}h` : h ? `${h}h ${m % 60}m` : `${m}m`; };
const ltDg = v => v == null ? 2 : Math.abs(v) < 20 ? 5 : Math.abs(v) < 1000 ? 3 : 2; // same digits as saPx
let ltNames = {}, ltLabels = {};
const ltAgent = x => ltLabels[x.agent_id] || ltName(x.strategy_id);
function ltNameMap(agents) {
 const m = {}; for (const a of agents) { const n = String(a.label || '').split(/ \(| · /)[0].trim(); if (n && !m[a.strategy_id]) m[a.strategy_id] = n; }
 const seen = {}; for (const n of Object.values(m)) seen[n] = (seen[n] || 0) + 1;
 for (const [k, n] of Object.entries(m)) if (seen[n] > 1) m[k] = n + ' · ' + k.split('_').pop().toLowerCase();
 ltNames = m;
 ltLabels = Object.fromEntries(agents.map(a => [a.id, a.label]).filter(([, l]) => l));
}
const ltName = id => ltNames[id] || ltCode(id);
function ltRows() { return ltHist || (liveTestData && liveTestData.recent_trades) || []; }
function ltFiltered() {
 const st = $('lt-filter-strategy').value, sy = $('lt-filter-symbol').value, rs = $('lt-filter-reason').value, dq = $('lt-filter-status').value;
 return ltRows().filter(t => (st === 'ALL' || t.strategy_id === st) && (sy === 'ALL' || t.symbol === sy)
  && (rs === 'ALL' || t.exit_reason === rs) && (dq === 'ALL' || t.data_quality_status === dq));
}
function ltFillSelect(id, values, label = ltCode) {
 const el = $(id); if (!el) return; const keep = el.value;
 el.innerHTML = '<option value="ALL">All</option>' + values.map(v => `<option value="${esc(v)}">${esc(label(v))}</option>`).join('');
 el.value = [...el.options].some(o => o.value === keep) ? keep : 'ALL';
}

// Tick-mode agents (TrailFlip): what the stop-and-reverse is doing right now.
const LT_TICK_MODE = { BUY: 'Long', SELL: 'Short', FLAT: 'Flat · entry stops armed', WARMING_UP: 'Warming up (first minute)',
 DAILY_LIMIT: 'Stopped for today (daily loss limit)', FLIP_COOLDOWN: 'Exits only · too many flips (15 min)',
 WIDE_SPREAD: 'Exits only · spread too wide', NO_TREND: 'Waiting for a trend or burst',
 OUT_OF_SESSION: 'Outside trading hours (London open to New York close)' };
function ltTickLines(s) {
 if (!s) return '';
 const px = v => v == null ? '—' : Number(v).toFixed(2), level = s.level != null ? px(s.level) : (s.buy_stop != null ? `buy ${px(s.buy_stop)} · sell ${px(s.sell_stop)}` : '—');
 return `<li class="step-label"><span>Now</span><b>${esc(LT_TICK_MODE[s.mode] || s.mode)}</b></li>`
  + `<li class="step-label"><span>Trail D · level</span><b>${px(s.trail)} · ${level}</b></li>`
  + `<li class="step-label"><span>Flips last hour · today</span><b>${s.flips_last_hour}/${s.max_flips ?? '—'} · ${s.today_r >= 0 ? '+' : ''}${s.today_r}R</b></li>`;
}
// A licensed User starts, pauses and promotes agents, except those Admin's licence set live (dashboard_access.agent_refusal).
const ltAdmin = () => typeof isAdminView !== 'function' || isAdminView();
function renderLiveTest() {
 const r = liveTestData; if (!r) return;
 const admin = ltAdmin();
 $('lt-bulk').hidden = !admin;   // Start all / Pause all
 if ($('lt-note')) $('lt-note').textContent = r.error
  ? ('Live Test unavailable: ' + r.error)
  : 'Entries, exits and P/L here are simulated on live MT5 market data. Agents with Trade live ON also place real orders on MT5.';
 // Sort agents by Net R (best first); replaced versions sink to the bottom.
 const nr = a => (a.stats || {}).net_r || 0, vt = a => (a.stats || {}).valid_trades || 0;
 const oldv = a => (a.superseded && a.status !== 'RUNNING') ? 1 : 0;
 const agents = (r.agents || []).slice().sort((a, b) => (oldv(a) - oldv(b)) || (nr(b) - nr(a)) || (vt(b) - vt(a)));
 ltNameMap(agents);
 const current = agents.filter(a => !oldv(a)), totR = current.reduce((t, a) => t + nr(a), 0);
 setHTML('lt-totals', `<div><strong>${current.filter(a => a.status === 'RUNNING').length}</strong>agents running</div>`
  + `<div><strong>${current.filter(a => a.trade_live).length}</strong>trading live</div>`
  + `<div><strong>${current.reduce((t, a) => t + vt(a), 0).toLocaleString()}</strong>closed trades</div>`
  + `<div><strong class="${totR >= 0 ? 'buy' : 'sell'}">${totR >= 0 ? '+' : ''}${totR.toFixed(1)}R</strong>net, current agents</div>`);
 // One feed warning instead of a feed column: shown when no running agent has a live price.
 const run = current.filter(a => a.status === 'RUNNING'), deadFeed = run.length > 0 && !run.some(a => a.feed_status === 'LIVE');
 if ($('lt-feed')) { $('lt-feed').hidden = !deadFeed; $('lt-feed').textContent = 'No price feed for any pair. Agents keep their records but take no new trades until MT5 reconnects.'; }
 const maxR = Math.max(1, ...agents.map(a => Math.abs(nr(a))));
 // Best candidate = highest-win-rate agent that has at least one closed trade.
 if ($('lt-best')) {
  const cn = a => (a.stats || {}).net_r_capped ?? nr(a);   // one huge trade cannot make the best agent
  const best = agents.filter(a => vt(a) > 0 && (a.stats || {}).win_rate != null).sort((a, b) => cn(b) - cn(a))[0];
  if (best) {
   const s = best.stats, net = nr(best), c = cn(best), sg = v => (v >= 0 ? '+' : '') + v.toFixed(1) + 'R';
   $('lt-best').textContent = `Best: ${best.label || best.strategy_id} · ${best.symbol} — `
    + `${sg(c)} with each trade capped at ±5R (net ${sg(net)}) · ${(100 * s.win_rate).toFixed(1)}% win · ${vt(best)} trade${vt(best) === 1 ? '' : 's'}`;
  } else {
   $('lt-best').textContent = 'No candidate yet — no closed trades.';
  }
 }
 // Strategy agents as a list: filter by strategy / pair / status, 25 per page, same sort as before.
 ltFillSelect('lt-agent-strategy', [...new Set(agents.map(a => a.strategy_id))].sort((a, b) => ltName(a).localeCompare(ltName(b))), ltName);
 ltFillSelect('lt-agent-symbol', [...new Set(agents.map(a => a.symbol))].sort(), v => v);
 const fs = $('lt-agent-strategy').value, fy = $('lt-agent-symbol').value, ft = $('lt-agent-status').value, fw = $('lt-agent-winrate').value, q = ($('lt-agent-q') || {}).value?.trim().toLowerCase() || '';
 const shown = agents.filter(a => (!q || `${a.label || a.strategy_id} ${a.symbol}`.toLowerCase().includes(q)) && (fs === 'ALL' || a.strategy_id === fs) && (fy === 'ALL' || a.symbol === fy)
  && (fw === 'ALL' || 100 * ((a.stats || {}).win_rate ?? -1) >= Number(fw))
  && (ft === 'ALL' ? !oldv(a) : (ft === 'LIVE' ? a.trade_live : ft === 'OLD' ? (a.superseded && a.status !== 'RUNNING') : ft === 'PAUSED' ? (a.status === 'PAUSED' && !a.superseded) : a.status === ft)));
 $('lt-agent-count').textContent = `${shown.length} of ${current.length} current agents · ${current.filter(a => a.status === 'RUNNING').length} running · ${agents.length - current.length} old versions${ltRange() ? ' · results for the chosen dates only' : ''}`;
 paginate('lt-agents', 'lt-agents-pager', shown, a => {
  const locked = !admin && (accessInfo()?.agents || []).includes(a.id);
  const running = a.status === 'RUNNING', old = a.superseded && !running, s = a.stats || {}, net = Number(s.net_r || 0);
  const wr = s.win_rate == null ? '—' : (100 * s.win_rate).toFixed(1) + '%';
  const tick = a.tick_state ? `<small>${esc(LT_TICK_MODE[a.tick_state.mode] || a.tick_state.mode)}</small>` : '';
  const live = a.trade_live_allowed === false ? '<span class="muted small">Trades live as its strategy</span>'
   : `<label class="lt-live${a.trade_live ? ' on' : ''}" title="${locked ? 'Set by Admin' : "Place this agent's new entries on MT5 too (real orders)"}"><input type="checkbox" data-lt-live="${esc(a.id)}" ${a.trade_live ? 'checked' : ''} ${demo || locked ? 'disabled' : ''}> Trade live${a.trade_live ? ' · ON' : ''}</label>`;
  const state = old ? '<small>Old version · replaced by current settings</small>' : running ? '' : '<small class="warn-text">Paused</small>';
  const feed = !deadFeed && running && a.feed_status !== 'LIVE' ? `<small>Feed: ${esc(ltCode(a.feed_status))}</small>` : '';
  const st = a.stats_tick || {}, tn = Number(st.net_r || 0);
  const tickRec = st.valid_trades > 0 ? `<small title="Trades whose stop and target were checked on every tick, as a broker does">Tick-checked: ${st.valid_trades} trades, ${tn >= 0 ? '+' : ''}${tn.toFixed(2)}R</small>` : '';
  const sig = a.last_signal ? `<small title="${esc(a.last_signal.reason || '')}">Last signal ${esc(a.last_signal.side)} · ${esc(a.last_signal.reason || '')}</small>` : '';
  const w = Math.max(1, Math.abs(net) / maxR * 50), txt = `${net >= 0 ? '+' : ''}${net.toFixed(1)}R`;
  const bar = !(s.valid_trades > 0) ? '<span class="lt-rbar-none">no trades yet</span>' : net >= 0
   ? `<i class="g" style="width:${w}%"></i><span class="buy" style="left:calc(50% + ${w}% + 6px)">${txt}</span>`
   : `<i class="l" style="width:${w}%"></i><span class="sell" style="right:calc(50% + ${w}% + 6px)">${txt}</span>`;
  return `<tr class="${a.trade_live ? 'lt-row-live' : ''}${old ? ' lt-row-old' : ''}"><td class="lt-name"><b>${esc(a.label || a.strategy_id)}</b>${a.trade_live ? '<span class="lt-live-tag">Live</span>' : ''}${state}${feed}${tick}${tickRec}${sig}</td>`
   + `<td><b>${esc(a.symbol)}</b></td><td class="lt-rcell" title="${(s.affected_by_data ?? 0)} trade(s) affected by data gaps"><div class="lt-rbar">${bar}</div></td>`
   + `<td class="num">${wr}</td><td class="num">${s.valid_trades ?? 0}</td>`
   + `<td class="lt-actions">${old ? '<span class="muted small">Trades kept · cannot start</span>' : `<button type="button" class="button" data-lt-agent="${esc(a.id)}" data-lt-action="${running ? 'pause' : 'start'}"${locked ? ' disabled title="Set by Admin"' : ''}>${running ? 'Pause' : 'Start'}</button>${live}`}${ltCanVary(a) ? `<button type="button" class="button" data-lt-variant="${esc(a.id)}" title="Start a new paper agent with your own exit, stop or hours rules">Try a variant</button>` : ''}</td></tr>`;
 }, { pageSize: 30, colspan: 6, empty: agents.length ? 'No agents match these filters.' : 'No Live Test agents registered yet. Start the bot to initialise the default agents.' });

 const positions = [];
 for (const a of agents) for (const p of (a.open_positions || [])) positions.push(Object.assign({ label: a.label }, p));
 { const c = $('lt-open-count'); c.textContent = positions.length; c.hidden = !positions.length; }
 paginate('lt-positions', 'lt-positions-pager', positions, p => {
  const buy = p.side === 'BUY', pnl = p.unrealized_pnl;
  return `<tr><td>${esc(p.label || ltName(p.strategy_id))}</td><td><b>${esc(p.symbol)}</b></td><td class="${buy ? 'buy' : 'sell'}">${esc(p.side)}</td>`
   + `<td>${saPx(p.entry_price)}</td><td>${saPx(p.current_price)}</td><td>${saPx(p.initial_sl)}</td><td>${saPx(p.initial_tp)}</td>`
   + `<td class="${(pnl || 0) >= 0 ? 'buy' : 'sell'}">${p.unrealized_r == null ? '—' : fmt(p.unrealized_r, 2) + 'R'}<small>${fmt(pnl, ltDg(p.entry_price))}</small></td>`
   + `<td class="nowrap">${ltAge(p.age_seconds)}</td><td>${esc(ltCode(p.data_quality_status || 'OK'))}</td></tr>`;
 }, { pageSize: 10, colspan: 10, empty: 'No open simulated positions.' });

 // per-symbol summary (R-based roll-up across agents)
 const bySym = r.by_symbol || [];
 setHTML('lt-symbols', bySym.length ? bySym.slice().sort((a, b) => (b.net_r || 0) - (a.net_r || 0)).map(d => {
  const wr = d.win_rate == null ? '—' : Math.round(100 * d.win_rate) + '%', n = d.net_r || 0;
  return `<div title="${d.agents ?? 0} agents · ${d.signals ?? 0} signals · ${d.no_fill ?? 0} no fill · ${d.data_gap ?? 0} data gaps · feed ${esc(d.feed || '—')}">`
   + `<b>${esc(d.symbol)}</b><span class="${n >= 0 ? 'buy' : 'sell'}">${n >= 0 ? '+' : ''}${n.toFixed(1)}R</span> <span class="muted">· ${d.valid ?? d.closed ?? 0} trades · ${wr} win</span></div>`;
 }).join('') : '<p class="empty">No agents yet.</p>');

 // signal log: setups that never became a position (skipped / NO_FILL / cancelled)
 paginate('lt-signals', 'lt-signals-pager', r.recent_signals || [], s => {
  const sell = s.side === 'SELL';
  return `<tr><td class="nowrap">${esc(ltMt5(s.epoch))}</td><td>${esc(ltAgent(s))}</td><td><b>${esc(s.symbol || '—')}</b></td>`
   + `<td class="${s.side ? (sell ? 'sell' : 'buy') : ''}">${esc(s.side || '—')}</td><td>${esc(ltCode(s.event))}</td>`
   + `<td>${esc(s.reason ? ltCode(s.reason) : s.detail || '—')}</td><td>${saPx(s.h4_target_price)}</td></tr>`;
 }, { pageSize: 10, colspan: 7, empty: 'No signal-log entries yet.' });

 // A chosen filter stays chosen when the new dates hold no such trade.
 const kept = (id, vals) => [...new Set([...vals, $(id).value])].filter(v => v && v !== 'ALL');
 ltFillSelect('lt-filter-strategy', kept('lt-filter-strategy', ltRows().map(t => t.strategy_id)).sort((a, b) => ltName(a).localeCompare(ltName(b))), ltName);
 ltFillSelect('lt-filter-symbol', kept('lt-filter-symbol', ltRows().map(t => t.symbol)).sort(), v => v);
 ltFillSelect('lt-filter-reason', kept('lt-filter-reason', ltRows().map(t => t.exit_reason)));
 const found = ltFiltered().length;
 $('lt-history-note').textContent = ltHistNote || `${found.toLocaleString()} trade${found === 1 ? '' : 's'}`
  + (ltHist ? '' : ltRows().length >= 1000 ? ' · newest 1,000 only, pick dates for older ones' : '');
 paginate('lt-trades', 'lt-trades-pager', ltFiltered(), t => {
  const buy = t.side === 'BUY', r2 = t.pnl_r;
  return `<tr data-lt-trade="${esc(t.trade_id)}"><td class="nowrap">${esc(ltMt5(t.exit_time))}</td><td>${esc(ltAgent(t))}</td><td><b>${esc(t.symbol)}</b></td>`
   + `<td class="${buy ? 'buy' : 'sell'}">${esc(t.side)}</td><td>${saPx(t.entry_price)}</td><td>${saPx(t.exit_price)}</td>`
   + `<td>${esc(ltCode(t.exit_reason))}</td><td class="${(t.price_pnl || 0) >= 0 ? 'buy' : 'sell'}">${fmt(t.price_pnl, ltDg(t.entry_price))}</td>`
   + `<td>${r2 == null ? '—' : fmt(r2, 2) + 'R'}</td><td>${esc(ltCode(t.data_quality_status || 'OK'))}</td></tr>`;
 }, { pageSize: 10, colspan: 10, empty: 'No closed simulated trades match these filters.' });
}

// ---- CSV (filtered export is client-side from loaded rows; "all" streams from the server) ----
const LT_CSV = ['trade_id', 'strategy_id', 'strategy_version', 'config_id', 'symbol', 'timeframe', 'session', 'side',
 'signal_reason', 'signal_time', 'trigger_price', 'entry_time', 'entry_price', 'initial_sl', 'initial_tp',
 'entry_spread', 'exit_time', 'exit_price', 'exit_spread', 'exit_reason', 'duration_seconds', 'price_pnl',
 'pnl_r', 'data_quality_status',
 // structure columns shared across the Live Test agents (empty where N/A):
 'signal_id', 'config_variant', 'setup', 'h4_liquidity_type', 'h4_target_price', 'ltf_swing_time',
 'ltf_swing_level', 'sweep_time', 'sweep_extreme', 'fvg_high', 'fvg_low', 'fvg_confirm_time', 'fvg_midpoint',
 'fill_price', 'ref_high', 'ref_low', 'choch_time', 'choch_level', 'target_level', 'mfe_r', 'mae_r'];
const LT_CSV_TIME = ['signal_time', 'entry_time', 'exit_time', 'ltf_swing_time', 'sweep_time', 'fvg_confirm_time', 'choch_time'];
function ltIso(e) { return e == null || e === '' ? '' : new Date(e * 1000).toISOString().replace(/\.\d+Z$/, 'Z'); }
function ltCsvDownload(rows, name) {
 const q = v => '"' + String(v ?? '').replaceAll('"', '""') + '"';
 const line = t => LT_CSV.map(k => {
  let v = t[k]; if (LT_CSV_TIME.includes(k)) v = ltIso(v);
  v = String(v ?? '').replace(/^([=+@-])/, "'$1"); return q(v);
 }).join(',');
 const csv = [LT_CSV.join(','), ...rows.map(line)].join('\r\n');
 const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }));
 const a = document.createElement('a'); a.href = url; a.download = name; a.click();
 setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---- wire static controls (panel elements exist at load) ----
$('lt-agents').addEventListener('click', e => {
 const v = e.target.closest('[data-lt-variant]'); if (v) return ltVariantOpen(v.dataset.ltVariant);
 const b = e.target.closest('[data-lt-agent]'); if (b) ltControl(b.dataset.ltAgent, b.dataset.ltAction);
});

// ---- Try a variant: a new paper agent = this agent + fixed break-even / trailing / stop / hours ----
const ltCanVary = a => !String(a.strategy_id).startsWith('LIVE_') && !demo && ltAdmin();
let ltVariantBase = null;
function ltVariantRules() {
 const num = id => $(id).value === '' ? NaN : Number($(id).value), v = {};
 const be = $('ltv-be').value, tr = $('ltv-tr').value;
 if (be !== 'own') v.breakeven = be === 'off' ? 'off' : { r: num('ltv-be-r'), offset_points: num('ltv-be-off') || 0 };
 if (tr !== 'own') v.trailing = tr === 'off' ? 'off' : { start_r: num('ltv-tr-start'), distance_r: num('ltv-tr-dist') };
 if ($('ltv-stop').value !== '') v.stop_points = num('ltv-stop');
 if ($('ltv-hours').checked) v.window = { start: $('ltv-from').value, end: $('ltv-to').value };
 return v;
}
// Same wording as the server's label suffix (live_test_variant.describe).
function ltVariantText(v) {
 const p = [], g = x => String(+Number(x).toFixed(4));
 if (v.breakeven === 'off') p.push('no BE'); else if (v.breakeven) p.push(`BE ${g(v.breakeven.r)}R`);
 if (v.trailing === 'off') p.push('no trail'); else if (v.trailing) p.push(`trail ${g(v.trailing.start_r)}R/${g(v.trailing.distance_r)}R`);
 if (v.stop_points != null) p.push(`stop ${g(v.stop_points)} pt`);
 if (v.window) p.push(`${v.window.start}–${v.window.end}`);
 return p.join(', ');
}
function ltVariantSync() {
 $('ltv-be-r').disabled = $('ltv-be-off').disabled = $('ltv-be').value !== 'set';
 $('ltv-tr-start').disabled = $('ltv-tr-dist').disabled = $('ltv-tr').value !== 'set';
 $('ltv-from').disabled = $('ltv-to').disabled = !$('ltv-hours').checked;
 const t = ltVariantText(ltVariantRules()), a = ltVariantBase || {};
 const base = String(a.label || a.strategy_id).split(' · variant: ')[0];   // a variant's rules are replaced, not added
 $('ltv-preview').textContent = t ? `Creates a new paper agent ${base} · variant: ${t}. The original is unchanged.` : 'Change at least one rule from the agent’s own.';
 $('ltv-save').disabled = !t;
}
function ltVariantOpen(id) {
 const a = ((liveTestData && liveTestData.agents) || []).find(x => x.id === id); if (!a) return;
 const c = (data && data.meta && data.meta.trade_controls) || {};
 ltVariantBase = a;
 $('ltv-sub').textContent = `${a.label || a.strategy_id} · ${a.symbol}`;
 // A variant of a variant starts from that variant's own rules (the new rules replace them).
 const v = (a.config && a.config.variant_rules) || {}, be = v.breakeven, tr = v.trailing;
 $('ltv-be').value = be === 'off' ? 'off' : be ? 'set' : 'own';
 $('ltv-tr').value = tr === 'off' ? 'off' : tr ? 'set' : 'own';
 $('ltv-stop').value = v.stop_points ?? '';
 $('ltv-hours').checked = !!v.window;
 if (v.window) { $('ltv-from').value = v.window.start; $('ltv-to').value = v.window.end; }
 $('ltv-be-r').value = be?.r ?? 1; $('ltv-be-off').value = be?.offset_points ?? c.breakeven_offset_points ?? 0;
 $('ltv-tr-start').value = tr?.start_r ?? c.trailing_start_r ?? 1; $('ltv-tr-dist').value = tr?.distance_r ?? c.trailing_distance_r ?? 1;
 $('ltv-message').textContent = '';
 ltVariantSync(); $('lt-variant-dialog').showModal();
}
async function ltVariantSave() {
 const btn = $('ltv-save'); btn.disabled = true; $('ltv-message').textContent = '';
 try {
  const res = await fetch('api/live-test-control', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Dashboard-Request': 'controls' }, body: JSON.stringify({ action: 'variant', agent_id: ltVariantBase.id, variant: ltVariantRules() }) });
  if (!res.ok) throw Error(res.status === 400 || res.status === 409 ? await res.text() : 'HTTP ' + res.status);
  const out = await res.json();
  $('lt-variant-dialog').close();
  await refreshLiveTest(true);
  const n = $('lt-note'); if (n) n.textContent = 'Variant started: ' + out.label;
 } catch (err) { $('ltv-message').textContent = 'Not started: ' + err.message; btn.disabled = false; }
}
for (const id of ['ltv-be', 'ltv-tr', 'ltv-hours', 'ltv-be-r', 'ltv-be-off', 'ltv-tr-start', 'ltv-tr-dist', 'ltv-stop', 'ltv-from', 'ltv-to']) $(id).addEventListener('input', ltVariantSync);
$('ltv-save').addEventListener('click', ltVariantSave);
$('lt-variant-dialog').addEventListener('click', e => { if (e.target.closest('[data-ltv-close]')) $('lt-variant-dialog').close(); });
// "Trade live" switch: the agent's NEW simulated entries are also placed on MT5 (listed in Settings).
$('lt-agents').addEventListener('change', async e => {
 const box = e.target.closest('[data-lt-live]'); if (!box) return;
 const a = ((liveTestData && liveTestData.agents) || []).find(x => x.id === box.dataset.ltLive) || {}, on = box.checked;
 const s = a.stats || {}, real = document.body.classList.contains('real-account');
 const msg = on
  ? `Trade ${a.label || a.strategy_id} · ${a.symbol} LIVE?\n\nIts NEW simulated entries will also be placed on MT5 at market, sized by Settings → Trade management, with the usual position cap, news filter, weekend rule and duplicate guard. Exits, partial closes and stop moves copy the simulation.\n\nLive Test record: ${s.valid_trades ?? 0} trades · net ${Number(s.net_r || 0) >= 0 ? '+' : ''}${Number(s.net_r || 0).toFixed(2)}R.`
    + (a.status !== 'RUNNING' ? '\n\nThis agent is PAUSED in Live Test: start it, or it opens no trades.' : '')
    + (((liveTestData && liveTestData.agents) || []).some(x => x.id !== a.id && x.trade_live && x.strategy_id === a.strategy_id && x.symbol === a.symbol) ? '\n\nAnother version of this agent already trades live on this pair: a signal opens only one live trade.' : '')
    + (real ? '\n\n⚠ This is a REAL account. Real money.' : '')
  : `Stop live trading for ${a.label || a.strategy_id} · ${a.symbol}?\n\nNo new live entries. An open live trade keeps copying the simulation until it closes.`;
 if (!confirm(msg)) { box.checked = !on; return; }
 box.disabled = true;
 try {
  const res = await fetch('api/agent-execution', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Dashboard-Request': 'controls' }, body: JSON.stringify({ agent_id: box.dataset.ltLive, on }) });
  if (!res.ok) throw Error(res.status === 404 ? 'restart the dashboard (v1.43 backend)' : res.status === 400 ? 'agent not allowed or unknown' : 'HTTP ' + res.status);
  await refreshLiveTest(true);
  if (typeof refresh === 'function') refresh();
 } catch (err) { box.checked = !on; box.disabled = false; const n = $('lt-note'); if (n) n.textContent = 'Trade live not changed: ' + err.message; }
});
for (const id of ['lt-filter-strategy', 'lt-filter-symbol', 'lt-filter-reason', 'lt-filter-status']) $(id).addEventListener('change', renderLiveTest);
for (const id of ['lt-agent-strategy', 'lt-agent-symbol', 'lt-agent-status', 'lt-agent-winrate']) $(id).addEventListener('change', () => { pagerState['lt-agents'] = 0; renderLiveTest(); });
for (const id of ['lt-agent-from', 'lt-agent-to']) $(id).addEventListener('change', () => { pagerState['lt-agents'] = 0; refreshLiveTest(true); });
for (const id of ['lt-history-from', 'lt-history-to']) $(id).addEventListener('change', () => { pagerState['lt-trades'] = 0; ltHistNote = 'Loading…'; $('lt-history-note').textContent = ltHistNote; refreshLtHistory(); });
$('lt-agent-q').addEventListener('input', () => { pagerState['lt-agents'] = 0; renderLiveTest(); });
$('lt-csv-filtered').addEventListener('click', () => ltCsvDownload(ltFiltered(), 'live_test_trades_filtered.csv'));
$('lt-csv-all').addEventListener('click', () => { if (demo) { ltCsvDownload(ltRows(), 'live_test_trades.csv'); return; } location.href = 'api/live-test.csv'; });
$('lt-start-all').addEventListener('click', () => ltBulk('start_all'));
$('lt-pause-all').addEventListener('click', () => ltBulk('pause_all'));
$('lt-signals-csv').addEventListener('click', () => { if (demo) return; location.href = 'api/live-test-signals.csv'; });

// ---- Signal Agent: graded feed of new Live Test setups (simulated; nothing is traded) ----
let signalData = null;
async function refreshSignalAgent() {
 try {
  if (demo) { signalData = { feed: [], by_grade: [] }; renderSignalAgent(); return; }
  const res = await fetch('api/signal-agent', { cache: 'no-store' });
  if (!res.ok) throw Error('HTTP ' + res.status);
  signalData = await res.json(); renderSignalAgent();
 } catch (e) { signalData = { error: e.message, feed: [], by_grade: [] }; renderSignalAgent(); }
 refreshCalibration();
}

// ---- Grade check: do the frozen grades predict how the simulated trades closed? (report only) ----
let calData = null;
async function refreshCalibration() {
 try {
  if (demo) { calData = { windows: {}, history: [] }; renderCalibration(); return; }
  const res = await fetch('api/signal-calibration', { cache: 'no-store' });
  if (!res.ok) throw Error(res.status === 404 ? 'restart the dashboard (v1.44 backend)' : 'HTTP ' + res.status);
  calData = await res.json(); renderCalibration();
 } catch (e) { calData = { error: e.message, windows: {}, history: [] }; renderCalibration(); }
}
const SC_REGIME = { CRISIS: 'Crisis', TRENDING: 'Trending', HIGH_VOL: 'High volatility', MEAN_REVERTING: 'Mean reverting', MIXED: 'Mixed', UNKNOWN: 'Not recorded (before regime labels)' };
const scR = v => v == null ? '—' : (v >= 0 ? '+' : '') + Number(v).toFixed(2) + 'R';
const scPct = v => v == null ? '—' : (100 * v).toFixed(0) + '%';
const scCls = v => v == null ? '' : v >= 0 ? 'buy' : 'sell';
function scGroupRows(list, nameOf) {
 return (list || []).map(g => `<tr><td>${esc(nameOf(g.name))}</td><td>${g.closed}</td><td>${scPct(g.win_rate)}</td><td class="${scCls(g.capped_avg_r)}" title="plain average ${scR(g.avg_r)}">${scR(g.capped_avg_r)}</td>`
  + ['A', 'B', 'C', 'X'].map(k => { const s = (g.grades || {})[k]; return s ? `<td class="${scCls(s.capped_avg_r)}" title="plain average ${scR(s.avg_r)}">${scR(s.capped_avg_r)}<small class="muted"> ·${s.closed}</small></td>` : '<td class="muted">—</td>'; }).join('') + '</tr>').join('')
  || '<tr><td colspan="8" class="empty">No closed trades in this period.</td></tr>';
}
function renderCalibration() {
 const d = calData; if (!d || !$('sc-grades')) return;
 if (d.error) { $('sc-summary').textContent = 'Grade check unavailable: ' + d.error; return; }
 const c = (d.windows || {})[$('sc-window').value];
 if (!c) { $('sc-summary').textContent = demo ? 'Sample view: no graded trades.' : 'No graded trades yet.'; setHTML('sc-grades', '<tr><td colspan="6" class="empty">No graded trades yet.</td></tr>'); return; }
 const o = c.order || {}, oCls = o.status === 'IN_ORDER' ? 'good' : o.status === 'OUT_OF_ORDER' ? 'bad' : 'warn';
 $('sc-summary').textContent = `${c.label}: ${c.closed} closed graded trades · ` + (o.status === 'IN_ORDER' ? 'grades in order' : o.status === 'OUT_OF_ORDER' ? 'grades out of order' : 'too few to judge');
 setHTML('sc-verdict', `${chip(o.status === 'IN_ORDER' ? 'IN ORDER' : o.status === 'OUT_OF_ORDER' ? 'OUT OF ORDER' : 'TOO FEW', oCls)} ${esc(o.text || '')}`);
 setHTML('sc-grades', c.by_grade.map(g => `<tr><td>${chip(g.grade + ' · ' + g.name, SA_CLS[g.grade])}</td><td>${g.closed}${g.closed && g.closed < d.min_grade ? ' <small class="muted">(too few)</small>' : ''}</td>`
  + `<td>${scPct(g.win_rate)}</td><td class="${scCls(g.capped_avg_r)}"><b>${scR(g.capped_avg_r)}</b></td><td class="${scCls(g.median_r)}">${scR(g.median_r)}</td>`
  + `<td class="${scCls(g.avg_r)}">${scR(g.avg_r)}</td>`
  + `<td class="small">${g.low == null ? '—' : scR(g.low) + ' to ' + scR(g.high)}</td><td class="${scCls(g.net_r)}">${g.closed ? scR(g.net_r) : '—'}</td>`
  + `<td>${g.outliers ? chip(g.outliers, 'warn') : '<span class="muted">0</span>'}</td></tr>`).join(''));
 const outl = c.outliers || [];
 $('sc-outliers-wrap').hidden = !outl.length;
 setHTML('sc-outliers', outl.map(x => `<tr><td>${esc(x.label)}</td><td><b>${esc(x.symbol)}</b></td><td>${x.count}</td>`
  + `<td class="${scCls(x.largest_r)}">${x.largest_r >= 0 ? '+' : ''}${Number(x.largest_r).toFixed(1)}R</td><td>${x.grades.map(k => chip(k, SA_CLS[k])).join(' ')}</td></tr>`).join(''));
 const b = c.brier || {};
 $('sc-brier').textContent = !b.scored ? 'Brier score: no trades with a track record of at least ' + d.min_record + ' trades yet.'
  : `Brier score ${b.brier.toFixed(3)} vs ${b.baseline.toFixed(3)} for always guessing the overall ${scPct(b.base_rate)} win rate (lower is better) · skill ${b.skill == null ? '—' : (b.skill >= 0 ? '+' : '') + b.skill.toFixed(2)}`
    + (b.scored < d.min_brier ? ` · only ${b.scored} scored trades, too few to judge.` : b.skill > 0 ? ' · the records add information.' : ' · the records predict no better than the average.')
    + ` Scored ${b.scored} trades whose agent had at least ${d.min_record} trades of record.`;
 setHTML('sc-suggest', (c.suggestions || []).map(s => `<p class="small">${chip('TEST IDEA', 'warn')} ${esc(s)}</p>`).join(''));
 setHTML('sc-reliability', (c.reliability || []).map(x => { const gap = x.actual - x.predicted;
  return `<tr><td>${(100 * x.low).toFixed(0)}–${(100 * x.high).toFixed(0)}%</td><td>${x.n}</td><td>${scPct(x.predicted)}</td><td>${scPct(x.actual)}</td>`
   + `<td class="${x.n >= 30 && Math.abs(gap) >= 0.15 ? 'sell' : ''}">${gap >= 0 ? '+' : ''}${(100 * gap).toFixed(0)} pts</td></tr>`; }).join('')
  || '<tr><td colspan="5" class="empty">No scored trades yet.</td></tr>');
 setHTML('sc-regimes', scGroupRows(c.by_regime, n => SC_REGIME[n] || n));
 setHTML('sc-strategies', scGroupRows(c.by_strategy, n => n));
 // older snapshots (before the capped average existed) fall back to the plain average
 const avg = (h, k) => { const g = ((h.all || {}).by_grade || []).find(x => x.grade === k); const v = g ? (g.capped_avg_r ?? g.avg_r) : null;
  return g ? `<td class="${scCls(v)}">${scR(v)}${g.capped_avg_r == null ? '<small class="muted"> plain</small>' : ''}</td>` : '<td>—</td>'; };
 setHTML('sc-history', (d.history || []).slice(0, 30).map(h => { const a = h.all || {}, bs = (a.brier || {}).skill;
  return `<tr><td>${esc(h.day)}</td><td>${a.closed ?? '—'}</td><td>${esc((a.order || '—').replace(/_/g, ' ').toLowerCase())}</td><td>${bs == null ? '—' : (bs >= 0 ? '+' : '') + bs.toFixed(2)}</td>`
   + ['A', 'B', 'C', 'X'].map(k => avg(h, k)).join('') + '</tr>'; }).join('')
  || '<tr><td colspan="8" class="empty">The first snapshot is saved by the bot today; one more each Malaysia day.</td></tr>');
}
$('sc-window').addEventListener('change', renderCalibration);
const SA_CLS = { A: 'good', B: 'warn', C: '', X: 'bad' };
// enough decimals for any instrument: FX 5, JPY / silver 3, gold / indices / crypto 2
const saPx = v => v == null ? '—' : fmt(v, Math.abs(v) < 20 ? 5 : Math.abs(v) < 1000 ? 3 : 2);
function renderSignalAgent() {
 const r = signalData; if (!r) return;
 if ($('sa-note')) $('sa-note').textContent = r.error ? ('Signal Agent unavailable: ' + r.error)
  : (r.backtested_agents ? `${r.backtested_agents} agents have a Quant Agent backtest`
     + (r.last_backtest_epoch ? ` (latest ${date(r.last_backtest_epoch, true)})` : '') + '. '
   : 'No Quant Agent backtest yet: grades use Live Test results only (run quant_agent.py --live). ')
   + 'Grades come from simulated records; only agents with Trade live ON place real orders.';
 setHTML('sa-grades', (r.by_grade || []).map(g => `<div><span class="stat-label">${chip(g.grade + ' · ' + g.name, SA_CLS[g.grade])}</span>`
  + `<strong>${g.signals}</strong><small class="muted"> setups · ${g.closed} closed`
  + (g.avg_r == null ? '' : ` · ${g.avg_r >= 0 ? '+' : ''}${g.avg_r}R avg · ${(100 * g.win_rate).toFixed(0)}% win`) + `</small></div>`).join(''));
 const want = $('sa-filter-grade').value;
 const rows = (r.feed || []).filter(f => want === 'ALL' || f.grade === want);
 paginate('sa-feed', 'sa-feed-pager', rows, f => {
  const buy = f.side === 'BUY', o = f.outcome || {}, rr = o.r;
  const out = o.status === 'CLOSED' ? `${esc(o.exit_reason || 'Closed')} · ${rr == null ? '—' : fmt(rr, 2) + 'R'}`
   : o.status === 'OPEN' ? `Open · ${rr == null ? '—' : fmt(rr, 2) + 'R'}` : '—';
  const [day, time] = ltMt5(f.entry_time).split(' ');
  return `<tr><td style="white-space:nowrap">${esc(time || '—')}<small class="muted" style="display:block">${esc(day)}</small></td><td>${chip(f.grade, SA_CLS[f.grade])}</td><td>${esc(f.label || f.strategy_id)}</td>`
   + `<td><b>${esc(f.symbol)}</b></td><td class="${buy ? 'buy' : 'sell'}">${esc(f.side)}</td>`
   + `<td>${saPx(f.entry_price)}</td><td>${saPx(f.initial_sl)}</td><td>${saPx(f.initial_tp)}</td>`
   + `<td class="small">${esc(f.reason || '')}</td><td class="${rr == null ? '' : rr >= 0 ? 'buy' : 'sell'}" style="white-space:nowrap">${out}</td></tr>`;
 }, { pageSize: 10, colspan: 10, empty: 'No graded setups match this filter yet.' });
}
$('sa-filter-grade').addEventListener('change', renderSignalAgent);
