// Grympha Trading Desk dashboard · js/strategies.js
// Settings → Strategies: one row per live strategy (BBMA, Confluence, ORB) and per Live Test agent trading
// live, each with a Settings popup (setups / score, pairs with lot, exits) and suggestions from Live Test,
// the Quant Agent and Market Scout (GET api/settings-advice, read-only). A popup's Save sends only what
// changed, after one confirm, through the existing endpoints (strategy-settings, pair-controls,
// bbma-tp-mode, early-exit) and api/strategy-lots for the per-strategy lot.
// Load order (dashboard.html): … settings → strategies → history … All files share one global scope.
'use strict';
let settingsAdvice=null,adviceFetched=0,adviceLoading=false,strategyListRendered='',sdCurrent=null;
const CORE_STRATEGIES={
 BBMA:{name:'BBMA',sub:'H1 context · M15 setup · M5 entry',tabs:[['bbma-setups','Setups'],['pairs','Pairs & lot'],['exit','Exit strategy']]},
 CONFLUENCE:{name:'Confluence',sub:'H4 trend · H1 alignment · M15 RSI/MACD',tabs:[['conf-score','Minimum score'],['conf-pairs','Score per pair'],['pairs','Pairs & lot'],['exit','Exit strategy']]},
 ORB:{name:'ORB Breakout-Retest',sub:'XAUUSD · M5 · range 01:00–06:00 server',tabs:[['orb-rules','Rules'],['pairs','Pairs & lot'],['exit','Exit strategy']]}};
