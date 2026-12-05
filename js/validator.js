// Grympha Trading Desk dashboard · js/validator.js
// System Health: the Validator (pair-record gate) panel. A losing 12-month record proposes a block per
// strategy x pair x setup; nothing changes until the local user approves. Shares the global scope.
'use strict';
let validatorData = null, validatorBusy = false;
const RG_STATE_CLS = { ALLOWED: 'good', BLOCKED: 'bad', PROPOSED_BLOCK: 'warn', PROPOSED_UNBLOCK: 'warn' };
const RG_VERDICT_CLS = { OK: 'good', LOSING: 'bad', TOO_FEW: '' };
const rgR = v => v == null || !Number.isFinite(Number(v)) ? '—' : (Number(v) >= 0 ? '+' : '') + Number(v).toFixed(2) + 'R';
const rgCls = v => v == null ? '' : Number(v) >= 0 ? 'buy' : 'sell';
const RG_NOTE = 'Test result, not advice.';

// The panel lives in System Health. A licence without that tab gets the same panel on Overview, so the
// user can still see and approve proposals.
let rgHome = null;
function placeValidator() {
 const el = $('rg-panel'); if (!el) return;
 if (!rgHome) rgHome = { parent: el.parentNode, next: el.nextSibling };
 if (pageAllowed('monitor')) { if (el.parentNode !== rgHome.parent) rgHome.parent.insertBefore(el, rgHome.next); }
 else if (el.parentNode !== $('panel-overview')) $('panel-overview').prepend(el);
}

async function refreshValidator() {
 placeValidator();
 if (validatorBusy) return;
 validatorBusy = true;
 try {
  if (demo) { validatorData = { mode: 'SHADOW', rows: [], shadow: { would_block: 0, r: 0 } }; renderValidator(); return; }
  const res = await fetch('api/record-gate', { cache: 'no-store' });
  if (!res.ok) throw Error('HTTP ' + res.status);
  validatorData = await res.json(); renderValidator();
 } catch (e) { validatorData = { fetchError: e.message, rows: [] }; renderValidator(); }
 finally { validatorBusy = false; }
}

function renderValidator() {
 const v = validatorData; if (!v) return;
 const err = $('rg-error');
 if (err) { const msg = v.error ? (v.error_source === 'check' ? 'Validator entry check failed (entries were allowed): ' : 'Validator replay failed: ') + v.error : ''; err.textContent = msg; err.hidden = !msg; }
 $('rg-mode').value = v.mode || 'SHADOW';
 const rows = v.rows || [], job = v.job || {};
 const busy = job.state === 'RUNNING';
 $('rg-recheck').disabled = busy;
 $('rg-job').textContent = v.fetchError ? 'Validator unavailable: ' + v.fetchError
  : busy ? `Re-check running${job.progress_total ? ` · ${job.progress_done || 0}/${job.progress_total}` : ''}…`
  : job.state === 'FAILED' || job.state === 'INTERRUPTED' ? 'Last re-check did not finish. Old verdicts are kept.' : '';
 const sh = v.shadow || { would_block: 0, r: 0 };
 $('rg-shadow').textContent = sh.would_block
  ? `Would have blocked ${sh.would_block} trade${sh.would_block === 1 ? '' : 's'}, ${rgR(sh.r)} so far (closed trades only).`
  : 'No trade has been flagged yet.';
 $('rg-banner').hidden = !(v.mode === 'SHADOW' && rows.some(r => r.state === 'BLOCKED'));
 setHTML('rg-rows', rows.map(r => {
  const lt = r.live_test || {}, pending = r.state === 'PROPOSED_BLOCK' || r.state === 'PROPOSED_UNBLOCK', manual = r.note === 'MANUAL';
  const days = r.start != null && r.end != null ? Math.round((r.end - r.start) / 86400) + 'd' : '—';
  const since = r.since ? new Date(r.since * 1000).toLocaleDateString() : '—';
  const k = esc(r.slot_key);
  return `<tr><td>${esc(r.strategy)}</td><td><b>${esc(r.symbol)}</b></td><td>${esc(r.setup || '')}</td><td>${r.trades ?? '—'}</td>`
   + `<td class="${rgCls(r.net_r)}">${rgR(r.net_r)}</td><td class="${rgCls(r.h1_r)}">${rgR(r.h1_r)}</td><td class="${rgCls(r.h2_r)}">${rgR(r.h2_r)}</td>`
   + `<td>${days}</td><td>${chip(r.verdict || '—', RG_VERDICT_CLS[r.verdict])}</td><td>${chip((r.state || 'ALLOWED').replace(/_/g, ' '), RG_STATE_CLS[r.state || 'ALLOWED'])}${manual ? ' ' + chip('BY HAND', '') : ''}</td><td>${esc(since)}</td>`
   + `<td class="small">${lt.trades ?? 0} trades<small class="${rgCls(lt.net_r)}" style="display:block">${rgR(lt.net_r)}</small></td>`
   + `<td style="white-space:nowrap">${pending ? `<button type="button" class="button small" data-rg="approve" data-slot="${k}">Approve</button> <button type="button" class="button small" data-rg="reject" data-slot="${k}">Reject</button> ` : ''}`
   + (r.state === 'BLOCKED' || r.state === 'PROPOSED_UNBLOCK' ? `<button type="button" class="button small" data-rg="unblock" data-slot="${k}">Unblock</button>`
     : r.state === 'PROPOSED_BLOCK' ? '' : `<button type="button" class="button small" data-rg="block" data-slot="${k}">Block</button>`)
   + (manual ? ` <button type="button" class="button small" data-rg="auto" data-slot="${k}" title="Let the monthly check decide again">Auto</button>` : '') + `</td></tr>`;
 }).join('') || '<tr><td colspan="13" class="empty">No verdicts yet. The monthly check runs in the first weekend of each month; use Re-check now to run it today.</td></tr>');
}

