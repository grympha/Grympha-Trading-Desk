// Grympha Trading Desk dashboard · js/botdesk.js
// Bot Desk tab: a 3D room where each desk bot works from live desk data (/api/bot-desk). View only.
// three.js (js/three-r128.js) loads the first time the tab opens, so other pages never pay for it.
'use strict';
let bdData = null, bdBusy = false, bdLast = 0, bdThree = null, bdScene = null, bdSel = null;
// Roster (cards and the day strip) is the default view; Office is the 3D room, loaded the first time it opens.
let bdView = 'roster'; try { if (localStorage.getItem('gtd.bdView') === 'office') bdView = 'office'; } catch {}
const BD_REDUCED = matchMedia('(prefers-reduced-motion: reduce)').matches;
const BD_TICKET_PATH = ['scanner', 'grader', 'gate', 'risk', 'trader'];
const bdR = v => `${v >= 0 ? '+' : ''}${v}R`;

async function refreshBotDesk() {
 if (bdBusy || Date.now() - bdLast < 15000) return;
 bdBusy = true; bdLast = Date.now();
 try {
  const res = await fetch('api/bot-desk', { cache: 'no-store' });
  if (!res.ok) throw Error(res.status === 403 ? 'Not on this licence' : 'HTTP ' + res.status);
  const fresh = await res.json(), firstLog = bdData && bdData.log[0] && bdData.log[0].t;
  bdData = fresh; renderBotDeskSide();
  if (bdView === 'office') {
   await bdOpenOffice();
   if (firstLog) bdOnEvents(bdData.log.filter(e => e.t > firstLog));   // only real new steps move the room
  }
  $('bd-msg').hidden = true;
 } catch (e) { for (const id of ['bd-msg', 'bd-alerts']) { $(id).hidden = false; $(id).textContent = 'Bot Desk unavailable: ' + e.message; } bdLast = 0; }
 finally { bdBusy = false; }
}

async function bdOpenOffice() {
 await bdEnsureScene();
 bdApplyStates();
 const day = new Date((bdData.server_epoch + (bdData.mt5_offset || 0) * 3600) * 1000).toISOString().slice(0, 10);
 let seen = ''; try { seen = localStorage.getItem('gtd.bdRound') || ''; } catch {}
 if (seen !== day) { try { localStorage.setItem('gtd.bdRound', day); } catch {} bdPlayRound(); }   // the morning round, once a day
}
function bdSetView(v) {
 bdView = v; try { localStorage.setItem('gtd.bdView', v); } catch {}
 $('bd-roster').hidden = v !== 'roster'; $('bd-office').hidden = v !== 'office';
 for (const b of document.querySelectorAll('[data-bd-view]')) b.setAttribute('aria-pressed', String(b.dataset.bdView === v));
 if (v === 'office' && bdData) bdOpenOffice().catch(e => { $('bd-msg').hidden = false; $('bd-msg').textContent = 'Office unavailable: ' + e.message; });
}
document.addEventListener('click', e => { const b = e.target.closest('[data-bd-view]'); if (b) bdSetView(b.dataset.bdView); });
bdSetView(bdView);

// ---- what each bot is doing, from the summary ----
function bdBots() {
 const d = bdData || {}, now = d.server_epoch || Date.now() / 1000, work = d.work_seconds || 7200, last = d.last_action || {};
 const ago = e => { if (!e) return '—'; const m = Math.max(0, Math.round((now - e) / 60)); return m < 60 ? m + ' min' : m < 2880 ? Math.round(m / 60) + ' h' : Math.round(m / 1440) + ' days'; }, recent = who => last[who] && now - last[who] < work;
 const sc = d.scanner, gr = d.grader, gt = d.gate, so = d.scout, qu = d.quant, rv = d.review, od = d.orders, rk = d.risk || {};
 const lastTrade = (d.log || []).find(l => l.who === 'trader'), lastGrade = (gr && gr.feed || [])[0], best = sc && sc.top && sc.top[0];
 const bots = [
  { id: 'scout', name: 'Scout', role: 'reads the market', color: 0x6c94ce,
   state: !so ? 'idle' : so.ok && !/disconnect/i.test(so.note) ? 'working' : 'alert',
   fact: !so ? 'No report' : `Report ${ago(so.at)} ago${so.note ? '. ' + so.note : ''}`,
   say: so && /disconnect/i.test(so.note) ? 'MT5 is down, no calendar' : 'Market report is fresh' },
  { id: 'scanner', name: 'Scanner', role: 'Live Test agents', color: 0x5ee0be,
   state: !sc ? 'idle' : sc.feed ? 'working' : 'alert',
   fact: !sc ? 'No data' : `${sc.running} agents running${sc.feed ? '' : ', no price feed'}. Best: ${best ? `${best.label} ${best.symbol} ${bdR(best.net_r)}` : 'none yet'}`,
   say: best ? `Best now: ${best.symbol} ${bdR(best.net_r)}` : 'Still testing' },
  { id: 'grader', name: 'Grader', role: 'grades each setup', color: 0xb58be0,
   state: recent('grader') ? 'working' : 'idle',
   fact: !gr ? 'No data' : `Last grade ${ago(last.grader)} ago. A ${gr.grades.A || 0}, B ${gr.grades.B || 0}, C ${gr.grades.C || 0}, X ${gr.grades.X || 0}`,
   say: lastGrade ? `${lastGrade.symbol} ${lastGrade.side}: grade ${lastGrade.grade}` : 'No new setups' },
  { id: 'gate', name: 'Gatekeeper', role: 'can say no', color: 0xccae76, standing: true,
   state: gt ? 'working' : 'idle',
   fact: !gt ? 'No data' : `${gt.mode === 'shadow' ? 'Advising only' : 'Blocking'}: ${gt.allowed} allowed, ${gt.proposed} would block`,
   say: gt ? `${gt.proposed} pairs I would block` : 'Gate is quiet' },
  { id: 'trader', name: 'Trader', role: 'sends real orders', color: 0xe9bc75,
   state: od && od.open ? 'working' : recent('trader') ? 'working' : 'idle',
   fact: `${od ? od.open : 0} open. ${lastTrade ? 'Last: ' + lastTrade.text : 'No orders yet'}`,
   say: `${od ? od.open : 0} trade${od && od.open === 1 ? '' : 's'} open` },
  { id: 'risk', name: 'Risk', role: 'limits and news', color: 0xf28c99,
   state: 'working',
   fact: `Max ${rk.max_positions ?? '—'} trades. News pause ${rk.news_on ? (rk.news_minutes || 30) + ' min' : 'off'}. Risk sizing ${rk.risk_on ? 'on' : 'off'}`,
   say: `Cap ${rk.max_positions ?? '—'} trades, news pause ${rk.news_on ? 'on' : 'off'}` },
  { id: 'reviewer', name: 'Reviewer', role: 'asks why a trade lost', color: 0x9fb7ae,
   state: rv && rv.total ? 'working' : 'idle',
   fact: !rv ? 'No data' : rv.total ? `${rv.total} trades reviewed` : 'Waiting for closed trades to review',
   say: rv && rv.total ? `${rv.total} trades reviewed` : 'Nothing to review yet' },
  { id: 'quant', name: 'Quant', role: 'backtests in the back room', color: 0x7fd0e8, standing: true,
   state: qu && now - qu.at < 6 * 3600 ? 'working' : 'idle',
   fact: !qu ? 'No data' : `Last run ${ago(qu.at)} ago: ${qu.edge} with an edge, ${qu.losing} losing`,
   say: qu ? `${qu.edge} agents show an edge` : 'No backtest yet' },
 ];
 // The server decides each state (bot_desk._states): working = acted in the last 30 min, alert = needs you.
 for (const b of bots) {
  const s = (d.states || {})[b.id]; if (!s) continue;
  b.state = s.state;
  if (s.state === 'alert' && s.why) { b.say = s.why; b.fact = s.why + '. ' + b.fact; }
 }
 return bots;
}