const AGENT_TABS=[['agent','Agent'],['pairs','Lot'],['agent-exit','Exit strategy'],['agent-hours','Trading hours']];
const SRC_TAGS={LIVE_TEST:['lt','LIVE TEST'],QUANT:['qa','QUANT'],SCOUT:['ms','SCOUT'],SIGNAL:['sa','SIGNAL AGENT']};
const realAccount=()=>document.body.classList.contains('real-account');
const fmtR=v=>v==null?'—':`<span class="${v>=0?'buy':'sell'}">${v>=0?'+':''}${Number(v).toFixed(2)}R</span>`;
const srcTags=list=>(list||[]).map(k=>SRC_TAGS[k]?`<span class="src-tag ${SRC_TAGS[k][0]}">${SRC_TAGS[k][1]}</span>`:'').join('');
function advRec(r,early=true){
 if(!r||!r.n)return '<span class="muted small">no trades</span>';
 const short=early&&r.n<(settingsAdvice?.min_forward||10);
 return `${fmtR(r.avg_r)} <span class="muted small">· ${r.n}${short?' · too early':''}</span>`;
}
// One Confluence pair × score cell: forward on top, backtest below.
function advPair(cell){
 if(!cell||(!cell.forward&&!cell.quant))return '<span class="muted small">—</span>';
 return `<span class="small"><span class="src-tag lt mini">LT</span>${advRec(cell.forward)}<br><span class="src-tag qa mini">Q</span>${cell.quant?advRec(cell.quant,false):'<span class="muted small">—</span>'}</span>`;
}
function scoutCell(sym){
 const r=settingsAdvice?.scout?.[sym];if(!r)return '<span class="muted small">—</span>';
 const tone=r.regime==='TRENDING'?'good':(r.regime==='CRISIS'||r.regime==='HIGH_VOL')?'warn':'';
 const wide=(r.spread_x||0)>=2.5,trend=r.trend?String(r.trend).toLowerCase():'';
 // score first (0-100, as on the Market Scout page); spread only when clearly above usual
 return `<span title="Market Scout score 0–100${trend?' · trend '+esc(trend):''}">${r.score!=null?`<b>${esc(r.score)}</b> `:''}<span class="chip ${tone}">${esc(r.regime_name||'—')}</span></span>${(r.spread_x||0)>=1.5?` <span class="chip ${wide?'warn':''}">spread ${Number(r.spread_x).toFixed(1)}×</span>`:''}`;
}
function fetchAdvice(force){
 if(demo||!isAdminView()||adviceLoading||(!force&&Date.now()-adviceFetched<60000))return;   // suggestions: Admin only
 adviceLoading=true;adviceFetched=Date.now();
 fetch('api/settings-advice',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(j=>{
  if(!j)return;settingsAdvice=j;strategyListRendered='';
  if(data)renderStrategyList(data);
  if(sdCurrent&&$('strategy-dialog').open)renderDialogAdvice();
 }).catch(()=>{}).finally(()=>{adviceLoading=false;});
}
function strategyLot(s,owner,sym){
 const own=(s.meta.strategy_lots||{})[owner]||{},shared=s.meta.trade_controls?.pair_lots||{};
 return own[sym]!=null?{lot:own[sym],kind:'own'}:shared[sym]!=null?{lot:shared[sym],kind:'default'}:{lot:null,kind:'risk'};
}
function lotText(s,owner,syms){
 const parts=syms.map(sym=>{const l=strategyLot(s,owner,sym);return `${esc(sym)} ${l.lot!=null?l.lot:'<span class="muted">risk</span>'}`;});
 return parts.slice(0,4).join(' · ')+(parts.length>4?` <span class="muted">+${parts.length-4} more</span>`:'')||'<span class="muted">no pairs on</span>';
}
function firstTip(tips){
 const t=(tips||[])[0];return t?`<div class="sd-tip">${srcTags(t.sources)} ${esc(t.text)}</div>`:'<span class="muted small">'+(settingsAdvice?'No suggestion yet':'Loading…')+'</span>';
}
function renderStrategyList(s){
 fetchAdvice(false);
 const configs=s.meta.strategies||{},disabled=s.meta.disabled_pairs||{},agents=s.meta.agent_execution||{};
 const user=!isAdminView(),licensed=accessInfo()?.strategies||[];
 const fp=JSON.stringify([user,licensed,configs,disabled,agents,s.meta.strategy_lots,s.meta.trade_controls?.pair_lots,s.meta.strategy_settings,s.meta.demo_execution?.status,s.meta.agent_management,settingsAdvice?.generated_epoch]);
 if(fp===strategyListRendered)return;strategyListRendered=fp;
 const exec=s.meta.demo_execution||{},trading=!!exec.enabled&&exec.status==='ENABLED',st=strategySettings(s);
 const rows=[];
 for(const [k,d] of Object.entries(CORE_STRATEGIES)){
  const c=configs[k];if(!c||(user&&!licensed.includes(k)))continue;   // a User sees only their licensed strategies
  const on=(c.symbols||[]).filter(sym=>!(disabled[k]||[]).includes(sym));
  const status=c.enabled===false?'<span class="chip bad">OFF</span>':!trading?'<span class="chip warn">ANALYSIS ONLY</span>':k==='ORB'&&!st.orb.trade?'<span class="chip warn">ANALYSIS ONLY</span>':'<span class="chip good">TRADING</span>';
  rows.push(`<tr><td><b>${d.name}</b><small>${d.sub}</small></td><td><span class="chip">LIVE STRATEGY</span></td><td class="small">${lotText(s,k,on)}</td><td>${status}</td><td>${user?'<span class="muted small">—</span>':firstTip(settingsAdvice?.strategies?.[k]?.tips)}</td><td class="right"><button type="button" class="button" data-sd-open="${k}">⚙ Settings</button></td></tr>`);
 }
 for(const [id,a] of Object.entries(agents).sort((x,y)=>(x[1].symbol||'').localeCompare(y[1].symbol||''))){
  const adv=settingsAdvice?.agents?.[id],lt=adv?.live_test_status;
  const status=lt==='RUNNING'?'<span class="chip good">TRADING</span>':lt==='PAUSED'?'<span class="chip warn">PAUSED · no entries</span>':lt==='REMOVED'?'<span class="chip bad">REMOVED · no entries</span>':'<span class="chip good">ON</span>';
  rows.push(`<tr><td><b>${esc(a.label||a.strategy_id)}</b><small>Live Test agent · trading live since ${a.enabled_epoch?esc(new Date(a.enabled_epoch*1000).toLocaleDateString()):'—'}${agentListNote(id)?' · '+esc(agentListNote(id)):''}</small></td><td><span class="chip blue">PROMOTED AGENT</span>${adv?.grade?` <span class="chip">GRADE ${esc(adv.grade)}</span>`:''}</td><td class="small">${lotText(s,a.ledger,[a.symbol])}</td><td>${status}</td><td>${user?'<span class="muted small">—</span>':firstTip(adv?.tips)}</td><td class="right"><button type="button" class="button" data-sd-open="${esc(id)}">⚙ Settings</button></td></tr>`);
 }
 $('strat-rows').innerHTML=rows.join('')||'<tr><td colspan="6" class="empty">Waiting for bot data.</td></tr>';
}

// ---------------------------------------------------------------- popup
function tipList(tips,withUse){
 if(!tips?.length)return '<p class="small muted">No suggestion yet. Suggestions need Live Test trades or a Quant backtest for this strategy.</p>';
 return '<ul>'+tips.map((t,i)=>`<li>${srcTags(t.sources)} ${esc(t.text)}${withUse&&t.actions?.length&&!demo?` <button type="button" class="button use-btn" data-use-tip="${i}">Use</button>`:''}</li>`).join('')+'</ul>';
}
function currentTips(){
 if(!sdCurrent)return [];
 return CORE_STRATEGIES[sdCurrent]?settingsAdvice?.strategies?.[sdCurrent]?.tips||[]:settingsAdvice?.agents?.[sdCurrent]?.tips||[];
}
function renderDialogAdvice(){
 const tips=currentTips();
 if(!isAdminView()){$('sd-advice-top').innerHTML=$('sd-advice-all').innerHTML='';if(sdCurrent==='CONFLUENCE')renderPairScores(data,currentDialogStrategySettings());renderDialogPairs(true);return;}
 const foot='<p class="sd-src">From the Live Test forward record, Quant Agent backtests and Market Scout\'s latest hourly report'+(settingsAdvice?.scout_epoch?' · Scout report '+esc(mt5Time(settingsAdvice.scout_epoch))+' '+tzTag():'')+'. Use only fills the field; nothing changes until you Save and confirm.</p>';
 $('sd-advice-top').innerHTML=`<div class="sd-advice-box"><h3>💡 Suggestions</h3>${settingsAdvice?tipList(tips.slice(0,2),true):'<p class="small muted">Loading…</p>'}</div>`;
 $('sd-advice-all').innerHTML=`<div class="sd-advice-box"><h3>💡 Suggestions</h3>${settingsAdvice?tipList(tips,true):'<p class="small muted">Loading…</p>'}${foot}</div>`;
 const adv=settingsAdvice?.strategies||{};
 for(const el of document.querySelectorAll('[data-adv-setup]')){const v=adv.BBMA?.setups?.[el.dataset.advSetup];el.innerHTML=v?`<span class="src-tag lt mini">LT</span>${advRec(v.forward)}<br><span class="src-tag qa mini">Q</span>${v.quant?advRec(v.quant,false):'<span class="muted small">—</span>'}`:'';}
 for(const el of document.querySelectorAll('[data-adv-score]')){const v=adv.CONFLUENCE?.scores?.[el.dataset.advScore];el.innerHTML=v?`<span class="src-tag lt mini">LT</span>${advRec(v.forward)}<br><span class="src-tag qa mini">Q</span>${v.quant?advRec(v.quant,false):'<span class="muted small">—</span>'}${v.pairs_tested?` <span class="muted small">· ${v.pairs_positive}/${v.pairs_tested} pairs +</span>`:''}`:'';}
 if(sdCurrent==='CONFLUENCE')renderPairScores(data,currentDialogStrategySettings());
 renderDialogPairs(true);
}
// Confluence pair-score table keeps the popup's own (unsaved) default score, per-pair picks and own hours
// when it is redrawn (e.g. after the suggestions load). Bug 1 Dec 2026: the redraw dropped pair_hours.
function currentDialogStrategySettings(){
 const st=strategySettings(data),score=Number(document.querySelector('[name=st-score]:checked')?.value||st.confluence.min_score);
 const shown=!!document.querySelector('[data-pair-score]');
 return {...st,confluence:{...st.confluence,min_score:score,pair_scores:shown?readPairScores():st.confluence.pair_scores,
  pair_hours:shown?readPairHours():(st.confluence.pair_hours||{})}};
}
// BBMA own entry hours per pair (5 Dec 2026): shown in PC time, stored in MT5 server time; ticked = own hours.
function bbmaHoursCell(sym,h,keep){
 const on=keep?keep.on:!!h,start=keep?.start||twServerToLocal(h?.start||'10:00'),end=keep?.end||twServerToLocal(h?.end||'19:00'),dis=demo?'disabled':'';
 return `<td class="pair-hours" style="white-space:nowrap"><label><input type="checkbox" data-bh-on="${esc(sym)}" ${on?'checked':''} ${dis} aria-label="${esc(sym)} own BBMA hours"> own</label> <input type="time" data-bh-start="${esc(sym)}" value="${esc(start)}" ${dis} style="width:7.5em" aria-label="${esc(sym)} BBMA hours from"> – <input type="time" data-bh-end="${esc(sym)}" value="${esc(end)}" ${dis} style="width:7.5em" aria-label="${esc(sym)} BBMA hours to"></td>`;
}
// The BBMA own hours from the pairs table when it is shown (BBMA popup), else the saved ones.
function readBbmaPairHours(){
 const boxes=[...document.querySelectorAll('[data-bh-on]')];
 if(!boxes.length)return {...((strategySettings(data).bbma||{}).pair_hours||{})};
 return Object.fromEntries(boxes.filter(el=>el.checked).map(el=>{const p=el.dataset.bhOn;
  return [p,{start:twLocalToServer(document.querySelector(`[data-bh-start="${CSS.escape(p)}"]`)?.value||'00:00'),end:twLocalToServer(document.querySelector(`[data-bh-end="${CSS.escape(p)}"]`)?.value||'00:00')}];}));
}
function renderDialogPairs(keepInputs){
 const s=data;if(!s||!sdCurrent)return;
 const prev={};
 if(keepInputs)for(const el of document.querySelectorAll('#sd-pair-rows [data-sd-lot]')){const box=document.querySelector(`#sd-pair-rows [data-sd-pair="${CSS.escape(el.dataset.sdLot)}"]`);prev[el.dataset.sdLot]={on:box?box.checked:true,lot:el.value};}
 const core=CORE_STRATEGIES[sdCurrent],agent=core?null:(s.meta.agent_execution||{})[sdCurrent];
 const owner=core?sdCurrent:agent?.ledger,syms=core?(s.meta.strategies?.[sdCurrent]?.symbols||[]):[agent?.symbol].filter(Boolean);
 const disabled=(s.meta.disabled_pairs||{})[sdCurrent]||[],adv=settingsAdvice?.strategies?.[sdCurrent];
 $('sd-pairs-note').textContent=core?'Tick a pair to let this strategy trade it, and set its lot for this strategy only.':'A promoted agent trades one pair. Set its lot here; blank = default lot by pair, else risk-based sizing.';
 const bh=sdCurrent==='BBMA',bhrs=bh?((strategySettings(s).bbma||{}).pair_hours||{}):{};
 if(keepInputs&&bh)for(const el of document.querySelectorAll('#sd-pair-rows [data-bh-on]')){const p=el.dataset.bhOn;(prev[p]=prev[p]||{}).hours={on:el.checked,start:document.querySelector(`[data-bh-start="${CSS.escape(p)}"]`)?.value,end:document.querySelector(`[data-bh-end="${CSS.escape(p)}"]`)?.value};}
 document.querySelector('[data-sd-pane="pairs"] thead tr').innerHTML=core?`<th>Pair</th><th>On</th><th>Lot</th><th>Live Test · forward</th><th>Quant · backtest</th><th>Market Scout</th>${bh?`<th title="Ticked: this pair opens new BBMA entries only inside these hours, instead of the BBMA trade window">Own hours <span class="muted small">(MT5${esc(twZoneLabel())})</span></th>`:''}`:'<th>Pair</th><th>Lot</th><th>Live Test · forward</th><th>Quant · backtest</th><th>Market Scout</th>';
 $('sd-pair-rows').innerHTML=syms.map(sym=>{
  const l=strategyLot(s,owner,sym),own=l.kind==='own'?l.lot:'',p=prev[sym];
  const on=p?p.on:!disabled.includes(sym),val=p?p.lot:own;
  let fwd,qnt,note='';
  if(!core){fwd=settingsAdvice?.agents?.[sdCurrent]?.forward;qnt=settingsAdvice?.agents?.[sdCurrent]?.quant;}
  else if(sdCurrent==='CONFLUENCE'){const a=adv?.pairs?.[sym],sc=a?.live_score;fwd=a?.scores?.[sc]?.forward;qnt=a?.scores?.[sc]?.quant;note=sc?` <span class="muted small">at ${sc}/5</span>`:'';}
  else{fwd=adv?.pairs?.[sym]?.forward;qnt=adv?.pairs?.[sym]?.quant;}
  const placeholder=l.kind==='default'?`default ${l.lot}`:'risk %';
  return `<tr><td><b>${esc(sym)}</b></td>${core?`<td><input type="checkbox" class="sd-toggle" data-sd-pair="${esc(sym)}" ${on?'checked':''} ${demo?'disabled':''} aria-label="${esc(sym)} on for ${esc(sdCurrent)}"></td>`:''}<td><input type="number" class="sd-lot" data-sd-lot="${esc(sym)}" min="0.00000001" max="100" step="any" value="${esc(val??'')}" placeholder="${esc(placeholder)}" ${demo?'disabled':''} aria-label="${esc(sym)} lot"></td><td>${advRec(fwd)}${note}</td><td>${qnt?advRec(qnt,false):'<span class="muted small">—</span>'}</td><td>${scoutCell(sym)}</td>${bh?bbmaHoursCell(sym,bhrs[sym],p?.hours):''}</tr>`;
 }).join('')||'<tr><td colspan="6" class="small">No configured pairs.</td></tr>';
 mytHints($('sd-pair-rows'));
}
function renderAgentInfo(id){
 const a=(data.meta.agent_execution||{})[id]||{},adv=settingsAdvice?.agents?.[id]||{},cfg=adv.config||{};
 const keys=Object.entries(cfg).filter(([,v])=>v!==null&&typeof v!=='object').slice(0,14);
 $('sd-agent-info').innerHTML=`<div class="sd-grid"><div class="sd-card"><h3>Record</h3><p class="small">Live Test ${advRec(adv.forward)}<br>Quant ${adv.quant?advRec(adv.quant,false)+` <span class="muted small">· ${adv.quant.days} days · ${esc(adv.quant.verdict||'')}</span>`:'<span class="muted small">no backtest</span>'}<br>Signal Agent grade ${adv.grade?`<b>${esc(adv.grade)}</b>`:'<span class="muted small">—</span>'}</p></div>`+
  `<div class="sd-card"><h3>Trade live</h3><p class="small">${esc(a.label||'')} · ${esc(a.symbol||'')} · Live Test ${esc(adv.live_test_status||'—')}</p><button type="button" class="button" id="sd-agent-off" ${demo?'disabled':''}>Stop trading live</button><p class="small muted">The agent keeps running in Live Test. An open live trade keeps copying the simulation until it closes.</p></div></div>`+
  `<div class="sd-card"><h3>Strategy rules · read-only</h3><p class="small muted">The rules come from the agent's Live Test version. To change them, test a new version in Live Test first.</p><p class="small sd-config">${keys.map(([k,v])=>`<span>${esc(k)} <b>${esc(v)}</b></span>`).join('')||'—'}</p></div>`;
 renderAgentMgmt(id);
}
// Per-agent settings (meta agent_management): own break-even / trailing (else the dashboard's Account &
// risk) and own trading hours (window, MT5 server time; shown in local PC time like the strategies').
const agentEntry=id=>(data?.meta?.agent_management||{})[id]||null;
const agentMgmt=id=>{const e=agentEntry(id);return e&&'trailing' in e?{breakeven_r:e.breakeven_r??null,trailing:!!e.trailing}:null;};
const agentWindow=id=>agentEntry(id)?.window||null;
const agentStop=id=>agentEntry(id)?.stop_points??null;
function mgmtText(m){return m?`${m.breakeven_r?'break-even at '+m.breakeven_r+'R':'no break-even'} · ${m.trailing?'trailing':'no trailing'}`:'dashboard break-even / trailing';}
function hoursText(w){return w?.enabled&&w.start!==w.end?`trading ${twServerToLocal(w.start)}–${twServerToLocal(w.end)}`:'24 hours';}
function stopText(p){return p?`fixed ${p}-point stop`:"agent's own stop";}
function agentListNote(id){return [agentMgmt(id)&&mgmtText(agentMgmt(id)),agentStop(id)&&stopText(agentStop(id)),agentWindow(id)?.enabled&&hoursText(agentWindow(id))].filter(Boolean).join(' · ');}
function renderAgentHours(id){
 const w=agentWindow(id)||{enabled:false,start:'00:00',end:'00:00'};
 $('sd-hours-on').checked=!!w.enabled;$('sd-hours-start').value=twServerToLocal(w.start);$('sd-hours-end').value=twServerToLocal(w.end);
 for(const k of ['sd-hours-on','sd-hours-start','sd-hours-end'])$(k).disabled=demo;
 $('sd-hours-zone').textContent=twZoneLabel();
 mytHints($('sd-hours-start').parentElement.parentElement);
}
function readAgentWindow(){
 const w={enabled:$('sd-hours-on').checked,start:twLocalToServer($('sd-hours-start').value||'00:00'),end:twLocalToServer($('sd-hours-end').value||'00:00')};
 return w.enabled||agentWindow(sdCurrent)?w:null;
}
function renderAgentMgmt(id){
 renderAgentHours(id);
 const m=agentMgmt(id),tc=data?.meta?.trade_controls||{};
 for(const r of document.querySelectorAll('[name=sd-mgmt]')){r.checked=r.value===(m?'custom':'dashboard');r.disabled=demo;}
 $('sd-mgmt-be').value=m?.breakeven_r??'';$('sd-mgmt-trail').checked=!!m?.trailing;
 $('sd-mgmt-be').disabled=$('sd-mgmt-trail').disabled=demo||!m;
 $('sd-stop-pts').value=agentStop(id)??'';$('sd-stop-pts').disabled=demo;
 $('sd-mgmt-note').textContent=`Dashboard now: trailing ${tc.trailing_enabled?`from ${tc.trailing_start_r}R, ${tc.trailing_distance_r}R behind`:'off'} · break-even offset ${tc.breakeven_offset_points??0} points. The simulation and the live trade both follow this; it applies to new entries.`;
}
function readAgentMgmt(){
 if(document.querySelector('[name=sd-mgmt]:checked')?.value!=='custom')return null;
 const v=$('sd-mgmt-be').value.trim();
 return {breakeven_r:v===''?null:Number(v),trailing:$('sd-mgmt-trail').checked};
}
function showTab(key){
 for(const b of document.querySelectorAll('#sd-tabs button'))b.classList.toggle('on',b.dataset.sdTab===key);
 for(const p of document.querySelectorAll('[data-sd-pane]'))p.hidden=p.dataset.sdPane!==key;
 $('sd-advice-top').hidden=key==='advice'||key!==document.querySelector('#sd-tabs button')?.dataset.sdTab;
}
function openStrategy(id){
 const s=data;if(!s)return;
 const core=CORE_STRATEGIES[id],agent=core?null:(s.meta.agent_execution||{})[id];
 if(!core&&!agent)return;
 sdCurrent=id;
 strategyDirty=false;renderStrategySettings(s);strategyDirty=true;   // start from the saved values; keep edits while open
 $('sd-eyebrow').textContent=core?'LIVE STRATEGY · SETTINGS':'PROMOTED LIVE TEST AGENT · SETTINGS';
 $('sd-title').textContent=core?core.name:(agent.label||agent.strategy_id);
 $('sd-sub').textContent=core?core.sub:`${agent.symbol} · trades live with the same checks as the strategies`;
 const tabs=[...(core?core.tabs:AGENT_TABS),...(isAdminView()?[['advice','💡 Suggestions']]:[])];
 $('sd-tabs').innerHTML=tabs.map(([k,n])=>`<button type="button" role="tab" data-sd-tab="${k}">${n}</button>`).join('');
 for(const el of document.querySelectorAll('[data-sd-only]'))el.hidden=el.dataset.sdOnly!==id;
 if(!core)renderAgentInfo(id);
 $('sd-pair-rows').innerHTML='';renderDialogPairs(false);
 renderDialogAdvice();
 $('sd-message').textContent=realAccount()?'⚠ REAL account: changes apply to new entries after you confirm.':'Changes apply to new entries after you confirm.';
 $('sd-save').textContent='Save '+(core?core.name:'agent');$('sd-save').disabled=demo;
 lockStrategyDialogForUser(id);
 showTab(tabs[0][0]);
 $('strategy-dialog').showModal();
 fetchAdvice(false);
}
// A licensed User changes only pairs on/off, lots and (Confluence) score and own hours per pair; the rest
// is shown greyed (the server also refuses it, dashboard_access.user_strategy_settings / user_pairs).
const USER_STRATEGY_FIELDS='[data-pair-score],[data-ph-on],[data-ph-start],[data-ph-end],[data-bh-on],[data-bh-start],[data-bh-end],[data-sd-pair],[data-sd-lot]';
function lockStrategyDialogForUser(id){
 // A Live Test variant's exits, stop and hours are fixed in its config (the server refuses changes); lot stays.
 // shortcut: detects a variant by its label suffix, switch to a config flag if agent_execution starts carrying config
 const lbl=((data?.meta?.agent_execution||{})[id]||{}).label||'';
 if(!CORE_STRATEGIES[id]&&lbl.includes(' · variant: '))
  for(const el of $('strategy-dialog').querySelectorAll('[name=sd-mgmt],#sd-mgmt-be,#sd-mgmt-trail,#sd-stop-pts,#sd-hours-on,#sd-hours-start,#sd-hours-end')){el.disabled=true;el.title='Set by this variant';}
 if(isAdminView())return;
 const dlg=$('strategy-dialog');
 const agent=!CORE_STRATEGIES[id],ownAgent=agent&&!(accessInfo()?.agents||[]).includes(id),follow=accessInfo()?.follow_admin===true,mine=follow||agent?'[data-sd-lot]':USER_STRATEGY_FIELDS;   // follow Admin or an agent: lot only
 for(const el of dlg.querySelectorAll('input,select,textarea'))if(!el.matches(mine)){el.disabled=true;el.title='Set by Admin';}
 for(const b of dlg.querySelectorAll('[data-use-tip],[data-use-score]'+(ownAgent?'':',#sd-agent-off')))b.hidden=true;
 $('sd-message').textContent=ownAgent?'You switched this agent live. You can set its lot (Lot tab) or stop it (Agent tab).':agent?'This agent trades for you with the rules, exits and hours Admin set. You can set its lot (Lot tab); blank = your default lot for the pair.':follow?'Your settings follow Admin. You can set the lot per pair (Pairs & lot); everything else is set by Admin.':`Greyed settings are set by Admin. You can switch pairs on or off and set lots${id==='CONFLUENCE'?', and the score and own hours per pair (Score per pair)':id==='BBMA'?', and own hours per pair':''}; until you change them, Admin's choices apply.`;
}
function closeStrategy(){if($('strategy-dialog').open)$('strategy-dialog').close();}
$('strategy-dialog').addEventListener('close',()=>{sdCurrent=null;strategyDirty=false;if(data)renderStrategySettings(data);});
$('strat-rows').addEventListener('click',e=>{const b=e.target.closest('[data-sd-open]');if(b)openStrategy(b.dataset.sdOpen);});
$('strategy-dialog').addEventListener('click',async e=>{
 if(e.target.closest('[data-sd-close]'))return closeStrategy();
 const t=e.target.closest('[data-sd-tab]');if(t)return showTab(t.dataset.sdTab);
 const u=e.target.closest('[data-use-tip]');if(u){applyTip(currentTips()[Number(u.dataset.useTip)]);u.textContent='Filled ✓';return;}
 const ps=e.target.closest('[data-use-score]');if(ps){const sel=document.querySelector(`[data-pair-score="${CSS.escape(ps.dataset.useScore)}"]`);if(sel){sel.value=ps.dataset.score;sel.closest('tr')?.classList.add('own');}ps.textContent='Filled ✓';return;}
 if(e.target.id==='sd-agent-off'){
  const a=(data?.meta?.agent_execution||{})[sdCurrent]||{};
  if(!confirm(`Stop live trading for ${a.label||'this agent'} · ${a.symbol||''}?\n\nNo new live entries. An open live trade keeps copying the simulation until it closes. The agent keeps running in Live Test.`))return;
  try{e.target.disabled=true;await setAgentLive(sdCurrent,false);closeStrategy();$('strategy-source').textContent='Stopped: the agent no longer opens live trades.';}
  catch(err){e.target.disabled=false;$('sd-message').textContent='Not changed: '+err.message;}
  return;
 }
 if(e.target.id==='sd-save')return saveStrategy();
});
$('strategy-dialog').addEventListener('change',e=>{
 if(e.target.name==='st-score'){for(const o of document.querySelectorAll('[data-pair-score] option[value=""]'))o.textContent=`Default (${e.target.value}/5)`;}
 if(e.target.dataset.pairScore)e.target.closest('tr')?.classList.toggle('own',e.target.value!=='');
 if(e.target.name==='sd-mgmt')$('sd-mgmt-be').disabled=$('sd-mgmt-trail').disabled=demo||e.target.value!=='custom';
});
// "Use" fills the popup fields only; nothing is saved here.
function applyTip(tip){
 for(const a of tip?.actions||[]){
  if(a.kind==='pair_off'){const el=document.querySelector(`#sd-pair-rows [data-sd-pair="${CSS.escape(a.symbol)}"]`);if(el)el.checked=false;}
  else if(a.kind==='setup_off'){const id={csa_reentry:'st-csa',momentum_reentry:'st-mom',mhv:'st-mhv'}[a.setup];if(id)$(id).checked=false;}
  else if(a.kind==='min_score'){const r=document.querySelector(`[name=st-score][value="${a.score}"]`);if(r){r.checked=true;r.dispatchEvent(new Event('change',{bubbles:true}));}}
  else if(a.kind==='pair_score'){const sel=document.querySelector(`[data-pair-score="${CSS.escape(a.symbol)}"]`);if(sel){sel.value=String(a.score);sel.closest('tr')?.classList.add('own');}}
 }
}
async function postJSON(path,body){
 const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Request':'controls'},body:JSON.stringify(body)});
 if(!r.ok)throw Error(r.status===404?'Restart the dashboard to enable this (v1.47 backend).':r.status===403?'Open the dashboard at http://127.0.0.1:8765 to change settings.':((await r.text())||'HTTP '+r.status));
}
async function saveStrategy(){
 const id=sdCurrent,s=data;if(!id||!s)return;
 if(demo){$('sd-message').textContent='Sample view: settings are not sent or saved.';return;}
 const core=CORE_STRATEGIES[id],agent=core?null:(s.meta.agent_execution||{})[id];
 const changes=[],posts=[];let turningOnExit=false;
 if(core){
  const body=strategySettingsBody();
  if(!body.bbma.csa_reentry&&!body.bbma.momentum_reentry&&!body.bbma.mhv){showTab('bbma-setups');$('sd-message').textContent='Keep at least one BBMA setup on (or switch BBMA pairs off in Pairs & lot).';return;}
  const badHours=Object.entries(body.confluence.pair_hours||{}).find(([,h])=>h.start===h.end);
  if(badHours){showTab('conf-pairs');$('sd-message').textContent=`${badHours[0]}: own hours From and To must differ (or untick "own").`;return;}
  const badB=Object.entries(body.bbma.pair_hours||{}).find(([,h])=>h.start===h.end);
  if(badB){showTab('pairs');$('sd-message').textContent=`${badB[0]}: BBMA own hours From and To must differ (or untick "own").`;return;}
  const ch=strategySettingsChanges(body);
  if(ch.length){changes.push(...ch);posts.push(['api/strategy-settings',body]);}
  if(id==='BBMA'){const mode=$('bbma-tp-mode').value,cur=s.meta.bbma_tp_mode||'existing';if(mode!==cur){changes.push(`• BBMA take-profit mode: ${cur} → ${mode}`);posts.push(['api/bbma-tp-mode',{mode}]);}}
  const ee=s.meta.auto_early_exit,curEE=k=>ee===true||ee?.[k]===true;
  const exits=Object.fromEntries(['BBMA','CONFLUENCE','ORB'].map(k=>[k,k===id?$('auto-early-exit-'+k.toLowerCase()).checked:curEE(k)]));
  if(exits[id]!==curEE(id)){changes.push(`• ${core.name} early exit: ${curEE(id)?'Auto Exit':'Review only'} → ${exits[id]?'Auto Exit':'Review only'}`);posts.push(['api/early-exit',exits]);turningOnExit=exits[id];}
  const off=[...document.querySelectorAll('#sd-pair-rows [data-sd-pair]')].filter(el=>!el.checked).map(el=>el.dataset.sdPair);
  const was=(s.meta.disabled_pairs||{})[id]||[];
  if(off.slice().sort().join()!==was.slice().sort().join()){
   for(const sym of [...new Set([...was,...off])].sort())if(was.includes(sym)!==off.includes(sym))changes.push(`• ${core.name} ${sym}: ${was.includes(sym)?'OFF':'ON'} → ${off.includes(sym)?'OFF':'ON'}`);
   posts.push(['api/pair-controls',Object.fromEntries(['BBMA','CONFLUENCE','ORB'].map(k=>[k,k===id?off:((s.meta.disabled_pairs||{})[k]||[])]))]);
  }
 }
 if(!core){
  const m=readAgentMgmt(),cur=agentMgmt(id);
  if(m&&m.breakeven_r!=null&&!(m.breakeven_r>0&&m.breakeven_r<=20)){showTab('agent-exit');$('sd-message').textContent='Break-even must be above 0R and up to 20R (blank = none).';return;}
  const w=readAgentWindow(),curW=agentWindow(id);
  if(w&&w.enabled&&w.start===w.end){showTab('agent-hours');$('sd-message').textContent='Trading hours: From and To must differ (or switch the hours OFF).';return;}
  const sv=$('sd-stop-pts').value.trim(),stop=sv===''?null:Number(sv),curStop=agentStop(id);
  if(stop!==null&&!(Number.isFinite(stop)&&stop>=1&&stop<=1000000)){showTab('agent-exit');$('sd-message').textContent='Fixed stop must be 1 to 1,000,000 points (blank = the agent\'s own stop).';return;}
  const exitsChanged=JSON.stringify(m)!==JSON.stringify(cur),hoursChanged=JSON.stringify(w)!==JSON.stringify(curW&&{enabled:curW.enabled,start:curW.start,end:curW.end});
  const stopChanged=Number(stop||0)!==Number(curStop||0);
  if(exitsChanged)changes.push(`• Break-even / trailing: ${mgmtText(cur)} → ${mgmtText(m)}`);
  if(stopChanged)changes.push(`• Stop loss: ${stopText(curStop)} → ${stopText(stop)}`);
  if(hoursChanged)changes.push(`• Trading hours: ${hoursText(curW)} → ${hoursText(w)}`);
  if(exitsChanged||hoursChanged||stopChanged){
   const body={...(m||{}),...(w?{window:w}:{}),...(stop?{stop_points:stop}:{})};
   posts.push(['api/agent-management',{agent_id:id,management:Object.keys(body).length?body:null}]);
  }
 }
 const owner=core?id:agent?.ledger;
 if(!owner){$('sd-message').textContent='This agent has no live ledger yet. Switch it on again from its Live Test card.';return;}
 const lots={};
 for(const el of document.querySelectorAll('#sd-pair-rows [data-sd-lot]')){
  const v=el.value.trim();if(v==='')continue;const n=Number(v);
  if(!Number.isFinite(n)||n<=0||n>100){showTab('pairs');el.focus();$('sd-message').textContent=`Lot for ${el.dataset.sdLot} must be a number above 0 and up to 100.`;return;}
  lots[el.dataset.sdLot]=n;
 }
 const curLots=(s.meta.strategy_lots||{})[owner]||{};
 const lotKeys=[...new Set([...Object.keys(curLots),...Object.keys(lots)])].sort();
 if(lotKeys.some(k=>Number(curLots[k])!==Number(lots[k])&&!(curLots[k]==null&&lots[k]==null))){
  for(const k of lotKeys)if(Number(curLots[k])!==Number(lots[k])&&!(curLots[k]==null&&lots[k]==null))changes.push(`• ${core?core.name:'Agent'} ${k} lot: ${curLots[k]??'default'} → ${lots[k]??'default'}`);
  posts.push(['api/strategy-lots',{strategy:owner,lots}]);
 }
 if(!changes.length){$('sd-message').textContent='No changes.';return;}
 const title=core?core.name:(agent.label||'agent');
 if(!confirm(`Save ${title} settings?\n\n${changes.join('\n')}\n\nApplies to NEW entries. Open positions keep their plan.`+(turningOnExit?'\n\nAuto Early Exit will CLOSE the remaining bot-owned position after a confirmed M15 reversal.':'')+(realAccount()?'\n\n⚠ This is a REAL account.':''))){$('sd-message').textContent='Not saved. Nothing was sent.';return;}
 const btn=$('sd-save');btn.disabled=true;let done=0;
 try{
  for(const [path,body] of posts){await postJSON(path,body);done++;}
  strategyDirty=false;closeStrategy();
  $('strategy-source').textContent=`Saved ${title}: ${changes.length} change${changes.length>1?'s':''}. The bot uses it from its next check.`;
  strategyListRendered='';await refresh();fetchAdvice(true);
 }catch(err){
  $('sd-message').textContent=`Not saved: ${err.message}`+(done?` (${done} of ${posts.length} parts were saved; reopen to check)`:'');
 }finally{btn.disabled=false;}
}
