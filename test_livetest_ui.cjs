// Run: node test_livetest_ui.cjs. Offline render test for the Live Test tab.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const src = fs.readFileSync(__dirname + '/js/livetest.js', 'utf8');
const html = fs.readFileSync(__dirname + '/dashboard.html', 'utf8');

const nodes = {};
const $ = id => nodes[id] ??= { innerHTML: '', value: 'ALL', options: [], addEventListener() {} };
const setHTML = (id, h) => { $(id).innerHTML = h; };
const paginate = (b, _p, items, row, o = {}) => {
 const l = items || [];
 $(b).innerHTML = l.length ? l.slice(0, o.pageSize || 10).map((it, i) => row(it, i)).join('')
  : '<tr><td colspan="' + (o.colspan || 1) + '" class="empty">' + (o.empty || '') + '</td></tr>';
};
const ctx = {
 $, setHTML, paginate, demo: false,
 esc: v => String(v ?? '').replaceAll('<', '&lt;').replaceAll('>', '&gt;'),
 fmt: (v, n = 2) => (v == null ? '—' : Number(v).toFixed(n)),
 chip: (v, c) => `<span class="chip ${c || ''}">${v}</span>`,
};
vm.createContext(ctx);
vm.runInContext(src, ctx);

ctx.fixture = {
 agents: [{
  id: 'PREV_CANDLE_BREAKOUT_H1|XAUUSD|abc', strategy_id: 'PREV_CANDLE_BREAKOUT_H1',
  label: 'Previous Candle Breakout H1', symbol: 'XAUUSD', config_id: 'abc', strategy_version: 'prev_candle_h1@1',
  status: 'RUNNING', feed_status: 'LIVE', last_tick_myt: '2024-01-01 09:00:00 MYT',
  last_signal: { side: 'BUY', reason: '<x>' },
  stats: { valid_trades: 3, win_rate: 0.5, net_r: 1.2, affected_by_data: 1 },
  stats_tick: { valid_trades: 2, net_r: -1.5 },
  open_positions: [{
   strategy_id: 'PREV_CANDLE_BREAKOUT_H1', symbol: 'XAUUSD', side: 'BUY', entry_price: 2000.7,
   current_price: 2001, initial_sl: 1997.5, initial_tp: 2006.7, unrealized_pnl: 0.3, unrealized_r: 0.1,
   age_seconds: 120, data_quality_status: 'OK'
  }]
 }, {
  id: 'CMS_SR_FLIP|XAUUSD|def', strategy_id: 'CMS_SR_FLIP',
  label: 'CMS Support/Resistance Flip', symbol: 'XAUUSD', config_id: 'def', strategy_version: 'cms_sr_flip@1',
  status: 'RUNNING', feed_status: 'LIVE', last_tick_myt: '2024-01-01 09:00:00 MYT',
  last_signal: null, stats: { valid_trades: 1, win_rate: 1.0, net_r: 2, affected_by_data: 0 }, open_positions: []
 }],
 recent_trades: [{
  trade_id: 't1', strategy_id: 'PREV_CANDLE_BREAKOUT_H1', symbol: 'XAUUSD', side: 'BUY',
  entry_price: 2000.7, exit_price: 2006.7, exit_reason: 'TP', price_pnl: 6, pnl_r: 1.87,
  data_quality_status: 'OK', closed_myt: '2024-01-01 10:00:00 MYT'
 }],
 by_symbol: [{ symbol: 'XAUUSD', agents: 7, running: 2, feed: 'LIVE', signals: 4, no_fill: 1,
  closed: 3, win_rate: 0.5, net_r: 1.2, data_gap: 1 }],
 recent_signals: [{ epoch_myt: '2024-01-01 09:30:00 MYT', strategy_id: 'H4_LIQ_SWEEP_FVG',
  symbol: 'XAUUSD', side: 'BUY', event: 'NO_FILL', reason: 'TARGET_HIT_NO_RETEST', h4_target_price: 2010 }]
};
$('lt-agent-q').value = '';   // search box starts empty
vm.runInContext('liveTestData = fixture; renderLiveTest();', ctx);