function renderBotDeskSide() {
 const bots = bdBots(), names = Object.fromEntries(bots.map(b => [b.id, b.name]));
 setHTML('bd-cards', bots.map(b => `<button type="button" class="bd-card" data-bd="${b.id}" aria-pressed="${bdSel === b.id}">`
  + `<span class="bd-state ${b.state}">${b.state}</span><b>${esc(b.name)}</b> <span class="muted small">${esc(b.role)}</span>`
  + `<span class="bd-fact">${esc(b.fact)}</span></button>`).join(''));
 // MT5 server time; a day line when the date changes; the Grader is capped so trades stay visible
 const off = timeMode === 'LOCAL' ? -new Date().getTimezoneOffset() * 60 : (bdData.mt5_offset ?? data?.meta?.tick_offset ?? 2) * 3600, mt = e => new Date((e + off) * 1000).toISOString(), t = e => mt(e).slice(11, 16);
 let graded = 0, day = '';
 const log = (bdData.log || []).filter(l => bdSel === 'grader' || l.who !== 'grader' || graded++ < 5);
 setHTML('bd-log', log.map(l => { const d = mt(l.t).slice(0, 10), head = d !== day ? `<li class="bd-day">${new Date(d + 'T00:00:00Z').toLocaleDateString('en-GB', { timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short' })}</li>` : ''; day = d;
  return head + `<li data-who="${l.who}" class="${bdSel && l.who !== bdSel ? 'dim' : ''}">`
  + `<time>${t(l.t)}</time><span class="bd-who">${esc(names[l.who] || l.who)}</span><span>${esc(l.text)}</span></li>`; }).join('') || '<li>No steps yet.</li>');
 $('bd-updated').textContent = 'Updated ' + t(bdData.server_epoch) + ' ' + tzTag();
 // the clicked bot: what it is doing, its last 10 steps and the tab with the full story
 const sel = bots.find(b => b.id === bdSel), det = $('bd-detail');
 det.hidden = !sel;
 if (sel) {
  const [tab, tabName] = BD_TABS[sel.id] || [], steps = ((bdData.history || {})[sel.id] || []);
  det.innerHTML = `<div class="bd-detail-head"><h3>${esc(sel.name)} <span class="bd-state ${sel.state}">${sel.state}</span></h3>`
   + (tab ? `<a href="#${tab}" class="small">Open ${esc(tabName)}</a>` : '') + `</div><p class="small">${esc(sel.fact)}</p>`
   + (steps.length ? `<ol>${steps.map(l => `<li><time>${t(l.t)}</time><span>${esc(l.text)}</span></li>`).join('')}</ol>`
     : `<p class="small muted">No steps logged here. ${tab ? 'The full story is in ' + esc(tabName) + '.' : ''}</p>`);
 }
 setHTML('bd-recap', bdRecapLines().map(r => `<li><b>${esc(r.name)}</b>${esc(r.line)}</li>`).join(''));
 bdRenderTop(bots); bdRenderRoster(bots);
}
// Shared top (both views): today's real trades and anything that needs you.
function bdRenderTop(bots) {
 const td = bdData.today || {}, cls = v => v >= 0 ? 'up' : 'down', closed = td.closed || 0;
 setHTML('bd-today', [
  ['Today', closed ? `${td.net_usd >= 0 ? '+' : ''}${Number(td.net_usd).toFixed(2)} USD` : '—', closed ? cls(td.net_usd) : ''],
  ['In R', closed ? bdR(Number(td.net_r).toFixed(2)) : '—', closed ? cls(td.net_r) : ''],
  ['Won / lost', closed ? `${td.wins} / ${td.losses}` : '—', ''],
  ['Open now', td.open ? `${td.open} · ${Number(td.open_risk_usd).toFixed(2)} USD at risk` : '0', ''],
 ].map(([k, v, c]) => `<div><small>${k}</small><b class="${c}">${esc(v)}</b></div>`).join(''));
 const alerts = bots.filter(b => b.state === 'alert').map(b => `${b.name}: ${((bdData.states || {})[b.id] || {}).why || b.say}`);
 $('bd-alerts').hidden = !alerts.length; $('bd-alerts').textContent = alerts.length ? 'Needs you · ' + alerts.join(' · ') : '';
}
const bdHex = n => '#' + n.toString(16).padStart(6, '0');
// Roster: each bot as a card with its hours busy today; the day as one strip of wins, losses and A grades.
function bdRenderRoster(bots) {
 const act = bdData.activity || {}, off = (bdData.mt5_offset || 0) * 3600, nowH = ((bdData.server_epoch + off) % 86400) / 3600;
 setHTML('bd-crew', bots.map(b => {
  const hours = act[b.id], fact = (bdData.recap || {})[b.id] || b.fact;
  const bars = hours ? `<div class="bd-hours" aria-label="Hours busy today">${hours.map((on, h) => `<i class="${on ? 'on' : h > nowH ? 'later' : ''}"></i>`).join('')}</div>`
   : `<p class="bd-nohours">${b.id === 'scanner' || b.id === 'scout' ? 'Works every cycle' : 'No hourly record'}</p>`;
  return `<button type="button" class="bd-mate ${b.state}" data-bd="${b.id}" aria-pressed="${bdSel === b.id}">`
   + `<span class="bd-mate-head"><span class="bd-face" style="background:${bdHex(b.color)}">${esc(b.name.slice(0, 2))}</span>`
   + `<span><b>${esc(b.name)}</b><small>${esc(b.role)}</small></span><span class="bd-state ${b.state}">${b.state}</span></span>`
   + `<p>${esc(fact)}</p>${bars}</button>`;
 }).join(''));
 const label = { win: 'Trade won', loss: 'Trade lost', a: 'Grade A' };
 setHTML('bd-day', (bdData.day || []).map(e => `<i class="${e.kind}" style="left:${(e.h / 24 * 100).toFixed(2)}%" title="${label[e.kind]} ${String(Math.floor(e.h)).padStart(2, '0')}:${String(Math.round(e.h % 1 * 60) % 60).padStart(2, '0')} MT5"></i>`).join('')
  + `<span class="now" style="left:${(nowH / 24 * 100).toFixed(2)}%" title="Now"></span>`);
}
// Where each bot's full story lives (the page tabs).
const BD_TABS = { scout: ['scout', 'Market Scout'], scanner: ['livetest', 'Live Test'], grader: ['livetest', 'Live Test'],
 gate: ['monitor', 'System Health'], trader: ['ledger', 'Execution Ledger'], risk: ['settings', 'Settings'],
 reviewer: ['review', 'Trade Review'], quant: ['quant', 'Quant Agent'] };
// One line per bot since 00:00 MT5: the server's counts where it has events, the bot's own status otherwise.
function bdRecapLines() {
 const recap = (bdData && bdData.recap) || {};
 return bdBots().map(b => ({ id: b.id, name: b.name, line: recap[b.id] || b.fact }));
}
function bdPlayRound() {
 if (!bdScene || BD_REDUCED) return;
 bdScene.tour = bdRecapLines().map(r => ({ id: r.id, line: r.line }));
 const L = bdScene.lead; L.path = []; L.onArrive = null; L.talk = null; L.wait = 0;
}
$('bd-round').addEventListener('click', bdPlayRound);

function bdSelect(id) {
 bdSel = bdSel === id ? null : id;
 renderBotDeskSide();
 if (bdScene) { for (const b of bdScene.bots) b.ring.visible = b.id === bdSel; if (BD_REDUCED) bdFrame(performance.now(), true); }
}
document.addEventListener('keydown', e => { if (e.key === 'Escape' && bdSel && bdView === 'office' && !$('panel-botdesk').hidden) bdSelect(bdSel); });
document.addEventListener('click', e => { const c = e.target.closest('[data-bd]'); if (c) bdSelect(c.dataset.bd); });

// ---- three.js ----
function bdLoadThree() {
 if (window.THREE) return Promise.resolve();
 return bdThree || (bdThree = new Promise((ok, fail) => {
  const s = document.createElement('script'); s.src = 'js/three-r128.js'; s.onload = ok; s.onerror = () => fail(Error('3D library failed to load'));
  document.head.appendChild(s);
 }));
}

function bdTexture(w, h, draw) {
 const c = document.createElement('canvas'); c.width = w; c.height = h;
 const tex = new THREE.CanvasTexture(c);
 return { c, g: c.getContext('2d'), tex, draw };
}

function bdLabel(text) {
 const t = bdTexture(256, 64), s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t.tex, depthWrite: false })); s.scale.set(1.3, .32, 1);
 bdSetLabel(s, text); return s;
}

function bdSetLabel(s, text, color = '#e8f5f2') {
 const g = s.material.map.image.getContext('2d'); g.clearRect(0, 0, 256, 64); g.font = '600 28px Segoe UI, sans-serif'; g.textAlign = 'center';
 const w = Math.min(252, g.measureText(text).width + 32); g.fillStyle = 'rgba(6,17,14,.8)'; g.fillRect(128 - w / 2, 8, w, 44); g.fillStyle = color; g.fillText(text, 128, 40);
 s.material.map.needsUpdate = true;
}

