// Grympha Trading Desk dashboard · js/settings.js
// Settings page: account & risk controls, strategy setup fields (shown in the strategy popups, js/strategies.js), news, Telegram.
// Load order (dashboard.html): core → overview → charts → settings → history → research → alerts → equity → app. All files share one global scope.
'use strict';
let controlsDirty=false;
function controlChanges(cur,next){
 const names={max_positions:'Trade limit (positions + orders)',risk_enabled:'Risk-based lot sizing',risk_percent:'Risk per trade %',partial_enabled:'Partial close at TP1',partial_percent:'Partial close volume %',breakeven_enabled:'Break-even at TP1',breakeven_offset_points:'BE offset (points)',trailing_enabled:'Trailing SL',trailing_start_r:'Trailing start (R)',trailing_distance_r:'Trailing distance (R)',daily_target:'Daily profit target',daily_loss:'Daily loss limit',daily_target_step:'Auto increase amount',daily_target_steps:'Auto increase times',daily_target_breakeven:'Stop at breakeven after the target'};
 const show=v=>v===true?'ON':v===false?'OFF':v==null||v===''?'—':String(v);
 const out=[];
 for(const k of controlKeys){if(!(k in cur))continue;const a=cur[k],b=next[k];if(typeof b==='boolean'?!!a!==b:Number(a)!==Number(b))out.push(`• ${names[k]||k}: ${show(a)} → ${show(b)}`);}
 const ol=cur.pair_lots||{},nl=next.pair_lots||{};
 for(const sym of [...new Set([...Object.keys(ol),...Object.keys(nl)])].sort())if(Number(ol[sym])!==Number(nl[sym])&&!(ol[sym]==null&&nl[sym]==null))out.push(`• ${sym} fixed lot: ${ol[sym]??'auto'} → ${nl[sym]??'auto'}`);
 const ow=cur.trade_windows||{},nw=next.trade_windows||{};
 for(const s of ['BBMA','CONFLUENCE','ORB']){const a=ow[s]||{},b=nw[s]||{},as=a.enabled?`${twServerToLocal(a.start)}–${twServerToLocal(a.end)}`:'OFF',bs=b.enabled?`${twServerToLocal(b.start)}–${twServerToLocal(b.end)}`:'OFF';if(as!==bs)out.push(`• ${s} trade window (MT5 time): ${as} → ${bs}`);}
 return out;
}
const controlKeys=['max_positions','risk_enabled','risk_percent','partial_enabled','partial_percent','breakeven_enabled','breakeven_offset_points','trailing_enabled','trailing_start_r','trailing_distance_r','daily_target','daily_loss','daily_target_step','daily_target_steps','daily_target_breakeven'];
function renderControls(s){
 if(controlsDirty)return;
 const c={daily_target:0,daily_loss:0,daily_target_step:0,daily_target_steps:0,daily_target_breakeven:true,...(s.meta.trade_controls||{max_positions:s.meta.demo_execution?.max_positions??6,risk_enabled:false,risk_percent:.5,partial_enabled:false,partial_percent:50,breakeven_enabled:false,breakeven_offset_points:0,trailing_enabled:false,trailing_start_r:1,trailing_distance_r:1})};   // daily_target: older saved controls have none (= off)
 for(const k of controlKeys){const v=k==='max_positions'?(c.max_positions??s.meta.demo_execution?.max_positions??6):c[k];if(typeof v==='boolean')$(k).checked=v;else $(k).value=v;}
 const lots=c.pair_lots||{},strategies=data?.meta?.strategies||{};
 const symbols=[...new Set([...Object.values(strategies).flatMap(x=>x.symbols||[]),...(data?.meta?.symbols||[]),...Object.keys(lots)])];
 $('pair-lots').innerHTML=symbols.map(sym=>`<label>${esc(sym)}<input data-pair-lot="${esc(sym)}" aria-label="${esc(sym)} default lot" type="number" min="0.00000001" max="100" step="any" placeholder="Use global settings" value="${lots[sym]??''}"></label>`).join('');
 renderTradeWindows(c);
 const g=s.meta.daily_target_state;   // today's bot P/L against the target (daily_target.py)
 if($('daily-target-status'))$('daily-target-status').textContent=g&&g.total!=null?(g.hit?`${g.reason==='loss'?(g.steps_done&&g.breakeven!==false?'Back to breakeven after the target':'Loss limit'):'Target'} reached today (${Number(g.hit_total).toFixed(2)} ${g.currency||''}): ${g.reason!=='loss'&&g.step>0&&Number(g.goal)<Number(g.top??Number(g.target)+g.step*g.steps)?'trades closing, then trading resumes for the next target.':'trading stopped until MT5 midnight.'}`:`Today so far: ${Number(g.total).toFixed(2)} ${g.currency||''} (closed ${Number(g.realised).toFixed(2)}, open ${Number(g.floating).toFixed(2)})${g.goal&&g.steps_done?`; next target ${Number(g.goal).toFixed(2)} (top ${Number(g.top??Number(g.target)+g.step*g.steps)}),${g.breakeven===false?' loss limit unchanged':' stop at breakeven (0)'}`:''}.`):'';
}
const WINDOW_STRATEGIES=['BBMA','CONFLUENCE','ORB'];
// Trade windows are STORED and ENFORCED in MT5 server (broker) time; the UI shows the
// viewer's local PC time. Conversion only: the bot's enforcement is unchanged.
// delta = minutes to ADD to a server time to get local PC time.
const twDelta=()=>0; // v1.59 the dashboard shows MT5 server time everywhere, so no conversion
function twHhmmToMin(t){const p=String(t||'00:00').split(':');return(((Number(p[0])||0)*60+(Number(p[1])||0))%1440+1440)%1440;}
function twMinToHhmm(m){m=((m%1440)+1440)%1440;return String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0');}
const twServerToLocal=t=>twMinToHhmm(twHhmmToMin(t)+twDelta());
const twLocalToServer=t=>twMinToHhmm(twHhmmToMin(t)-twDelta());
// Hint beside every hours box: the box holds MT5 server time; the hint shows that time on the viewer's PC clock (MYT here).
function twPcHint(t){const m=((twHhmmToMin(t)-(data?.meta?.tick_offset||0)*60-new Date().getTimezoneOffset())%1440+1440)%1440,h=Math.floor(m/60);
 return `${h%12||12}:${String(m%60).padStart(2,'0')} ${h<12?'AM':'PM'} ${-new Date().getTimezoneOffset()===480?'MYT':'your time'}`;}
function mytHints(root=document){for(const el of root.querySelectorAll('input[type=time]')){let s=el.nextElementSibling;
 if(!s?.classList.contains('myt-hint')){s=document.createElement('small');s.className='myt-hint muted';s.style.marginLeft='.3em';el.after(s);}
 const t=el.value?'= '+twPcHint(el.value):'';if(s.textContent!==t)s.textContent=t;}}
document.addEventListener('input',e=>{if(e.target.matches?.('input[type=time]'))mytHints(e.target.parentElement);});
function twZoneLabel(){const bh=data?.meta?.tick_offset||0;return `, UTC${bh>=0?'+':''}${bh}`;}
function renderTradeWindows(c){
 const target=$('trade-windows');if(!target)return;
 const w=c.trade_windows||{};
 const note=$('tw-zone-note');if(note)note.textContent=twZoneLabel();
 target.innerHTML=WINDOW_STRATEGIES.map(s=>{const x=w[s]||{enabled:false,start:'00:00',end:'00:00'};
  return `<div class="trade-window-row"><label class="tw-strategy"><input type="checkbox" data-tw-enabled="${s}" ${x.enabled?'checked':''} ${demo?'disabled':''}> <b>${s}</b></label><label>From<input type="time" data-tw-start="${s}" value="${esc(twServerToLocal(x.start||'00:00'))}" ${demo?'disabled':''}></label><label>To<input type="time" data-tw-end="${s}" value="${esc(twServerToLocal(x.end||'00:00'))}" ${demo?'disabled':''}></label></div>`;}).join('');
 mytHints(target);
 if(typeof lockFollowAdmin==='function')lockFollowAdmin();
}
function readTradeWindows(){
 return Object.fromEntries(WINDOW_STRATEGIES.map(s=>[s,{enabled:document.querySelector(`[data-tw-enabled="${s}"]`)?.checked||false,start:twLocalToServer(document.querySelector(`[data-tw-start="${s}"]`)?.value||'00:00'),end:twLocalToServer(document.querySelector(`[data-tw-end="${s}"]`)?.value||'00:00')}]));
}
function renderNews(s){
 const n=s.meta.news_filter,health=$('news-health'),body=$('news-events');
 health.title=n?`${n.provider||'Calendar'} · ${n.fetched_epoch?'Last fetched '+date(n.fetched_epoch,true):'Not loaded'}`:'Calendar not loaded';
 if(!n){health.textContent='UNAVAILABLE';body.textContent='Calendar unavailable';return;}
 if(!n.enabled){health.textContent='DISABLED';body.textContent='News filter disabled';return;}
 const stale=n.error||!n.fetched_epoch||now()-n.fetched_epoch>900||(n.updated_epoch&&now()-n.updated_epoch>180)||s.bot_online===false||!apiOnline||paused;
 if(stale){health.textContent='UNAVAILABLE';body.textContent='Calendar unavailable';return;}
 const offset=n.day_offset_minutes??480,day=Math.floor((now()+offset*60)/86400);
 const symbols=Object.keys(n.symbols||{}),watched=new Set();
 for(const symbol of symbols){const match=symbol.toUpperCase().match(/(XAU|USD|EUR|GBP|JPY|AUD|CAD|CHF|NZD)(USD|EUR|GBP|JPY|AUD|CAD|CHF|NZD)/);if(match)for(const c of match.slice(1))if(c!=='XAU')watched.add(c);}
 const seen=new Set();
 const events=(n.events||[]).filter(e=>Number.isFinite(e.epoch)&&Math.floor((e.epoch+offset*60)/86400)===day&&(!watched.size||watched.has(e.currency))).sort((a,b)=>a.epoch-b.epoch).filter(e=>{const key=[e.currency,e.title,e.epoch].join('|');if(seen.has(key))return false;seen.add(key);return true;});
 health.textContent=events.length?`${events.length} TODAY`:'NO NEWS TODAY';
 if(!events.length){body.textContent='No news today';return;}
 const mt5=(s.meta.tick_offset??2)*60,clock=epoch=>new Date((epoch+mt5*60)*1000).toISOString().slice(11,16),zone='MT5';
 body.innerHTML=events.map(e=>`<p class="small"><b>${e.estimated_time?'Time TBC':clock(e.epoch)+' '+zone}</b> · ${esc(e.currency)} · ${esc(e.title)}</p>`).join('');
}
$('controls-form').oninput=()=>{controlsDirty=true;};
$('controls-form').onsubmit=async e=>{e.preventDefault();if(demo){$('controls-message').textContent='Sample view: settings are not sent or saved.';return;}const body={};for(const k of controlKeys)body[k]=$(k).type==='checkbox'?$(k).checked:Number($(k).value);body.pair_lots=Object.fromEntries([...document.querySelectorAll('[data-pair-lot]')].filter(el=>el.value.trim()!=='').map(el=>[el.dataset.pairLot,Number(el.value)]));body.trade_windows=readTradeWindows();const changes=controlChanges(data?.meta?.trade_controls||{},body);if(changes.length&&!confirm('Save these trading changes?\n\n'+changes.join('\n')+'\n\nApplies to NEW entries (management also to open bot positions).'+(document.body.classList.contains('real-account')?'\n\n⚠ This is a REAL account.':''))){$('controls-message').textContent='Not saved. No changes were sent.';return;}try{const r=await fetch('api/controls',{method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Request':'controls'},body:JSON.stringify(body)});if(!r.ok)throw Error('HTTP '+r.status+(r.status===501?' · Backend outdated. Install complete v1.9 package.':r.status===403?' · Open dashboard using http://127.0.0.1:8765.':''));controlsDirty=false;$('controls-message').textContent='Saved. Management applies next broker loop; pair lots and risk sizing apply to new entries. Existing positions and pending orders unchanged.';await refresh();}catch(error){$('controls-message').textContent='Controls not saved. '+(error.message||'Check connection and numeric ranges.');}};

// ---- v1.23 Strategy setups (BBMA setups on/off, Confluence minimum score) ----
let strategyDirty=false;
const ORB_DEFAULTS={trade:false,skip_weekdays:[2,3],skip_months:[12],signals_per_day:1,sl_multiplier:0.9,buy_sl_buffer_points:60,sell_sl_buffer_points:100,tp_mode:'dynamic',fixed_rr:2};
function strategySettings(s){
 const st=s?.meta?.strategy_settings;
 if(st)return {saved:true,...st,orb:{...ORB_DEFAULTS,...(st.orb||{})}};
 const score=Number((s?.symbols||[]).find(x=>x.min_score)?.min_score??4);
 return {saved:false,bbma:{csa_reentry:true,momentum_reentry:true,mhv:!!s?.meta?.mhv_enabled},confluence:{min_score:[3,4,5].includes(score)?score:4,pair_scores:{}},orb:{...ORB_DEFAULTS}};
}
// ---- v1.43 Live Test agents trading live (switched on from their Live Test card; listed as Strategies rows) ----
async function setAgentLive(agentId,on){
 const r=await fetch('api/agent-execution',{method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Request':'controls'},body:JSON.stringify({agent_id:agentId,on})});
 if(!r.ok)throw Error(r.status===404?'Restart the dashboard to enable this (v1.43 backend).':'HTTP '+r.status);
 await refresh();
}

// Confluence score per pair: '' = follow the default score. Columns: Live Test forward + Quant backtest per score.
function renderPairScores(s,st){
 const pairs=s?.meta?.strategies?.CONFLUENCE?.symbols||[],own=st.confluence.pair_scores||{},adv=settingsAdvice?.strategies?.CONFLUENCE?.pairs||{};
 const hrs=st.confluence.pair_hours||{},dis=demo?'disabled':'';
 $('st-pair-scores').innerHTML=pairs.length?pairs.map(p=>{const v=own[p]??'',a=adv[p],sug=a?.suggested,h=hrs[p];
  const cells=[3,4,5].map(n=>`<td>${advPair(a?.scores?.[n])}</td>`).join('');
  const hoursCell=`<td class="pair-hours" style="white-space:nowrap"><label><input type="checkbox" data-ph-on="${esc(p)}" ${h?'checked':''} ${dis} aria-label="${esc(p)} own Confluence hours"> own</label> <input type="time" data-ph-start="${esc(p)}" value="${esc(twServerToLocal(h?.start||'10:00'))}" ${dis} style="width:7.5em" aria-label="${esc(p)} hours from"> – <input type="time" data-ph-end="${esc(p)}" value="${esc(twServerToLocal(h?.end||'19:00'))}" ${dis} style="width:7.5em" aria-label="${esc(p)} hours to"></td>`;
  return `<tr class="${v?'own':''}"><td><b>${esc(p)}</b></td><td><select data-pair-score="${esc(p)}" aria-label="${esc(p)} Confluence minimum score" ${demo?'disabled':''}><option value="" ${v===''?'selected':''}>Default (${st.confluence.min_score}/5)</option>${[3,4,5].map(n=>`<option value="${n}" ${v===n?'selected':''}>${n}/5</option>`).join('')}</select></td>${cells}<td>${sug?`<span class="chip good">${sug}/5</span>${(v===''?st.confluence.min_score:v)===sug?' <span class="muted small">current</span>':` <button type="button" class="button use-btn" data-use-score="${esc(p)}" data-score="${sug}">Use</button>`}`:a?'<span class="chip">none positive</span>':'<span class="muted small">no data</span>'}</td>${hoursCell}</tr>`;}).join(''):'<tr><td colspan="7" class="small">Waiting for Confluence pairs.</td></tr>';
 const z=$('st-pair-hours-zone');if(z)z.textContent=twZoneLabel();
 mytHints($('st-pair-scores'));
}
// A Confluence pair's own entry hours (shown in PC time, stored in MT5 server time); ticked = own hours.
function readPairHours(){
 return Object.fromEntries([...document.querySelectorAll('[data-ph-on]')].filter(el=>el.checked).map(el=>{const p=el.dataset.phOn;
  return [p,{start:twLocalToServer(document.querySelector(`[data-ph-start="${CSS.escape(p)}"]`)?.value||'00:00'),end:twLocalToServer(document.querySelector(`[data-ph-end="${CSS.escape(p)}"]`)?.value||'00:00')}];}));
}
function pairHoursText(h){return h?`${twServerToLocal(h.start)}–${twServerToLocal(h.end)}`:'Confluence window';}
function readPairScores(){
 return Object.fromEntries([...document.querySelectorAll('[data-pair-score]')].filter(el=>el.value!=='').map(el=>[el.dataset.pairScore,Number(el.value)]));
}
function renderStrategySettings(s){
 if(strategyDirty)return;
 const st=strategySettings(s);
 $('st-csa').checked=st.bbma.csa_reentry;$('st-mom').checked=st.bbma.momentum_reentry;$('st-mhv').checked=st.bbma.mhv;
 for(const r of document.querySelectorAll('[name=st-score]'))r.checked=Number(r.value)===st.confluence.min_score;
 const sk=skipExtR(st);$('st-skip-ext').checked=sk>0;$('st-skip-ext-r').value=sk>0?sk:1.5;
 const lt=skipLateAtr(st);$('st-skip-late').checked=lt>0;$('st-skip-late-atr').value=lt>0?lt:3;
 renderPairScores(s,st);
 $('st-orb-trade').checked=!!st.orb.trade;renderOrbControls(st.orb);
 $('bbma-tp-mode').value=s.meta.bbma_tp_mode||'existing';
 const ee=s.meta.auto_early_exit;
 for(const k of ['BBMA','CONFLUENCE','ORB'])$('auto-early-exit-'+k.toLowerCase()).checked=ee===true||ee?.[k]===true;
}
// Body for api/strategy-settings from the popup fields (all three strategies; fields of the strategies not
// being edited are re-filled from the saved settings each time a popup opens, so they send unchanged values).
// Confluence "skip if extended" limit in R (0 = off). Saved settings from before 30 Nov 2026 have none: the bot uses 1.5.
const skipExtR=st=>{const v=st?.confluence?.skip_extended_r;return v==null?1.5:Number(v)||0;};
// BBMA "skip if late in trend" limit in H1 ATRs beyond the H1 EMA50 (absent / 0 = off, the default).
const skipLateAtr=st=>Number(st?.bbma?.skip_late_atr)||0;
function strategySettingsBody(){
 const score=Number(document.querySelector('[name=st-score]:checked')?.value||4);
 const skip=$('st-skip-ext').checked?Number($('st-skip-ext-r').value):0;
 const late=$('st-skip-late').checked?Number($('st-skip-late-atr').value):0;
 const bh=typeof readBbmaPairHours==='function'?readBbmaPairHours():{};
 return {bbma:{csa_reentry:$('st-csa').checked,momentum_reentry:$('st-mom').checked,mhv:$('st-mhv').checked,...(late>0?{skip_late_atr:late}:{}),...(Object.keys(bh).length?{pair_hours:bh}:{})},confluence:{min_score:score,pair_scores:Object.fromEntries(Object.entries(readPairScores()).filter(([,v])=>v!==score)),skip_extended_r:skip,...(()=>{const h=readPairHours();return Object.keys(h).length?{pair_hours:h}:{};})()},orb:readOrbControls()};
}
function strategySettingsChanges(body){
 const cur=strategySettings(data),names={csa_reentry:'CSA re-entry',momentum_reentry:'Momentum re-entry',mhv:'MHV reversal'},changes=[],score=body.confluence.min_score;
 for(const k of Object.keys(names))if(cur.bbma[k]!==body.bbma[k])changes.push(`• BBMA ${names[k]}: ${cur.bbma[k]?'ON':'OFF'} → ${body.bbma[k]?'ON':'OFF'}`);
 const ltOld=skipLateAtr(cur),ltNew=Number(body.bbma.skip_late_atr)||0,ltTxt=v=>v>0?`skip if H1 is > ${v} ATR beyond its EMA50`:'OFF';
 if(ltOld!==ltNew)changes.push(`• BBMA skip if late in trend: ${ltTxt(ltOld)} → ${ltTxt(ltNew)}`);
 const bOld=cur.bbma.pair_hours||{},bNew=body.bbma.pair_hours||{},bTxt=h=>h?`${twServerToLocal(h.start)}–${twServerToLocal(h.end)}`:'BBMA window';
 for(const p of [...new Set([...Object.keys(bOld),...Object.keys(bNew)])].sort())if(JSON.stringify(bOld[p]||null)!==JSON.stringify(bNew[p]||null))changes.push(`• BBMA ${p} hours (MT5 time): ${bTxt(bOld[p])} → ${bTxt(bNew[p])}`);
 if(cur.confluence.min_score!==score)changes.push(`• Confluence minimum score: ${cur.confluence.min_score}/5 → ${score}/5`);
 const skOld=skipExtR(cur),skNew=body.confluence.skip_extended_r,skTxt=v=>v>0?`skip if moved > ${v}R in the last hour`:'OFF';
 if(skOld!==skNew)changes.push(`• Confluence skip if extended: ${skTxt(skOld)} → ${skTxt(skNew)}`);
 const hOld=cur.confluence.pair_hours||{},hNew=body.confluence.pair_hours||{};
 for(const p of [...new Set([...Object.keys(hOld),...Object.keys(hNew)])].sort())if(JSON.stringify(hOld[p]||null)!==JSON.stringify(hNew[p]||null))changes.push(`• Confluence ${p} hours (MT5 time): ${pairHoursText(hOld[p])} → ${pairHoursText(hNew[p])}`);
 const was=cur.confluence.pair_scores||{},now_=body.confluence.pair_scores;
 for(const p of [...new Set([...Object.keys(was),...Object.keys(now_)])].sort())if(was[p]!==now_[p])changes.push(`• Confluence ${p}: ${was[p]?was[p]+'/5':'default'} → ${now_[p]?now_[p]+'/5':'default ('+score+'/5)'}`);
 changes.push(...orbChanges(cur.orb,body.orb));
 if(!!cur.orb?.trade!==body.orb.trade)changes.push(`• ORB trading: ${cur.orb?.trade?'ON':'OFF (analysis only)'} → ${body.orb.trade?'ON — ORB may place orders':'OFF (analysis only)'}`);
 return changes;
}

// ---- v1.27 ORB rule settings ----
const DAY_NAMES=['Mon','Tue','Wed','Thu','Fri'],MONTH_NAMES=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
function renderOrbControls(o){
 for(const el of document.querySelectorAll('[data-orb-day]'))el.checked=!o.skip_weekdays.includes(Number(el.dataset.orbDay));
 for(const el of document.querySelectorAll('[data-orb-month]'))el.checked=o.skip_months.includes(Number(el.dataset.orbMonth));
 $('orb-signals').value=String(o.signals_per_day);$('orb-buy-buf').value=o.buy_sl_buffer_points;$('orb-sell-buf').value=o.sell_sl_buffer_points;
 $('orb-sl-mult').value=o.sl_multiplier;$('orb-fixed-rr').value=o.fixed_rr;
 for(const r of document.querySelectorAll('[name=orb-tp]'))r.checked=r.value===o.tp_mode;
 $('orb-rules').textContent=orbSummary(o);
}
function readOrbControls(){
 return {trade:$('st-orb-trade').checked,
  skip_weekdays:[...document.querySelectorAll('[data-orb-day]')].filter(el=>!el.checked).map(el=>Number(el.dataset.orbDay)),
  skip_months:[...document.querySelectorAll('[data-orb-month]')].filter(el=>el.checked).map(el=>Number(el.dataset.orbMonth)),
  signals_per_day:Number($('orb-signals').value),sl_multiplier:Number($('orb-sl-mult').value),
  buy_sl_buffer_points:Number($('orb-buy-buf').value),sell_sl_buffer_points:Number($('orb-sell-buf').value),
  tp_mode:document.querySelector('[name=orb-tp]:checked')?.value||'dynamic',fixed_rr:Number($('orb-fixed-rr').value)};
}
function orbSummary(o){
 const days=DAY_NAMES.filter((_,i)=>!o.skip_weekdays.includes(i)),skipM=o.skip_months.map(m=>MONTH_NAMES[m-1]);
 return `Current rules: trades ${days.join(', ')}${skipM.length?' · skips '+skipM.join(', '):' · every month'} · ${o.signals_per_day} signal${o.signals_per_day>1?'s':''} per day · `+
  `SL ${o.buy_sl_buffer_points}/${o.sell_sl_buffer_points} pts beyond the range ×${o.sl_multiplier} · TP ${o.tp_mode==='fixed'?'fixed '+o.fixed_rr+'R':'dynamic 1.5–3R'} · news: shared News filter.`;
}
function orbChanges(a,b){
 const out=[],list=(xs,names,off)=>xs.length?xs.map(x=>names[x-off]).join(', '):'none';
 if(String(a.skip_weekdays)!==String(b.skip_weekdays))out.push(`• ORB skipped days: ${list(a.skip_weekdays,DAY_NAMES,0)} → ${list(b.skip_weekdays,DAY_NAMES,0)}`);
 if(String(a.skip_months)!==String(b.skip_months))out.push(`• ORB skipped months: ${list(a.skip_months,MONTH_NAMES,1)} → ${list(b.skip_months,MONTH_NAMES,1)}`);
 if(a.signals_per_day!==b.signals_per_day)out.push(`• ORB signals per day: ${a.signals_per_day} → ${b.signals_per_day}`);
 if(a.buy_sl_buffer_points!==b.buy_sl_buffer_points||a.sell_sl_buffer_points!==b.sell_sl_buffer_points)out.push(`• ORB SL buffer BUY/SELL: ${a.buy_sl_buffer_points}/${a.sell_sl_buffer_points} → ${b.buy_sl_buffer_points}/${b.sell_sl_buffer_points} pts`);
 if(a.sl_multiplier!==b.sl_multiplier)out.push(`• ORB SL distance factor: ×${a.sl_multiplier} → ×${b.sl_multiplier}`);
 if(a.tp_mode!==b.tp_mode||(b.tp_mode==='fixed'&&a.fixed_rr!==b.fixed_rr))out.push(`• ORB take-profit: ${a.tp_mode==='fixed'?'fixed '+a.fixed_rr+'R':'dynamic 1.5–3R'} → ${b.tp_mode==='fixed'?'fixed '+b.fixed_rr+'R':'dynamic 1.5–3R'}`);
 return out;
}
document.addEventListener('input',e=>{if(e.target.closest('.strategy-orb'))$('orb-rules').textContent=orbSummary(readOrbControls());});

// ---- v1.28 Telegram notifications ----
const TG_DEFAULTS={entry_signal:true,order_placed:true,filled:true,tp1:true,sl_moved:false,tp_hit:true,sl_hit:true,closed_other:true,order_rejected:true,health:true,setup_board:false,signal_agent:false,loss_reason:true,record_gate:true,attention:true};
let tgDirty=false;
function renderTelegram(s){
 const t=s.meta.telegram||{},st=s.meta.telegram_status||{},prefs={...TG_DEFAULTS,...(s.meta.telegram_prefs||{})};
 $('tg-status').textContent=!t.configured?'NOT SET UP':t.enabled?'ON · chat '+(t.chat_hint||''):'OFF';
 $('tg-status').className='chip '+(!t.configured?'warn':t.enabled?'good':'');
 $('tg-help').innerHTML=!t.configured?'Telegram is not set up yet. In the <b>launcher</b>, fill the <b>Telegram alerts</b> row (bot token from @BotFather, then <b>Find my chat ID</b>), tick <b>Enable</b> and press <b>Save</b>. Then choose events here.':
  (t.enabled?'Telegram is on. Bot token and chat ID are managed in the launcher and never shown here. Choose which events send a message:':'Telegram is set up but switched <b>off</b> in the launcher. Tick <b>Enable</b> there to receive these messages.');
 $('tg-last').textContent=(st.last_sent_epoch?'Last alert sent '+date(st.last_sent_epoch,true)+' · '+(st.sent||0)+' sent':'No alert sent yet')+(st.last_error?' · last problem: '+st.last_error:'');
 if(!tgDirty)for(const el of document.querySelectorAll('[data-tg]'))el.checked=!!prefs[el.dataset.tg];
}
$('tg-form').oninput=()=>{tgDirty=true;$('tg-message').textContent='Unsaved changes';};
$('tg-form').onsubmit=async e=>{
 e.preventDefault();
 if(demo){$('tg-message').textContent='Sample view: settings are not sent or saved.';return;}
 const body=Object.fromEntries([...document.querySelectorAll('[data-tg]')].map(el=>[el.dataset.tg,el.checked]));
 try{const r=await fetch('api/telegram-prefs',{method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Request':'controls'},body:JSON.stringify(body)});
  if(!r.ok)throw Error(r.status===404?'Restart the bot to enable this (v1.28 backend).':(await r.text())||'HTTP '+r.status);
  tgDirty=false;$('tg-message').textContent='Saved. Applies from the next alert.';await refresh();}
 catch(err){$('tg-message').textContent='Not saved: '+err.message;}
};
$('tg-test').onclick=async()=>{
 if(demo){$('tg-message').textContent='Sample view: nothing sent.';return;}
 $('tg-message').textContent='Sending…';
 try{const r=await fetch('api/telegram-test',{method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Request':'controls'},body:'{}'});
  $('tg-message').textContent=r.ok?'Test message sent ✓ · check Telegram':'Not sent: '+((await r.text())||'HTTP '+r.status);}
 catch(err){$('tg-message').textContent='Not sent: '+err.message;}
};