// agent card: running agent shows Pause, escapes the signal reason, shows stats
assert.ok($('lt-agents').innerHTML.includes('Previous Candle Breakout H1'));
assert.ok($('lt-agents').innerHTML.includes('>Pause</button>'));
assert.ok($('lt-agents').innerHTML.includes('Tick-checked: 2 trades, -1.50R'), 'tick-checked subset shown');
assert.equal(($('lt-agents').innerHTML.match(/Tick-checked/g) || []).length, 1, 'no line for an agent without tick-checked trades');
assert.ok($('lt-agents').innerHTML.includes('&lt;x&gt;'), 'signal reason must be HTML-escaped');
// agents sorted by net R: the +2R agent renders before the +1.2R agent
assert.ok($('lt-agents').innerHTML.indexOf('CMS Support/Resistance Flip') < $('lt-agents').innerHTML.indexOf('Previous Candle Breakout H1'), 'agents sorted highest net R first');
// best-candidate summary names the top agent, its pair and win rate
assert.ok($('lt-best').textContent.includes('CMS Support/Resistance Flip') && $('lt-best').textContent.includes('XAUUSD') && $('lt-best').textContent.includes('100.0%'), 'best-candidate summary');
// win rate filter: 60%+ keeps the 100% agent, drops the 50% one
assert.ok(html.includes('id="lt-agent-winrate"'), 'win rate filter in the page');
$('lt-agent-winrate').value = '60';
vm.runInContext('renderLiveTest();', ctx);
assert.ok($('lt-agents').innerHTML.includes('CMS Support/Resistance Flip') && !$('lt-agents').innerHTML.includes('Previous Candle Breakout H1'), 'win rate filter');
$('lt-agent-winrate').value = 'ALL';
vm.runInContext('renderLiveTest();', ctx);
// Strategy agents section is collapsible
assert.ok(/<details id="lt-agents-wrap"/.test(html), 'Strategy agents section is collapsible');
// open position + trade rows render
assert.ok($('lt-positions').innerHTML.includes('XAUUSD'));
assert.ok($('lt-trades').innerHTML.includes('TP'));
assert.ok($('lt-trades').innerHTML.includes('1.87R'));
// per-symbol summary + signal log render
assert.ok($('lt-symbols').innerHTML.includes('XAUUSD'), 'per-symbol summary renders');
assert.ok($('lt-symbols').innerHTML.includes('50% win'), 'win rate in per-symbol summary');
assert.ok($('lt-signals').innerHTML.includes('No fill'), 'signal log renders NO_FILL as plain words');
assert.ok($('lt-signals').innerHTML.includes('Target hit no retest'), 'signal log reason renders');