// Each bot's own monitor shows its real numbers from the desk summary (readable when you zoom in).
const bdTxt = (g, text, x, y, size, color, weight = 400) => { g.font = `${weight} ${size}px Segoe UI, sans-serif`; g.fillStyle = color; g.fillText(String(text), x, y); };
const bdScreenBase = (g, w, h, title) => { g.fillStyle = '#061a15'; g.fillRect(0, 0, w, h); bdTxt(g, title, 10, 22, 15, '#ccae76', 600); };
const BD_SCREENS = {
 scout: (g, w, h, t) => { const d = bdData || {}, so = d.scout || {}, now = d.server_epoch || Date.now() / 1000, m = so.at ? Math.round((now - so.at) / 60) : null;
  bdScreenBase(g, w, h, 'Market report');
  bdTxt(g, m == null ? 'none yet' : m < 60 ? `${m} min old` : `${Math.round(m / 60)} h old`, 10, 62, 28, m != null && m <= 120 ? '#e8f5f2' : '#e9bc75', 600);
  bdTxt(g, so.note ? so.note.slice(0, 28) : 'Calendar OK', 10, 96, 15, so.note ? '#e9bc75' : '#b9d4cc');
  bdTxt(g, `News pause ${(d.risk || {}).news_on ? 'on' : 'off'}`, 10, 124, 15, '#b9d4cc');
  g.fillStyle = '#6c94ce'; g.fillRect(10, 140, (w - 20) * ((t * .15) % 1), 4); },
 scanner: (g, w, h) => { const sc = (bdData || {}).scanner || {}, best = (sc.top || [])[0];
  bdScreenBase(g, w, h, 'Live Test');
  bdTxt(g, `${sc.running ?? '—'} agents`, 10, 60, 28, '#e8f5f2', 600);
  bdTxt(g, `${sc.feed ?? 0} on a live feed`, 10, 88, 15, sc.feed ? '#b9d4cc' : '#e9bc75');
  if (best) { bdTxt(g, `Best ${best.symbol} ${bdR(best.net_r)}`, 10, 118, 17, '#5ee0be', 600); bdTxt(g, best.label.slice(0, 30), 10, 142, 13, '#89ada4'); } },
 grader: (g, w, h) => { const feed = (((bdData || {}).grader || {}).feed || []).slice(0, 4), col = { A: '#5ee0be', B: '#9fdcc9', C: '#e9bc75', X: '#f28c99' };
  bdScreenBase(g, w, h, 'Latest grades');
  if (!feed.length) bdTxt(g, 'No setups yet', 10, 70, 18, '#89ada4');
  feed.forEach((f, i) => { const y = 52 + i * 28; bdTxt(g, f.grade, 10, y, 24, col[f.grade] || '#e8f5f2', 600); bdTxt(g, `${f.symbol} ${f.side}`, 42, y, 17, '#e8f5f2'); }); },
 trader: (g, w, h) => { const d = bdData || {}, td = d.today || {}, closes = (d.day || []).filter(e => e.usd != null);
  bdScreenBase(g, w, h, 'Today');
  const net = Number(td.net_usd || 0); bdTxt(g, td.closed ? `${net >= 0 ? '+' : ''}${net.toFixed(2)} USD` : 'No trades yet', 10, 54, td.closed ? 26 : 18, net >= 0 ? '#5ee0be' : '#f28c99', 600);
  bdTxt(g, `${td.closed || 0} closed · ${td.open || 0} open`, 10, 76, 14, '#b9d4cc');
  if (closes.length) { let run = 0; const pts = [[0, 0], ...closes.map(e => [e.h, run += e.usd])], lo = Math.min(...pts.map(p => p[1])), hi = Math.max(...pts.map(p => p[1])), span = hi - lo || 1;
   const X = hh => 10 + hh / 24 * (w - 20), Y = v => 150 - (v - lo) / span * 60;
   g.strokeStyle = '#24443b'; g.beginPath(); g.moveTo(10, Y(0)); g.lineTo(w - 10, Y(0)); g.stroke();
   g.strokeStyle = net >= 0 ? '#5ee0be' : '#f28c99'; g.lineWidth = 2; g.beginPath(); pts.forEach(([hh, v], i) => i ? g.lineTo(X(hh), Y(v)) : g.moveTo(X(hh), Y(v))); g.stroke(); g.lineWidth = 1; } },
 risk: (g, w, h) => { const d = bdData || {}, rk = d.risk || {}, open = (d.orders || {}).open || 0, cap = rk.max_positions || 0;
  bdScreenBase(g, w, h, 'Trade slots');
  bdTxt(g, `${open} / ${cap || '—'}`, 10, 58, 28, cap && open >= cap ? '#e9bc75' : '#e8f5f2', 600);
  g.fillStyle = '#1d3c34'; g.fillRect(10, 70, w - 20, 12); g.fillStyle = cap && open >= cap ? '#e9bc75' : '#5ee0be'; g.fillRect(10, 70, cap ? (w - 20) * Math.min(1, open / cap) : 0, 12);
  bdTxt(g, `News pause ${rk.news_on ? (rk.news_minutes || 30) + ' min' : 'off'}`, 10, 108, 15, '#b9d4cc');
  bdTxt(g, `Risk sizing ${rk.risk_on ? 'on' : 'off'}`, 10, 132, 15, '#b9d4cc'); },
 reviewer: (g, w, h) => { const rv = (bdData || {}).review || {};
  bdScreenBase(g, w, h, 'Trade Review');
  bdTxt(g, `${rv.total || 0}`, 10, 64, 32, '#e8f5f2', 600); bdTxt(g, 'losing trades explained', 10, 90, 15, '#b9d4cc');
  bdTxt(g, rv.status ? String(rv.status).toLowerCase().replace(/_/g, ' ').slice(0, 26) : '', 10, 122, 14, '#89ada4'); },
};


// ---- office pieces ----
const BD_COL = { working: 0x5ee0be, idle: 0x3a5d54, alert: 0xe9bc75 };
const BD_AISLE_Z = -.75, BD_LEFT_X = -7.4, BD_RIGHT_X = 5.8;

function bdCandles(g, w, h, series, title, accent) {
 g.fillStyle = '#05120f'; g.fillRect(0, 0, w, h);
 if (!series || !series.bars || !series.bars.length) { g.fillStyle = '#89ada4'; g.font = `${h / 9 | 0}px Segoe UI`; g.fillText('Waiting for prices', 16, h / 2); return; }
 const bars = series.bars, lo = Math.min(...bars.map(b => b[2])), hi = Math.max(...bars.map(b => b[1])), pad = h * .2, top = h * .18;
 const y = v => top + (hi - v) / (hi - lo || 1) * (h - top - pad), bw = (w - 20) / bars.length;
 g.strokeStyle = '#123129'; g.lineWidth = 1; for (let i = 1; i < 4; i++) { g.beginPath(); g.moveTo(0, top + i * (h - top - pad) / 4); g.lineTo(w, top + i * (h - top - pad) / 4); g.stroke(); }
 bars.forEach((b, i) => { const up = b[3] >= b[0], x = 10 + i * bw; g.strokeStyle = g.fillStyle = up ? '#5ee0be' : '#f28c99';
  g.beginPath(); g.moveTo(x + bw / 2, y(b[1])); g.lineTo(x + bw / 2, y(b[2])); g.stroke();
  g.fillRect(x + bw * .15, Math.min(y(b[0]), y(b[3])), bw * .7, Math.max(1, Math.abs(y(b[0]) - y(b[3])))); });
 const last = bars[bars.length - 1][3], dg = last > 100 ? 2 : last > 10 ? 3 : 5;
 g.fillStyle = accent || '#ccae76'; g.font = `600 ${h / 8 | 0}px Segoe UI`; g.fillText(title || series.symbol, 12, h / 8 + 6);
 g.fillStyle = '#e8f5f2'; g.textAlign = 'right'; g.fillText(last.toFixed(dg), w - 12, h / 8 + 6); g.textAlign = 'left';
 if (series.end) { g.fillStyle = '#89ada4'; g.font = `${h / 13 | 0}px Segoe UI`; g.fillText(`${series.tf} · ${clockTime(series.end).slice(0, 11)}`, 12, h - 10); }
}

function bdLeaders(g, w, h) {
 const top = ((bdData || {}).scanner || {}).top || [];
 g.fillStyle = '#05120f'; g.fillRect(0, 0, w, h); g.fillStyle = '#ccae76'; g.font = '600 34px Segoe UI'; g.fillText('Live Test leaders', 24, 50);
 g.font = '20px Segoe UI'; g.fillStyle = '#89ada4'; g.fillText('Net R, each trade capped at ±5R, at least 5 closed trades', 24, 80);
 const max = Math.max(1, ...top.map(t => Math.abs(t.net_r)));
 top.forEach((t, i) => { const y = 124 + i * 62;
  g.fillStyle = '#e8f5f2'; g.font = '600 22px Segoe UI'; g.fillText(`${i + 1}. ${t.symbol}`, 24, y);
  g.fillStyle = '#b9d4cc'; g.font = '18px Segoe UI'; g.fillText(t.label.slice(0, 34), 24, y + 24);
  g.fillStyle = t.net_r >= 0 ? '#5ee0be' : '#f28c99'; g.fillRect(330, y - 18, 140 * Math.abs(t.net_r) / max, 18);
  g.font = '600 22px Segoe UI'; g.fillText(bdR(t.net_r), 330, y + 26); g.fillStyle = '#89ada4'; g.font = '18px Segoe UI'; g.fillText(`${t.trades} trades, ${t.win}% win`, 410, y + 26); });
 if (!top.length) { g.fillStyle = '#89ada4'; g.fillText('No agent with 5 closed trades yet', 24, 140); }
}