async function validatorPost(body) {
 const res = await fetch('api/record-gate', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Dashboard-Request': 'controls' }, body: JSON.stringify(body) });
 if (!res.ok) throw Error(res.status === 409 || res.status === 400 ? await res.text() : 'HTTP ' + res.status);
 validatorData = (await res.json()).validator; renderValidator();
}
function validatorAction(body, question) {
 if (demo) { $('rg-job').textContent = 'Sample view: nothing sent.'; return; }
 if (question && !confirm(question)) return;
 validatorPost(body).catch(e => { $('rg-job').textContent = e.message; refreshValidator(); });
}
$('rg-rows').addEventListener('click', ev => {
 const b = ev.target.closest('button[data-rg]'); if (!b) return;
 const row = (validatorData?.rows || []).find(r => r.slot_key === b.dataset.slot); if (!row) return;
 const block = row.state === 'PROPOSED_BLOCK', approve = b.dataset.rg === 'approve';
 const what = `${row.strategy} · ${row.symbol}${row.setup ? ' · ' + row.setup : ''}`;
 const MANUAL_Q = {
  block: `Block ${what} by hand?

When the Validator is On, its real entries will be skipped. The monthly check will not change this until you press Auto.`,
  unblock: `Unblock ${what} by hand?

Its real entries will be allowed. The monthly check will not change this until you press Auto.`,
  auto: `Hand ${what} back to the monthly check?

It keeps its current state until the next check.` };
 if (MANUAL_Q[b.dataset.rg]) { validatorAction({ action: b.dataset.rg, slot_key: row.slot_key }, MANUAL_Q[b.dataset.rg] + `

${RG_NOTE}`); return; }
 validatorAction({ action: b.dataset.rg, slot_key: row.slot_key },
  (approve ? (block ? `Approve the BLOCK of ${what}?\n\nWhen the Validator is On, its real entries will be skipped.` : `Approve UNBLOCKING ${what}?\n\nIts real entries will be allowed again.`)
   : (block ? `Reject the block of ${what}?\n\nIt keeps trading; the proposal is held until the next monthly check.` : `Reject the unblock of ${what}?\n\nIt stays blocked until the next monthly check.`))
  + `\n\n${RG_NOTE}`);
});
$('rg-mode').addEventListener('change', () => {
 const value = $('rg-mode').value;
 const q = value === 'ON' ? 'Turn the Validator ON?\n\nApproved blocks will then stop real entries on those pairs.\n\n' + RG_NOTE
  : value === 'OFF' ? 'Turn the Validator OFF?\n\nNo entry will be checked or flagged.' : 'Set the Validator to Shadow?\n\nEntries are flagged but never stopped.';
 if (demo || !confirm(q)) { $('rg-mode').value = validatorData?.mode || 'SHADOW'; return; }
 validatorPost({ action: 'mode', value }).catch(e => { $('rg-job').textContent = e.message; refreshValidator(); });
});
$('rg-recheck').addEventListener('click', () => validatorAction({ action: 'recheck' }, 'Re-check every pair now?\n\nThis replays 12 months of history and can take a while. It places no order.'));