// a licensed User: Start/Pause and Trade live on every agent except the ones Admin's licence set; no bulk buttons
ctx.isAdminView = () => false;
ctx.accessInfo = () => ({ role: 'user', agents: ['PREV_CANDLE_BREAKOUT_H1|XAUUSD|abc'] });
vm.runInContext(`fixture.agents[0].trade_live = true; liveTestData = fixture; renderLiveTest();`, ctx);
{
 const rows = $('lt-agents').innerHTML.split('<tr').slice(1), live = rows.find(r => r.includes('Previous Candle')), paper = rows.find(r => r.includes('CMS Support'));
 assert.ok(paper.includes('data-lt-action="pause"') && !/data-lt-action="pause"[^>]*disabled/.test(paper), 'User can pause a paper agent');
 assert.ok(/data-lt-action="pause"[^>]*disabled/.test(live) && live.includes('Set by Admin'), 'User cannot pause an agent Admin set live');
 assert.ok(/data-lt-live="/.test(paper) && !/data-lt-live="[^"]*"[^>]*disabled/.test(paper), 'User can switch Trade live');
 assert.ok(/data-lt-live="[^"]*"[^>]*disabled/.test(live), "User cannot switch off Admin's agent");
 vm.runInContext('fixture.agents[1].trade_live = true; renderLiveTest();', ctx);
 const own = $('lt-agents').innerHTML.split('<tr').find(r => r.includes('CMS Support'));
 assert.ok(!/ disabled/.test(own), 'User keeps Pause and Trade live on an agent they promoted');
 vm.runInContext('fixture.agents[1].trade_live = false;', ctx);
 assert.ok(html.includes('id="lt-bulk"') && $('lt-bulk').hidden, 'no bulk buttons for a User');
}
ctx.isAdminView = () => true;
vm.runInContext('renderLiveTest();', ctx);
assert.ok(!$('lt-agents').innerHTML.includes('disabled') && !$('lt-bulk').hidden, 'Admin keeps every button');

// empty state
vm.runInContext('liveTestData = {agents:[],recent_trades:[]}; renderLiveTest();', ctx);
assert.ok($('lt-positions').innerHTML.includes('No open simulated positions'));
assert.ok($('lt-trades').innerHTML.includes('No closed simulated trades'));

// error state surfaces in the note
vm.runInContext('liveTestData = {error:"boom",agents:[],recent_trades:[]}; renderLiveTest();', ctx);
assert.ok($('lt-note').innerHTML.includes('boom') || $('lt-note').textContent.includes('boom'));

// Try a variant on a variant: the dialog starts from that variant's own rules, preview names the base agent
$('lt-variant-dialog').showModal = () => {};
vm.runInContext(`data = {meta:{trade_controls:{}}}; liveTestData = {agents:[{id:'B6|XAUUSD|v1', strategy_id:'B6_GUIDE', symbol:'XAUUSD',
 label:'B6 · Rejection · variant: stop 300 pt', config:{variant_rules:{stop_points:300, trailing:'off'}}}], recent_trades:[]};
 ltVariantOpen('B6|XAUUSD|v1');`, ctx);
assert.equal(String($('ltv-stop').value), '300');
assert.equal($('ltv-tr').value, 'off');
assert.equal($('ltv-be').value, 'own');
assert.equal($('ltv-preview').textContent, 'Creates a new paper agent B6 · Rejection · variant: no trail, stop 300 pt. The original is unchanged.');

// History date filter: whole days on the clock the table shows, fetched from the server (the page holds only the newest 1,000)
(async () => {
 const urls = []; let reply = { ok: true, json: async () => ({ trades: [{ trade_id: 'old1', strategy_id: 'CMS_SR_FLIP', symbol: 'XAUUSD', side: 'SELL', entry_price: 1, exit_price: 2, exit_reason: 'SL', pnl_r: -1, price_pnl: -1 }] }) };
 ctx.fetch = async u => { urls.push(u); return reply; };
 ctx.timeMode = 'MT5'; ctx.tzShift = () => 7200; ctx.pagerState = {};
 vm.runInContext('liveTestData = fixture;', ctx);
 $('lt-filter-strategy').value = $('lt-filter-symbol').value = $('lt-filter-reason').value = $('lt-filter-status').value = 'ALL';
 $('lt-history-from').value = '2026-12-01'; $('lt-history-to').value = '2026-12-02';
 await vm.runInContext('refreshLtHistory()', ctx);
 const from = Date.parse('2026-11-30T22:00:00Z') / 1000;
 assert.equal(urls[0], `api/live-test-trades?from=${from}&to=${from + 2 * 86400}`, 'To includes that day');
 assert.ok($('lt-trades').innerHTML.includes('old1') && !$('lt-trades').innerHTML.includes('t1"'), 'only trades of the chosen days');
 assert.ok($('lt-history-note').textContent.includes('1 trade'), 'count shown');
 reply = { ok: false, status: 404 };
 await vm.runInContext('refreshLtHistory()', ctx);
 assert.ok(!$('lt-trades').innerHTML.includes('old1') && $('lt-history-note').textContent.includes('Restart'), 'failure never shows trades of other days');
 $('lt-history-from').value = $('lt-history-to').value = '';
 await vm.runInContext('refreshLtHistory()', ctx);
 assert.equal(urls.length, 2, 'no fetch without dates');
 assert.ok($('lt-trades').innerHTML.includes('t1"'), 'blank dates: the newest trades again');
 console.log('Live Test History date filter passed');
})().catch(e => { console.error(e); process.exit(1); });

// HTML wiring: each id present exactly once
for (const id of ['tab-livetest', 'panel-livetest', 'lt-agents', 'lt-positions', 'lt-positions-pager',
 'lt-trades', 'lt-trades-pager', 'lt-csv-all', 'lt-csv-filtered', 'lt-filter-strategy', 'lt-filter-status', 'lt-history-from', 'lt-history-to', 'lt-history-note',
 'lt-start-all', 'lt-pause-all', 'lt-symbols', 'lt-signals', 'lt-signals-pager', 'lt-signals-csv',
 'lt-agents-wrap', 'lt-best']) {
 assert.equal((html.match(new RegExp('id="' + id + '"', 'g')) || []).length, 1, 'missing/duplicate id ' + id);
}
// Live Test is wired into the page tabs
assert.ok(/pageNames\s*=\s*\[[^\]]*'livetest'[^\]]*\]/.test(fs.readFileSync(__dirname + '/js/app.js', 'utf8')));
console.log('Live Test UI: agent cards, positions, trades, filters, empty/error states and tab wiring passed');