// Today's real trades on the TV wall (since 00:00 MT5): net, R, wins, best/worst, what is open now.
function bdToday(g, w, h) {
 const t = (bdData || {}).today, usd = v => `${v >= 0 ? '+' : ''}${Number(v).toFixed(2)} USD`;
 g.fillStyle = '#05120f'; g.fillRect(0, 0, w, h); g.fillStyle = '#ccae76'; g.font = '600 30px Segoe UI'; g.fillText('Today', 16, 38);
 g.fillStyle = '#89ada4'; g.font = '18px Segoe UI'; g.fillText('real trades since 00:00 MT5', 108, 38);
 if (!t) { g.fillText('No data', 16, 90); return; }
 g.font = '600 44px Segoe UI'; g.fillStyle = t.net_usd >= 0 ? '#5ee0be' : '#f28c99'; g.fillText(t.closed ? usd(t.net_usd) : '—', 16, 98);
 g.font = '20px Segoe UI'; g.fillStyle = '#e8f5f2';
 g.fillText(t.closed ? `${bdR(t.net_r)} · ${t.closed} closed · ${t.wins} won, ${t.losses} lost` : 'No trades closed yet', 16, 134);
 g.fillStyle = '#b9d4cc'; g.font = '18px Segoe UI';
 if (t.best) g.fillText(`Best: ${t.best.name.slice(0, 30)} ${usd(t.best.usd)}`, 16, 172);
 if (t.worst && t.closed > 1) g.fillText(`Worst: ${t.worst.name.slice(0, 29)} ${usd(t.worst.usd)}`, 16, 200);
 g.fillStyle = '#e9bc75'; g.font = '600 20px Segoe UI';
 g.fillText(t.open ? `${t.open} open · ${t.open_risk_usd.toFixed(2)} USD at risk · ${usd(t.floating_usd)} now` : 'Nothing open now', 16, 262);
}

function bdBubble() {
 const t = bdTexture(512, 128), s = new THREE.Sprite(new THREE.SpriteMaterial({ map: t.tex, depthWrite: false, depthTest: false }));
 s.scale.set(2.4, .6, 1); s.visible = false; s.renderOrder = 10; s.userData.t = t;
 s.userData.say = text => { const g = t.g; g.clearRect(0, 0, 512, 128); g.fillStyle = 'rgba(232,245,242,.95)';
  g.beginPath(); g.moveTo(20, 8); g.lineTo(492, 8); g.quadraticCurveTo(504, 8, 504, 20); g.lineTo(504, 88); g.quadraticCurveTo(504, 100, 492, 100);
  g.lineTo(80, 100); g.lineTo(56, 124); g.lineTo(60, 100); g.lineTo(20, 100); g.quadraticCurveTo(8, 100, 8, 88); g.lineTo(8, 20); g.quadraticCurveTo(8, 8, 20, 8); g.fill();
  g.fillStyle = '#04251e';
  if (text.length <= 26) { g.font = '600 34px Segoe UI'; g.fillText(text, 26, 66); }
  else {   // two lines for the longer morning-round lines
   g.font = '600 24px Segoe UI'; const cut = text.lastIndexOf(' ', 36) > 12 ? text.lastIndexOf(' ', 36) : 36;
   g.fillText(text.slice(0, cut), 24, 46); g.fillText(text.slice(cut).trim().slice(0, 36), 24, 80);
  }
  t.tex.needsUpdate = true; s.visible = true; };
 return s;
}

function bdBuildBot(b) {
 const S = (c, o = {}) => new THREE.MeshStandardMaterial(Object.assign({ color: c, roughness: .4, metalness: .35 }, o));
 const body = S(b.color), dark = S(0x0e1a17, { roughness: .2, metalness: .6 }), joint = S(0x2c4a42);
 const glow = new THREE.MeshStandardMaterial({ color: 0x5ee0be, emissive: 0x5ee0be, emissiveIntensity: 1.4 });
 const root = new THREE.Group(), lift = b.standing ? .45 : 0;
 const m = (geo, mat, x, y, z, parent = root) => { const o = new THREE.Mesh(geo, mat); o.position.set(x, y, z); o.castShadow = true; parent.add(o); return o; };
 const torso = new THREE.Group(); torso.position.y = .95 + lift; root.add(torso);
 m(new THREE.CylinderGeometry(.3, .26, .5, 20), body, 0, 0, 0, torso);
 m(new THREE.SphereGeometry(.3, 20, 12, 0, Math.PI * 2, 0, Math.PI / 2), body, 0, .25, 0, torso);
 m(new THREE.SphereGeometry(.26, 20, 12, 0, Math.PI * 2, Math.PI / 2, Math.PI / 2), joint, 0, -.25, 0, torso);
 m(new THREE.BoxGeometry(.32, .16, .02), dark, 0, .05, .29, torso);   // chest panel
 const strip = m(new THREE.BoxGeometry(.06, .3, .02), glow.clone(), 0, .02, -.29, torso);
 const head = new THREE.Group(); head.position.y = .62; torso.add(head);
 m(new THREE.CylinderGeometry(.06, .08, .12, 10), joint, 0, -.1, 0, head);
 const skull = m(new THREE.SphereGeometry(.27, 24, 16), body, 0, .14, 0, head); skull.scale.set(1.05, .85, .95);
 m(new THREE.BoxGeometry(.4, .14, .08), dark, 0, .15, .21, head);
 const eyes = glow.clone(); for (const x of [-.09, .09]) m(new THREE.SphereGeometry(.035, 10, 8), eyes, x, .15, .255, head);
 m(new THREE.CylinderGeometry(.012, .012, .2, 6), joint, 0, .42, 0, head);
 const tip = m(new THREE.SphereGeometry(.04, 10, 8), glow.clone(), 0, .53, 0, head);
 const arms = [];
 for (const side of [-1, 1]) {
  const sh = new THREE.Group(); sh.position.set(side * .36, .16, 0); torso.add(sh);
  m(new THREE.SphereGeometry(.08, 12, 10), joint, 0, 0, 0, sh);
  m(new THREE.CylinderGeometry(.05, .05, .3, 10), body, 0, -.15, 0, sh);
  const el = new THREE.Group(); el.position.y = -.3; sh.add(el);
  m(new THREE.SphereGeometry(.06, 10, 8), joint, 0, 0, 0, el);
  const fa = m(new THREE.CylinderGeometry(.045, .04, .28, 10), body, 0, 0, .14, el); fa.rotation.x = Math.PI / 2;
  const hand = m(new THREE.SphereGeometry(.055, 10, 8), dark, 0, 0, .3, el);
  sh.rotation.x = b.standing ? .2 : -.5; arms.push({ sh, el, side, hand });
 }
 const legs = [];
 for (const side of [-1, 1]) {
  if (b.standing) {
   const hip = new THREE.Group(); hip.position.set(side * .13, .9, 0); root.add(hip);
   m(new THREE.CylinderGeometry(.07, .055, .85, 10), joint, 0, -.42, 0, hip); m(new THREE.BoxGeometry(.14, .07, .24), dark, 0, -.86, .05, hip);
   legs.push(hip);
  } else { const leg = m(new THREE.CylinderGeometry(.06, .05, .5, 10), joint, side * .13, .5, .18); leg.rotation.x = Math.PI / 2.4; }
 }
 if (!b.standing) {
  const chair = new THREE.Group(); root.add(chair);
  m(new THREE.BoxGeometry(.62, .08, .58), dark, 0, .62, 0, chair); m(new THREE.BoxGeometry(.62, .66, .07), dark, 0, .98, -.31, chair);
  m(new THREE.CylinderGeometry(.04, .04, .55, 8), joint, 0, .33, 0, chair); m(new THREE.CylinderGeometry(.3, .3, .04, 5), joint, 0, .05, 0, chair);
 }
 const ring = new THREE.Mesh(new THREE.RingGeometry(.55, .62, 40), new THREE.MeshBasicMaterial({ color: 0xccae76, side: THREE.DoubleSide }));
 ring.rotation.x = -Math.PI / 2; ring.position.y = .02; ring.visible = false; root.add(ring);
 const label = bdLabel(b.name); label.position.y = 2.15 + lift; root.add(label);
 const bubble = bdBubble(); bubble.position.set(.9, 2.65 + lift, 0); root.add(bubble);
 root.traverse(o => { o.userData.bd = b.id; });
 return { root, torso, head, arms, legs, eyes, tip, strip, ring, bubble, phase: Math.random() * 6, id: b.id, standing: !!b.standing };
}

function bdDesk(scene, b, x, z, charts, k) {
 const wood = new THREE.MeshStandardMaterial({ color: 0x3b2f24, roughness: .55 }), frame = new THREE.MeshStandardMaterial({ color: 0x0b1512, roughness: .3, metalness: .5 });
 const g = new THREE.Group(); g.position.set(x, 0, z); scene.add(g);
 const box = (w, h, d, mat, px, py, pz, ry = 0) => { const o = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat); o.position.set(px, py, pz); o.rotation.y = ry; o.castShadow = o.receiveShadow = true; g.add(o); return o; };
 box(2.4, .07, 1, wood, 0, .8, -.8); box(2.4, .72, .04, wood, 0, .44, -1.28);
 for (const sx of [-1.15, 1.15]) box(.06, .78, .95, frame, sx, .39, -.8);
 const screens = [];
 [[-.78, .38, 'chart'], [0, 0, 'own'], [.78, -.38, 'chart']].forEach(([sx, ry, kind], i) => {
  const s = new THREE.Group(); s.position.set(sx, 1.3, -1.12 + Math.abs(sx) * .18); s.rotation.y = ry; g.add(s);
  const fr = new THREE.Mesh(new THREE.BoxGeometry(.78, .48, .04), frame); fr.castShadow = true; s.add(fr);
  const tx = bdTexture(512, 320), pl = new THREE.Mesh(new THREE.PlaneGeometry(.72, .43), new THREE.MeshBasicMaterial({ map: tx.tex })); pl.position.z = .022; s.add(pl);
  tx.g.scale(2, 2);   // drawn in 256x160 units at twice the pixels, sharp when zoomed in
  const st = new THREE.Mesh(new THREE.BoxGeometry(.06, .3, .06), frame); st.position.y = -.36; s.add(st);
  screens.push({ tx, kind, idx: k * 2 + i });
 });
 box(.7, .03, .22, frame, 0, .85, -.5); box(.12, .03, .16, frame, .5, .85, -.5);
 const bulb = new THREE.Mesh(new THREE.SphereGeometry(.07, 12, 8), new THREE.MeshStandardMaterial({ color: 0x2b2f2c, emissive: 0xe9bc75, emissiveIntensity: 0 })); bulb.position.set(.95, 1.05, -.6); g.add(bulb);
 const arm = new THREE.Mesh(new THREE.CylinderGeometry(.015, .03, .2, 8), frame); arm.position.set(.95, .95, -.6); g.add(arm);
 const mug = new THREE.Mesh(new THREE.CylinderGeometry(.05, .045, .11, 12), new THREE.MeshStandardMaterial({ color: 0xccae76 })); mug.position.set(-.9, .89, -.55); g.add(mug);
 const bot = bdBuildBot(b); bot.root.rotation.y = Math.PI; bot.base = Math.PI; g.add(bot.root);
 return Object.assign(bot, { group: g, screens, bulb, world: new THREE.Vector3(x, 0, z), stand: new THREE.Vector3(x + 1.45, 0, z + .2) });
}

function bdPlant(scene, x, z, s = 1) {
 const pot = new THREE.Mesh(new THREE.CylinderGeometry(.28 * s, .22 * s, .5 * s, 14), new THREE.MeshStandardMaterial({ color: 0x2b2f2c, roughness: .6 })); pot.position.set(x, .25 * s, z); pot.castShadow = true; scene.add(pot);
 const leaf = new THREE.MeshStandardMaterial({ color: 0x2f7d4f, roughness: .8 });
 for (let i = 0; i < 7; i++) { const l = new THREE.Mesh(new THREE.SphereGeometry(.26 * s, 10, 8), leaf); l.position.set(x + Math.cos(i) * .2 * s, (.7 + (i % 3) * .28) * s, z + Math.sin(i * 1.7) * .2 * s); l.scale.y = 1.4; l.castShadow = true; scene.add(l); }
}

// The city outside follows the MT5 clock: night, dawn, day, dusk. Seeded, so the buildings never move between redraws.
const BD_SKY = { night: ['#0a1a2c', '#25384a', '#0c1620', .45], dawn: ['#2a3a5e', '#e0965a', '#1a2230', .3], day: ['#5f9bd1', '#bcd9ec', '#3a4a58', .06], dusk: ['#3b2d5a', '#e07a4a', '#161a26', .3] };
const bdSkyPhase = h => h < 5 || h >= 20 ? 'night' : h < 7 ? 'dawn' : h < 17 ? 'day' : 'dusk';
function bdSkyline() {
 const t = bdTexture(1024, 384);
 t.draw = phase => { const g = t.g, [top, bot, bld, lit] = BD_SKY[phase], grad = g.createLinearGradient(0, 0, 0, 384);
  let seed = 7; const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647;
  grad.addColorStop(0, top); grad.addColorStop(1, bot); g.fillStyle = grad; g.fillRect(0, 0, 1024, 384);
  let x = 0; while (x < 1024) { const w = 40 + rnd() * 70, h = 120 + rnd() * 220; g.fillStyle = bld; g.fillRect(x, 384 - h, w, h);
   g.fillStyle = 'rgba(233,188,117,.75)'; for (let wy = 384 - h + 10; wy < 380; wy += 16) for (let wx = x + 6; wx < x + w - 8; wx += 12) if (rnd() < lit) g.fillRect(wx, wy, 5, 7);
   x += w + 4; }
  t.tex.needsUpdate = true; };
 return t;
}

// Session board on the back wall: lit while each market is open, with the MT5 clock.
// shortcut: fixed UTC hours, no daylight-saving shift; move to the broker's session table if one is added.
const BD_SESSIONS = [['Asia', 0, 9], ['London', 7, 16], ['New York', 12, 21]];
function bdSessionBoard(g, w, h) {
 const d = bdData || {}, now = d.server_epoch || Date.now() / 1000, utcH = (now % 86400) / 3600, mt = new Date((now + (d.mt5_offset || 0) * 3600) * 1000).toISOString().slice(11, 16);
 g.fillStyle = '#05120f'; g.fillRect(0, 0, w, h);
 bdTxt(g, 'Sessions', 24, 50, 32, '#ccae76', 600); g.textAlign = 'right'; bdTxt(g, mt + ' MT5', w - 24, 50, 32, '#e8f5f2', 600); g.textAlign = 'left';
 BD_SESSIONS.forEach(([name, a, b], i) => { const open = utcH >= a && utcH < b, y = 110 + i * 62;
  g.fillStyle = open ? '#5ee0be' : '#1d3a33'; g.beginPath(); g.arc(40, y - 10, 13, 0, Math.PI * 2); g.fill();
  bdTxt(g, name, 70, y, 30, open ? '#e8f5f2' : '#5d7d75', 600);
  g.textAlign = 'right'; bdTxt(g, open ? 'open' : `${String(a).padStart(2, '0')}–${String(b).padStart(2, '0')} UTC`, w - 24, y, 24, open ? '#5ee0be' : '#5d7d75'); g.textAlign = 'left'; });
}

function bdTicker() {
 const t = bdTexture(2048, 64); t.tex.wrapS = THREE.RepeatWrapping;
 t.draw = () => { const g = t.g, charts = (bdData && bdData.charts) || []; g.fillStyle = '#04100d'; g.fillRect(0, 0, 2048, 64); g.font = '600 34px Segoe UI'; let x = 20;
  const items = charts.map(c => { const b = c.bars, a = b[0][3], z = b[b.length - 1][3], ch = (z - a) / a * 100; return [c.symbol, z.toFixed(z > 100 ? 2 : z > 10 ? 3 : 5), ch]; });
  for (let r = 0; r < 3 && items.length; r++) for (const [s, p, ch] of items) { g.fillStyle = '#ccae76'; g.fillText(s, x, 45); x += g.measureText(s).width + 12; g.fillStyle = '#e8f5f2'; g.fillText(p, x, 45); x += g.measureText(p).width + 12;
   g.fillStyle = ch >= 0 ? '#5ee0be' : '#f28c99'; const c = `${ch >= 0 ? '+' : ''}${ch.toFixed(2)}%`; g.fillText(c, x, 45); x += g.measureText(c).width + 48; }
  t.tex.needsUpdate = true; };
 return t;
}

// ---- walkers ----
function bdRoute(from, to) {
 const V = (x, z) => new THREE.Vector3(x, 0, z), side = x => x < 0 ? BD_LEFT_X : BD_RIGHT_X, p = [];
 if (from.z > 2.6) p.push(V(side(from.x), from.z), V(side(from.x), BD_AISLE_Z)); else p.push(V(from.x, BD_AISLE_Z));
 if (to.z > 2.6) p.push(V(side(to.x), BD_AISLE_Z), V(side(to.x), to.z)); else p.push(V(to.x, BD_AISLE_Z));
 p.push(to.clone()); return p;
}

function bdWalkerStep(S, w, dt, t) {
 const r = w.bot.root;
 if (w.wait > 0) { w.wait -= dt; w.walking = false; return; }
 if (!w.path.length) { if (w.onArrive) { const f = w.onArrive; w.onArrive = null; f(); } return; }
 const goal = w.path[0], dx = goal.x - r.position.x, dz = goal.z - r.position.z, d = Math.hypot(dx, dz);
 if (d < .05) { w.path.shift(); return; }
 const step = Math.min(d, 1.35 * dt); r.position.x += dx / d * step; r.position.z += dz / d * step;
 const want = Math.atan2(dx, dz); let diff = want - r.rotation.y; diff = Math.atan2(Math.sin(diff), Math.cos(diff)); r.rotation.y += diff * Math.min(1, dt * 8);
 w.walking = true;
}

function bdPlanLead(S) {
 const w = S.lead;
 if (S.tour && S.tour.length) {   // the morning round: every bot, one line each on what happened since 00:00 MT5
  const stop = S.tour.shift(), target = S.bots.find(b => b.id === stop.id);
  if (target) { w.path = bdRoute(w.bot.root.position, target.stand); w.onArrive = () => { w.talk = { with: target, t: 0, line: stop.line }; }; return; }
 }
 const alert = S.bots.filter(b => S.states[b.id] === 'alert');
 if (alert.length) {   // stay beside a bot in alert until it clears, checking in every few seconds
  const target = alert[w.next++ % alert.length];
  if (w.bot.root.position.distanceTo(target.stand) < .3) { w.wait = 4; w.onArrive = () => { w.talk = { with: target, t: 0 }; }; return; }
  w.path = bdRoute(w.bot.root.position, target.stand); w.onArrive = () => { w.talk = { with: target, t: 0 }; }; return;
 }
 const live = [...alert, ...S.bots.filter(b => (S.states[b.id] || 'idle') !== 'idle')];   // bots in alert get visited twice as often
 const target = live.length ? live[w.next++ % live.length] : S.bots[w.next++ % S.bots.length];
 w.path = bdRoute(w.bot.root.position, target.stand);
 w.onArrive = () => { w.talk = { with: target, t: 0 }; };
}

function bdPlanRunner(S, label) {
 const w = S.runner, stops = BD_TICKET_PATH.map(id => S.bots.find(b => b.id === id));
 bdSetLabel(S.tag, label, '#ccae76');
 const go = i => { if (i >= stops.length) { w.carry = false; w.path = bdRoute(w.bot.root.position, S.coffee);
   w.onArrive = () => { w.busy = false; if (S.nextTicket) { const n = S.nextTicket; S.nextTicket = null; bdPlanRunner(S, n); } }; return; }
  w.path = bdRoute(w.bot.root.position, stops[i].stand); w.onArrive = () => { w.handoff = { with: stops[i], t: 0 }; w.wait = 1.4; S.passing = stops[i].id; setTimeout(() => go(i + 1), 1400); }; };
 w.busy = true; w.carry = true; go(0);
}

function bdSendTicket(label) {
 if (!bdScene || BD_REDUCED) return;
 if (bdScene.runner.busy) bdScene.nextTicket = label; else bdPlanRunner(bdScene, label);   // one waits; older ones are dropped
}

// What a log step says, as a ticket: "XAUUSD SELL · B". Null for steps that are not about one trade.
function bdTicketLabel(e) {
 let m = e.text.match(/ on (\S+) (BUY|SELL): grade (\w)/); if (m) return `${m[1]} ${m[2]} · ${m[3]}`;
 m = e.text.match(/^Sent (BUY|SELL) (\S+)/); if (m) return `${m[2]} ${m[1]}`;
 m = e.text.match(/^(Blocked|Stopped) (\S+)/); if (m) return `${m[2]} ${m[1].toLowerCase()}`;
 return null;
}

// Real events only: a new step sends the ticket down the desk; a closed trade flashes the Trader's desk green or red.
function bdOnEvents(fresh) {
 const S = bdScene; if (!S || !fresh.length) return;
 const closed = fresh.find(e => e.who === 'trader' && e.usd != null);
 if (closed) { S.flash.color.setHex(closed.usd >= 0 ? 0x5ee0be : 0xf28c99); S.flashT = 0; }
 const label = fresh.map(bdTicketLabel).find(Boolean); if (label) bdSendTicket(label);
}

// ---- scene ----
async function bdEnsureScene() {
 if (bdScene) return;
 await bdLoadThree();
 const canvas = $('bd-gl'), renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
 renderer.setPixelRatio(Math.min(2, devicePixelRatio || 1)); renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
 const scene = new THREE.Scene(); scene.background = new THREE.Color(0x0b1b17);
 const camera = new THREE.PerspectiveCamera(46, 16 / 10, .1, 80);
 scene.add(new THREE.HemisphereLight(0xe6f2ee, 0x1a2420, .75));
 const sun = new THREE.DirectionalLight(0xfff0d8, .7); sun.position.set(6, 12, 8); sun.castShadow = true;
 sun.shadow.mapSize.set(2048, 2048); Object.assign(sun.shadow.camera, { left: -11, right: 11, top: 10, bottom: -10 }); scene.add(sun);
 const tvGlow = new THREE.PointLight(0x5ee0be, .5, 12); tvGlow.position.set(-2, 3, -4.5); scene.add(tvGlow);
 const charts = (bdData && bdData.charts) || [];
 // floor: carpet with a lighter walkway
 const floor = new THREE.Mesh(new THREE.PlaneGeometry(18, 12), new THREE.MeshStandardMaterial({ color: 0x27322f, roughness: .95 })); floor.rotation.x = -Math.PI / 2; floor.receiveShadow = true; scene.add(floor);
 const walk = new THREE.Mesh(new THREE.PlaneGeometry(16, 1.1), new THREE.MeshStandardMaterial({ color: 0x3a4743, roughness: .9 })); walk.rotation.x = -Math.PI / 2; walk.position.set(0, .004, BD_AISLE_Z); walk.receiveShadow = true; scene.add(walk);
 const wallM = new THREE.MeshStandardMaterial({ color: 0x223a33, roughness: .9 });
 const back = new THREE.Mesh(new THREE.PlaneGeometry(18, 5), wallM); back.position.set(0, 2.5, -6); back.receiveShadow = true; scene.add(back);
 const left = new THREE.Mesh(new THREE.PlaneGeometry(12, 5), wallM); left.rotation.y = Math.PI / 2; left.position.set(-9, 2.5, 0); scene.add(left);
 const right = new THREE.Mesh(new THREE.PlaneGeometry(12, 5), wallM); right.rotation.y = -Math.PI / 2; right.position.set(9, 2.5, 0); scene.add(right);
 // window wall with the city at night
 const sky = bdSkyline(), glassFrame = new THREE.MeshStandardMaterial({ color: 0x0b1512, metalness: .6, roughness: .3 });
 const win = new THREE.Mesh(new THREE.PlaneGeometry(9, 3.2), new THREE.MeshBasicMaterial({ map: sky.tex })); win.rotation.y = -Math.PI / 2; win.position.set(8.97, 2.35, -.8); scene.add(win);
 for (let i = 0; i <= 5; i++) { const mul = new THREE.Mesh(new THREE.BoxGeometry(.08, 3.3, .08), glassFrame); mul.position.set(8.92, 2.35, -5.3 + i * 1.8); scene.add(mul); }
 // TV wall: six live charts, the leaders board and a ticker tape
 const tvs = [], frame = new THREE.MeshStandardMaterial({ color: 0x050a09, metalness: .5, roughness: .3 });
 for (let i = 0; i < 6; i++) {
  const col = i % 3, row = Math.floor(i / 3), x = -7.3 + col * 2.35, y = 3.25 - row * 1.4;
  const f = new THREE.Mesh(new THREE.BoxGeometry(2.25, 1.32, .08), frame); f.position.set(x, y, -5.94); scene.add(f);
  const tx = bdTexture(512, 300), pl = new THREE.Mesh(new THREE.PlaneGeometry(2.15, 1.22), new THREE.MeshBasicMaterial({ map: tx.tex })); pl.position.set(x, y, -5.89); scene.add(pl);
  tvs.push({ tx, i });
 }
 const lf = new THREE.Mesh(new THREE.BoxGeometry(3.7, 2.75, .08), frame); lf.position.set(.9, 2.55, -5.94); scene.add(lf);
 const lead = bdTexture(600, 440), lp = new THREE.Mesh(new THREE.PlaneGeometry(3.58, 2.62), new THREE.MeshBasicMaterial({ map: lead.tex })); lp.position.set(.9, 2.55, -5.89); scene.add(lp);
 const ticker = bdTicker(), tk = new THREE.Mesh(new THREE.PlaneGeometry(17.6, .36), new THREE.MeshBasicMaterial({ map: ticker.tex })); tk.position.set(0, 4.45, -5.93); scene.add(tk);
 ticker.tex.repeat.set(.45, 1);
 const sess = bdTexture(512, 300), sf = new THREE.Mesh(new THREE.BoxGeometry(2.5, 1.5, .08), frame); sf.position.set(4.3, 2.95, -5.94); scene.add(sf);
 const sp = new THREE.Mesh(new THREE.PlaneGeometry(2.4, 1.4), new THREE.MeshBasicMaterial({ map: sess.tex })); sp.position.set(4.3, 2.95, -5.89); scene.add(sp);
 // ceiling light panels (seen as glowing strips)
 const lamps = [-5, 3].map(x => { const lamp = new THREE.PointLight(0xffe2b0, .35, 9); lamp.position.set(x, 4.2, 0); scene.add(lamp); return lamp; });
 // one amber lamp over the first bot in alert, one desk light for the Trader's closed-trade flash
 const alertLamp = new THREE.PointLight(0xe9bc75, 0, 3.5); scene.add(alertLamp);
 const flash = new THREE.PointLight(0x5ee0be, 0, 4); flash.position.set(-5, 1.7, 1.2); scene.add(flash);
 // server rack corner for Quant, coffee bar, door and gate, plants
 const rackM = new THREE.MeshStandardMaterial({ color: 0x0b1512, metalness: .6, roughness: .3 }), leds = [];
 for (const rx of [6.4, 7.5]) { const r = new THREE.Mesh(new THREE.BoxGeometry(1, 2.4, .9), rackM); r.position.set(rx, 1.2, -5.3); r.castShadow = true; scene.add(r);
  for (let i = 0; i < 8; i++) { const l = new THREE.Mesh(new THREE.BoxGeometry(.1, .05, .02), new THREE.MeshBasicMaterial({ color: i % 3 ? 0x5ee0be : 0xe9bc75 })); l.position.set(rx - .25 + (i % 2) * .3, .5 + Math.floor(i / 2) * .45, -4.84); scene.add(l); leds.push(l); } }
 const bar = new THREE.Mesh(new THREE.BoxGeometry(2.2, .95, .7), new THREE.MeshStandardMaterial({ color: 0x3b2f24, roughness: .5 })); bar.position.set(7.4, .48, 4.2); bar.castShadow = true; scene.add(bar);
 const machine = new THREE.Mesh(new THREE.BoxGeometry(.4, .5, .35), rackM); machine.position.set(7.9, 1.2, 4.2); scene.add(machine);
 const door = new THREE.Mesh(new THREE.BoxGeometry(.1, 2.6, 1.4), new THREE.MeshStandardMaterial({ color: 0x4a3826 })); door.position.set(-8.94, 1.3, 3.9); scene.add(door);
 const gatePivot = new THREE.Group(); gatePivot.position.set(-7.9, .95, 2.9); scene.add(gatePivot);
 const gbar = new THREE.Mesh(new THREE.BoxGeometry(1.5, .08, .08), new THREE.MeshStandardMaterial({ color: 0xccae76, metalness: .5, roughness: .3 })); gbar.position.x = .75; gbar.castShadow = true; gatePivot.add(gbar);
 const post = new THREE.Mesh(new THREE.CylinderGeometry(.07, .07, .95, 12), rackM); post.position.set(-7.9, .47, 2.9); scene.add(post);
 for (const [px, pz, s] of [[-8.3, -5.3, 1.2], [8.2, 2.6, 1.1], [-8.3, 1.2, .9], [5.4, -5.3, .9], [4.6, 4.6, 1]]) bdPlant(scene, px, pz, s);
 // desks and bots
 const place = { scout: [-5, -2.4], scanner: [-1, -2.4], grader: [3, -2.4], trader: [-5, 1.9], risk: [-1, 1.9], reviewer: [3, 1.9] };
 const defs = bdBots(), bots = [];
 defs.forEach((b, k) => {
  if (place[b.id]) { bots.push(bdDesk(scene, b, ...place[b.id], charts, k)); return; }
  const bot = bdBuildBot(b); scene.add(bot.root);
  if (b.id === 'quant') { bot.root.position.set(6.95, 0, -4.2); bot.root.rotation.y = Math.PI; bot.base = Math.PI; bot.stand = new THREE.Vector3(6.95, 0, -3.1); }
  else { bot.root.position.set(-7.6, 0, 3.6); bot.root.rotation.y = Math.PI / 2; bot.base = Math.PI / 2; bot.stand = new THREE.Vector3(-6.6, 0, 3.6); }
  bot.world = bot.root.position.clone(); bots.push(bot);
 });
 const mkWalker = (name, color, x, z) => { const bot = bdBuildBot({ id: 'walker-' + name, name, color, standing: true }); bot.root.position.set(x, 0, z); scene.add(bot.root); return { bot, path: [], wait: 0, next: 0 }; };
 const leadW = mkWalker('Desk Lead', 0xe8f5f2, 0, BD_AISLE_Z), runner = mkWalker('Runner', 0xccae76, 6.6, 3.3);
 const tag = bdLabel(''); tag.visible = false; tag.renderOrder = 9; tag.material.depthTest = false; scene.add(tag);
 const ticket = new THREE.Mesh(new THREE.BoxGeometry(.26, .02, .18), new THREE.MeshStandardMaterial({ color: 0xccae76, emissive: 0xccae76, emissiveIntensity: .9 })); ticket.visible = false; scene.add(ticket);
 const ray = new THREE.Raycaster(), ptr = new THREE.Vector2();
 canvas.addEventListener('click', e => {
  const r = canvas.getBoundingClientRect(); ptr.set(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
  ray.setFromCamera(ptr, camera); const hit = ray.intersectObjects(scene.children, true).find(h => h.object.userData.bd && !String(h.object.userData.bd).startsWith('walker'));
  if (hit) bdSelect(hit.object.userData.bd); else if (bdSel) bdSelect(bdSel);   // the floor: step back to the wide shot
 });
 bdScene = { v1: new THREE.Vector3(), v2: new THREE.Vector3(), camPos: new THREE.Vector3(0, 6.3, 11), camLook: new THREE.Vector3(0, 1.5, -1.8), renderer, scene, camera, bots, tvs, ticker, leds, gatePivot, ticket, tag, sky, sess, lamps, alertLamp, flash, flashT: 99, lead: leadW, leadBoard: lead, runner, coffee: new THREE.Vector3(6.6, 0, 3.3), t0: performance.now(), last: performance.now(), states: {}, defs };
 const resize = () => { const w = canvas.parentElement.clientWidth, h = Math.round(w * .62); renderer.setSize(w, h, false); canvas.style.height = h + 'px'; camera.aspect = w / h; camera.updateProjectionMatrix(); };
 new ResizeObserver(resize).observe(canvas.parentElement); resize();
 requestAnimationFrame(bdFrame);
}

// Camera spot and aim for a close look at one bot: behind a seated bot's shoulder at its screens, in front of a standing one.
function bdFocusView(b) {
 const w = b.world;
 if (b.group) return [new THREE.Vector3(w.x + .45, 2.3, w.z - .05), new THREE.Vector3(w.x - .05, 1.3, w.z - 1.12)];
 const d = Math.hypot(w.x, w.z) || 1, fx = -w.x / d, fz = -w.z / d; // standing bots: look from the room side, never through a wall
 return [new THREE.Vector3(w.x + fx * 2.8 + fz * .6, 2.1, w.z + fz * 2.8 - fx * .6), new THREE.Vector3(w.x, 1.3, w.z)];
}

function bdVisible() { const p = $('panel-botdesk'); return p && !p.hidden && !document.hidden && bdView === 'office'; }

function bdApplyStates() {
 const S = bdScene; if (!S) return;
 S.defs = bdBots();
 for (const b of S.defs) {
  S.states[b.id] = b.state;
  const bot = S.bots.find(x => x.id === b.id); if (!bot) continue;
  bot.say = b.say;
  for (const m of [bot.eyes, bot.tip.material, bot.strip.material]) { m.color.setHex(BD_COL[b.state]); m.emissive.setHex(BD_COL[b.state]); }
 }
 const charts = (bdData && bdData.charts) || [], names = ['XAUUSD', 'BTCUSD', 'ETHUSD', 'XAGUSD', 'EURUSD', 'GBPUSD'];
 for (const tv of S.tvs) { if (tv.i === 5) bdToday(tv.tx.g, 512, 300); else bdCandles(tv.tx.g, 512, 300, charts.find(c => c.symbol === names[tv.i]) || charts[tv.i], null); tv.tx.tex.needsUpdate = true; }
 for (const b of S.bots) for (const sc of b.screens || []) if (sc.kind === 'chart') { bdCandles(sc.tx.g, 256, 160, charts[sc.idx % Math.max(1, charts.length)], null); sc.tx.tex.needsUpdate = true; }
 bdLeaders(S.leadBoard.g, 600, 440); S.leadBoard.tex.needsUpdate = true; S.ticker.draw();
 // room mood: the ceiling warms on a green day and cools on a red one; a bot in alert gets an amber lamp
 const net = (bdData.today || {}).net_usd || 0, mood = new THREE.Color(net > 0 ? 0xffc070 : net < 0 ? 0x9fc0ff : 0xffe2b0);
 for (const l of S.lamps) l.color.setHex(0xffe2b0).lerp(mood, .6);
 const alerted = S.bots.filter(b => S.states[b.id] === 'alert');
 for (const b of S.bots) if (b.bulb) b.bulb.material.emissiveIntensity = S.states[b.id] === 'alert' ? .85 : 0;
 S.alertLamp.intensity = alerted.length ? 2.6 : 0;
 if (alerted.length) S.alertLamp.position.set(alerted[0].world.x + (alerted[0].bulb ? .95 : 0), 1.9, alerted[0].world.z - (alerted[0].bulb ? .6 : 0));
 const phase = bdSkyPhase(((bdData.server_epoch + (bdData.mt5_offset || 0) * 3600) % 86400) / 3600);
 if (S.skyPhase !== phase) { S.skyPhase = phase; S.sky.draw(phase); }
 bdSessionBoard(S.sess.g, 512, 300); S.sess.tex.needsUpdate = true;
 if (BD_REDUCED) bdFrame(performance.now(), true);
}

function bdPose(b, st, t, mo, talking) {
 const p = b.phase;
 if (talking) {
  for (const a of b.arms) { a.sh.rotation.x = -.6 + Math.sin(t * 3 + a.side) * .25 * mo; a.el.rotation.x = -.7 + Math.sin(t * 4 + a.side * 2) * .3 * mo; a.sh.rotation.z = a.side * .15; }
  b.head.rotation.x = Math.sin(t * 5) * .06 * mo; b.tip.visible = true; return;
 }
 for (const a of b.arms) a.sh.rotation.z = 0;
 if (st === 'working') {
  for (const a of b.arms) { a.sh.rotation.x = (b.standing ? .1 : -.55) + Math.sin(t * 2 + p) * .05 * mo; a.el.rotation.x = (b.standing ? -.9 : -.95) + Math.sin(t * 16 + p + a.side) * .14 * mo; }
  b.head.rotation.x = .18 + Math.sin(t * 3 + p) * .04 * mo; b.head.rotation.y = Math.sin(t * .5 + p) > .92 ? .7 * mo : 0; b.tip.visible = true;
 } else if (st === 'alert') {
  for (const a of b.arms) { a.sh.rotation.x = -.2; a.el.rotation.x = -.4; }
  b.head.rotation.y = Math.sin(t * 2.2 + p) * .8 * mo; b.head.rotation.x = 0; b.tip.visible = mo ? Math.sin(t * 8) > 0 : true;
 } else {
  for (const a of b.arms) { a.sh.rotation.x = .05; a.el.rotation.x = -.25; }
  b.head.rotation.x = .05; b.head.rotation.y = Math.sin(t * .3 + p) * .25 * mo; b.tip.visible = true;
 }
}

function bdWalkPose(w, t) {
 const b = w.bot, s = w.walking ? Math.sin(t * 7) : 0;
 b.legs.forEach((leg, i) => { leg.rotation.x = s * .5 * (i ? -1 : 1); });
 b.arms.forEach((a, i) => { a.sh.rotation.x = w.carry && i ? -1.1 : s * .45 * (i ? 1 : -1); a.el.rotation.x = w.carry && i ? -.6 : -.2; a.sh.rotation.z = 0; });
 b.torso.position.y = .95 + .45 + Math.abs(s) * .03; b.head.rotation.y = 0; b.head.rotation.x = 0;
}

function bdFrame(now, once) {
 const S = bdScene; if (!S) return;
 if (!once) requestAnimationFrame(bdFrame);
 if (!once && !bdVisible()) { S.last = now; return; }
 const t = (now - S.t0) / 1000, dt = Math.min(.1, Math.max(0, (now - S.last) / 1000)), mo = BD_REDUCED ? 0 : 1; S.last = now;
 const sway = Math.sin(t * .07) * .22 * mo;
 // the wide shot sways slowly; a selected bot pulls the camera in over its shoulder
 const focus = bdSel && S.bots.find(b => b.id === bdSel), view = focus ? bdFocusView(focus) : null;
 const pos = view ? view[0] : S.v1.set(Math.sin(sway) * 11, 6.3, 2.6 + Math.cos(sway) * 8.4), look = view ? view[1] : S.v2.set(0, 1.5, -1.8);
 const k = once || !mo ? 1 : 1 - Math.exp(-dt * 3);
 S.camPos.lerp(pos, k); S.camLook.lerp(look, k); S.camera.position.copy(S.camPos); S.camera.lookAt(S.camLook);
 // walkers
 const L = S.lead, R = S.runner;
 if (mo) {
  if (!L.path.length && !L.talk && !L.onArrive && L.wait <= 0) bdPlanLead(S);
  bdWalkerStep(S, L, dt, t); bdWalkerStep(S, R, dt, t);
  if (L.talk) {
   const T = L.talk; T.t += dt;
   const face = T.with.world, r = L.bot.root; let df = Math.atan2(face.x - r.position.x, face.z - r.position.z) - r.rotation.y; r.rotation.y += Math.atan2(Math.sin(df), Math.cos(df)) * .1;
   if (T.t < .1) { L.bot.bubble.userData.say(T.line ? 'Since midnight?' : 'Status?'); }
   if (T.t > 1.6 && !T.answered) { T.answered = true; L.bot.bubble.visible = false; T.with.bubble.userData.say(T.line || T.with.say || 'All good'); }
   if (T.t > (T.line ? 6.5 : 5.2)) { T.with.bubble.visible = false; L.talk = null; L.wait = .6; }
  }
 }
 const talkingTo = L.talk && L.talk.with, handTo = R.handoff && R.wait > 0 ? R.handoff.with : null;
 for (const b of S.bots) {
  const st = S.states[b.id] || 'idle', talking = b === talkingTo && L.talk.answered, near = b === talkingTo || b === handTo;
  bdPose(b, st, t, mo, talking);
  // swivel toward a visitor, then back to the desk
  const vis = b === talkingTo ? L.bot.root.position : b === handTo ? R.bot.root.position : null;
  const want = vis ? Math.atan2(vis.x - b.world.x, vis.z - b.world.z) : b.base;
  let diff = want - b.root.rotation.y; diff = Math.atan2(Math.sin(diff), Math.cos(diff)); b.root.rotation.y += diff * Math.min(1, dt * 4) * (near || Math.abs(diff) > .01 ? 1 : 0);
  b.torso.scale.y = 1 + Math.sin(t * 1.6 + b.phase) * .012 * mo;
  if (b.screens && (once || Math.floor(t * 8) !== b.lastDraw)) {
   b.lastDraw = Math.floor(t * 8);
   const own = b.screens.find(s => s.kind === 'own'), draw = BD_SCREENS[b.id];
   if (own && draw) { draw(own.tx.g, 256, 160, t * mo, st !== 'idle'); own.tx.tex.needsUpdate = true; }
  }
 }
 bdWalkPose(L, t * mo); bdWalkPose(R, t * mo);
 if (R.carry) { R.bot.arms[1].hand.getWorldPosition(S.ticket.position); S.ticket.position.y += .12; S.ticket.rotation.y = t * 3; S.ticket.visible = true; } else S.ticket.visible = false;
 S.tag.visible = !!R.carry; if (R.carry) S.tag.position.set(R.bot.root.position.x, 3.1, R.bot.root.position.z);
 S.flashT += dt; S.flash.intensity = S.flashT < 4 ? 3 * (1 - S.flashT / 4) * (.6 + .4 * Math.sin(S.flashT * 12)) : 0;
 const gateOpen = R.carry && R.handoff && R.handoff.with.id === 'gate' && R.wait > 0;
 S.gatePivot.rotation.z += ((gateOpen ? 1.2 : 0) - S.gatePivot.rotation.z) * .08;
 S.ticker.tex.offset.x = (t * .02 * mo) % 1;
 S.leds.forEach((l, i) => { l.visible = !mo || Math.sin(t * (3 + i * .7) + i) > -.3; });
 S.renderer.render(S.scene, S.camera);
}
