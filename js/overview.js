// Grympha Trading Desk dashboard · js/overview.js
// Overview page: render(), status bar, account, cockpit, ledger, entry brief, journal table.
// Load order (dashboard.html): core → overview → charts → settings → history → research → alerts → equity → app. All files share one global scope.
'use strict';
const VIEW_TEXT={BBMA:{tf:'H1 context · M15 setup · M5 confirmation',brief:'Entry brief',level:'Entry'},CONFLUENCE:{tf:'H4 trend · H1 alignment · M15 RSI/MACD',brief:'Confluence analysis',level:'Quote reference'},ORB:{tf:'Opening range · M5 breakout · retest · H4 EMA20',brief:'ORB analysis',level:'Quote reference'}};
function render(){
 const s=snapshot();if(!s)return;
 renderChartStrategyOptions(s);
 const agent=chartAgentInfo(s),ns=agent?[agent.symbol]:names(s);
 if(!agent&&autoPair)applyAutoPair(s);
 if(!ns.includes(selected))selected=ns[0]||'';
 renderPairOptions(ns,!agent);
 setOptions($('filter-symbol'),[...new Set([...names(s),...s.allSignals.map(x=>x.symbol),...(s.demo_orders||[]).map(d=>d.symbol)])],true);
 $('chart-strategy').value=agent?'agent:'+chartAgent:view;

 // v1.20: shared parts always; page-specific parts only for the page on screen (showPage() renders on switch)
 const page=typeof currentPage==='function'?currentPage():'overview';
 renderDemo(s);renderDesk(s);renderAccount(s);
 if(page==='positions')renderActual(s);
 if(page==='settings'){renderControls(s);renderNews(s);renderStrategySettings(s);renderStrategyList(s);renderTelegram(s);}
 if(page==='review'){renderReview();renderAI();}
 if(page==='monitor'){renderPlatform();renderBackup(s);}
 if(page==='lab')renderLab();
 if(page==='trades')renderDaily();
 renderComparison(s);renderStatusBar(s);renderDuplicate(s);renderTradeSwitch(s);
 $('idea-label').textContent='ACTIVE MT5 TRADES';
 $('idea-note').textContent='Broker positions and pending orders';
 const vt=VIEW_TEXT[view]||VIEW_TEXT.BBMA;
 $('timeframe-note').textContent=vt.tf;
 $('brief-title').textContent=agent?'Agent trade':vt.brief;
 $('chart-level-label').textContent=vt.level;
 $('connection').textContent=demo?'Sample data':paused?'Updates paused':!apiOnline?'Dashboard disconnected':s.bot_online?'Bot online':'Bot offline / stale';
 $('connection').className=`pill ${demo||paused?'warn':s.bot_online?'good':'bad'}`;
 $('bot-status').textContent=demo?'Sample mode':paused?'Paused':s.bot_online?'Monitoring':'Not updating';
 $('bot-status').className=s.bot_online&&!demo?'buy':'';
 $('heartbeat').textContent=s.meta.heartbeat?`Heartbeat ${ageText(now()-s.meta.heartbeat)}`:'Start the bot to begin';
 $('watch-count').textContent=ns.length;
 $('pending-count').textContent=(s.demo_orders||[]).filter(d=>['PENDING','OPEN','OPEN_PARTIAL'].includes(d.status)).length;
 const last=s.symbols.length?Math.max(...s.symbols.map(x=>x.updated_epoch)):0;
 $('last-check').textContent=last?mt5Time(last,false)+' '+tzTag():'—';
 $('cadence').textContent=`Bot checks ${s.meta.poll_seconds||15}s · dashboard refreshes 5s`;
 renderBrief(s);if(page==='history')renderHistory(s);
}
// ---- v1.14 trader cockpit: status bar ----
function renderStatusBar(s){
 const a=s.meta.mt5_account||{},mode=s.meta.demo_execution||{enabled:false,status:'DISABLED'};
 const modeType=String(mode.account_type||'').toUpperCase(),type=String(a.account_type||(['DEMO','REAL'].includes(modeType)?modeType:'')).toUpperCase();
 const real=type==='REAL'||modeType==='REAL',running=!!mode.enabled&&s.bot_online&&mode.status==='ENABLED';
 $('account-mode').textContent=demo?'SAMPLE DATA':real?'REAL ACCOUNT':type?type+' ACCOUNT':'ACCOUNT UNKNOWN';
 $('account-mode').className='mode-badge '+(demo?'sample':real?'real':type==='DEMO'?'demo':'unknown');
 const noUpdate=!!mode.enabled&&mode.status==='ENABLED'&&!running;
 $('exec-state').textContent=running?'EXECUTION ON':noUpdate?'EXECUTION · NO UPDATE':mode.enabled?'EXECUTION BLOCKED':'ANALYSIS ONLY';
 $('exec-state').className='exec-state '+(running?(real?'on-real':'on'):noUpdate?'unknown':mode.enabled?'blocked':'off');
 document.body.classList.toggle('real-account',real&&!demo);
 const src=s.meta.mt5_positions,fresh=!!(apiOnline&&!paused&&s.bot_online&&src&&!src.error&&now()-src.updated_epoch<=60);
 const positions=src?.positions||[],totals={};
 for(const x of positions){const v=Number(x.profit)+Number(x.swap||0);if(Number.isFinite(v)&&x.currency)totals[x.currency]=(totals[x.currency]||0)+v;}
 const entries=Object.entries(totals),el=$('sb-floating');
 el.textContent=!fresh?'—':entries.length?entries.map(([c,v])=>(v>=0?'+':'')+fmt(v,2)+' '+c).join(' / '):fmt(0,2)+' '+(a.currency||'');
 el.className=fresh&&entries.length===1?(entries[0][1]>=0?'buy':'sell'):'';
 $('sb-floating-note').textContent=!fresh?'Broker snapshot unavailable':`${positions.length} open position${positions.length===1?'':'s'} · incl. swap`;
}
function renderActual(s){
 const source=s.meta.mt5_positions,t=now(),fresh=apiOnline&&!paused&&s.bot_online&&source&&t-source.updated_epoch<=60;
 $('actual-health').textContent=!source?'Waiting for read-only MT5 data':source.error?source.error:!fresh?'STALE · last read '+mt5Time(source.updated_epoch)+' '+tzTag():'Read '+ageText(t-source.updated_epoch);
 const rows=source?.positions||[];
 $('actual-positions').innerHTML=rows.length?rows.map(p=>`<tr><td><b>${esc(p.symbol)}</b><small>Ticket ${esc(p.ticket)}</small></td><td>${esc(p.side)}<small>${esc(p.volume)} lots</small></td><td>${esc(pricePx(p.entry,p.symbol,s))}</td><td>${p.stop_loss?esc(pricePx(p.stop_loss,p.symbol,s))+((p.side==='SELL'?p.stop_loss<p.entry:p.stop_loss>p.entry)?'<small class="buy">Locks profit</small>':''):'<span class="sell">None</span>'}</td><td>${p.take_profit?esc(pricePx(p.take_profit,p.symbol,s)):'—'}</td><td>${esc(pricePx(p.current,p.symbol,s))}</td><td class="${p.profit>=0?'buy':'sell'}">${p.profit>=0?'+':''}${Number(p.profit).toFixed(2)} ${esc(p.currency)}${!fresh?' · STALE':''}<small>Swap ${Number(p.swap||0).toFixed(2)} · commissions not included</small></td><td>${esc(({UNASSIGNED:'Not linked','NOT WATCHED':'Not watched'})[p.attribution||'UNASSIGNED']||stratLabel(p.attribution))}<small>${esc(p.decision?setupName(p.decision):p.attribution==='NOT WATCHED'?'Pair not watched by the bot · never managed':'No automatic strategy link or close')}</small></td></tr>`).join(''):`<tr><td colspan="8" class="empty">${!source||source.error?'Broker position data unavailable. No empty-account state is assumed.':!fresh?'Last broker snapshot is stale. Current open positions are unknown.':'No open MT5 positions.'}</td></tr>`;
}
function renderAccount(s){
 const a=s.meta.mt5_account||{},age=now()-(a.updated_epoch||0);
 const fresh=apiOnline&&!paused&&s.meta.running&&a.updated_epoch>=s.meta.started&&age>=-5&&age<=Math.max(60,(data.meta.poll_seconds||15)*3);
 const usable=fresh&&a.status==='HEALTHY';
 const status=!apiOnline?'Dashboard disconnected':paused?'Updates paused':!fresh?'Stale / unavailable':usable?'Healthy':a.status==='DISCONNECTED'?'Disconnected':'Unavailable';
 $('mt5-health').textContent=(demo?'Sample · ':'')+status;
 $('mt5-broker').textContent=usable?a.broker||'—':'—';
 $('mt5-server').textContent=usable?a.server||'—':'—';
 $('mt5-balance').textContent=usable?fmt(a.balance,2)+' '+(a.currency||''):'—';
 $('mt5-equity').textContent=usable?fmt(a.equity,2)+' '+(a.currency||''):'—';
 $('mt5-account-type').textContent=usable?'Account · '+(a.account_type||'UNKNOWN'):'Account data unavailable';
 $('mt5-account-updated').textContent=a.updated_epoch?'Read '+ageText(age):'Waiting for MT5';
}
// v1.47: BBMA TP mode and Auto Early Exit are edited in the Settings strategy popups (js/settings.js).
function renderDesk(s){
 const ledger=s.demo_orders||[];
 const active=ledger.filter(r=>['OPEN','OPEN_PARTIAL'].includes(r.status));
 const pending=ledger.filter(r=>r.status==='PENDING');
 const alerts=active.filter(r=>['WATCH','EXIT_CONFIRMED','DATA_UNAVAILABLE'].includes(r.trade_monitor?.status));
 const online=s.bot_online&&apiOnline&&!paused&&s.meta.demo_execution?.status==='ENABLED';
 const pnl=Object.entries(active.reduce((totals,r)=>{
  if(Number.isFinite(r.profit)&&r.currency)totals[r.currency]=(totals[r.currency]||0)+r.profit;
  return totals;
 },{})).map(([currency,value])=>(value>=0?'+':'')+fmt(value,2)+' '+currency).join(' / ');
 const d=typeof dailyData==='undefined'?null:dailyData,today=d?.status==='READY'&&d.date===d.today,deals=today?d.deals||[]:[];
 const net=deals.reduce((v,e)=>v+e.profit+e.commission+e.swap+e.fee,0),closed=new Set(deals.filter(e=>[1,2,3].includes(e.entry)&&e.position_id>0).map(e=>e.position_id)).size;
 const r=platformData?.portfolio,limit=platformData?.controls,riskKnown=!!(r&&r.total_percent!=null&&!platformData?.error);
 const riskTone=!riskKnown||!limit?.total_percent?'':r.total_percent>=limit.total_percent?'sell':r.total_percent>=limit.total_percent*0.75?'warn-text':'';
 const floatSum=active.reduce((v,x)=>v+(Number.isFinite(x.profit)?x.profit:0),0),pnlTone=pnl&&!pnl.includes(' / ')?(floatSum>=0?'buy':'sell'):'';
 const metrics=[
  ['Today net P/L',today?(net>=0?'+':'')+fmt(net,2)+' '+(d.currency||''):'—',today?`${closed} closed position${closed===1?'':'s'} · after costs · MT5 day from ${clockTime(mt5DayStart(),false).slice(0,5)} ${tzTag()}`:'Waiting for broker history',today?(net>=0?'buy':'sell'):'',true],
  ['Bot floating P/L',pnl||'—',active.length?'Open bot positions':'No open bot positions',pnlTone,false],
  ['Open risk',riskKnown?fmt(r.total_percent,2)+'%':r?'UNKNOWN':'—',riskKnown?`of equity · limit ${fmt(limit?.total_percent,1)}% · ${limit?.enabled?'enforced':'monitor only'}`:r?(String(r.unknown?.[0]||'Exposure could not be read').split(';')[0]):'Portfolio guard data unavailable',riskTone,true],
  ['Bot positions',active.length,'Running now','',false],
  ['Pending orders',pending.length,'Waiting to fill','',false],
  ['Needs attention',alerts.length,alerts.length?'See list below':'All clear',alerts.length?'warn-text':'',false]];
 $('desk-metrics').innerHTML=metrics.map(([label,value,note,tone,always])=>{const show=online||always;return `<div><small>${label}</small><strong class="${show?tone:''}">${show?esc(value):'—'}</strong><span>${esc(show?note:'Execution offline')}</span></div>`;}).join('');
 $('desk-alerts').innerHTML=!online?'<p>Waiting for a current broker snapshot.</p>':alerts.length?alerts.map(r=>`<a href="#positions"><b>${esc(r.symbol)} · ${esc(r.strategy)}</b> ${chip(r.trade_monitor.status,'warn')} <span>${esc(r.trade_monitor.reason)}</span></a>`).join(''):'<p>No bot positions need review.</p>';
 $('position-monitor').innerHTML=active.map(r=>{
  const m=r.trade_monitor||{};
  const current=online&&now()-(r.last_broker_epoch||0)<=60;
  if(r.mirror){const tp=r.actual_tp??r.tp2,dg=rowDigits(r.actual_entry,tp,r.current);return `<tr data-trade="${esc(r.key)}" tabindex="0" role="button"><td><b>${esc(r.symbol)}</b><small>${esc(stratLabel(r.strategy))} · ${esc(r.side)} · #${esc(r.position_ticket)}</small></td><td>${chip('MIRROR')}</td><td>Closes when the Live Test agent's paper trade closes.<small>Paper stop ${r.mirror.sim_stop==null?'—':fmt(r.mirror.sim_stop,dg)} · Trade Monitor checks BBMA, Confluence and ORB only</small></td><td>${tp!=null&&r.current!=null?fmt(Math.abs(tp-r.current),dg)+'<small>price distance</small>':'—'}</td></tr>`;}
  return `<tr data-trade="${esc(r.key)}" tabindex="0" role="button"><td><b>${esc(r.symbol)}</b><small>${esc(stratLabel(r.strategy))} · ${esc(r.side)} · #${esc(r.position_ticket)}</small></td><td>${chip(current?(m.status||'WAITING'):'LAST REPORTED')}</td><td>${esc(m.reason||'Waiting for monitor data.')}<small>${esc(m.path||'')}</small>${structuralTargetNote(r)}</td><td>${m.remaining_r==null?'—':fmt(m.remaining_r,2)+'R'}</td></tr>`;
 }).join('')||'<tr><td colspan="4">No bot-owned positions in the current ledger.</td></tr>';
}
function structuralTargetNote(plan){
 const tp=plan?.structural_tp;
 if(!tp?.mandatory)return '';   // Live Test agent rows carry only {single_target}
 const mandatory=tp.mandatory,final=tp.final;
 return `<small>Structural · ${esc(tp.timeframe)} · ${tp.single_target?'Full TP':'Mandatory TP'} ${esc(mandatory.source)} @ ${esc(mandatory.price)}${tp.single_target?'':' · Final TP '+esc(final.source)+' @ '+esc(final.price)}</small>`;
}
// Price with the pair's own decimals; without a quote, trim float noise like 3571.5500000000006.
function pricePx(v,symbol,s,fallback){if(v==null||v==='')return '—';const n=Number(v);if(!Number.isFinite(n))return String(v);const dg=(s?.symbols||[]).find(x=>x.symbol===symbol)?.quote?.digits??fallback;return dg==null?String(+n.toFixed(5)):n.toFixed(dg);}
// Without a quote, a row's prices share the most decimals any of them has (3753.9 next to 3741.35 -> 3753.90).
const rowDigits=(...vs)=>Math.max(0,...vs.filter(v=>v!=null&&v!==''&&Number.isFinite(Number(v))).map(v=>(String(+Number(v).toFixed(5)).split('.')[1]||'').length));
const sideChip=side=>side?`<span class="side-chip ${side==='BUY'?'buy':'sell'}">${esc(side)}</span>`:'';
// The closure sentence is the same on every closed order, so rows leave it out (the detail view keeps it).
const CLOSE_REASON={4:'Stop loss hit',5:'Take profit hit',6:'Stop-out',3:'Closed by the bot',0:'Closed manually (desktop)',1:'Closed manually (mobile)',2:'Closed manually (web)'};
const closeLabel=d=>d.close_reason==4&&(d.realised||0)>0?'Stop in profit (BE / trailed)':CLOSE_REASON[d.close_reason]||'Closed';
const stratLabel=s=>s==='CONFLUENCE'?'Confluence':String(s||'');
const ledgerNote=n=>String(n||'').replace(/^Closure verified from broker exit deals; realised total includes reported costs\.?\s*/,'').trim();
function renderDemo(s){
 const mode=s.meta.demo_execution||{enabled:false,status:'DISABLED'},running=!!mode.enabled&&s.bot_online&&mode.status==='ENABLED';
 $('execution-banner').textContent=mode.enabled?`MT5 ${mode.account_type||'DEMO'} ${mode.status} · ${s.meta.trade_controls?.risk_enabled?'Risk '+s.meta.trade_controls.risk_percent+'% equity':(mode.lot??'—')+' lots'} · pair overrides ${Object.keys(s.meta.trade_controls?.pair_lots||{}).length} · max ${s.meta.trade_controls?.max_positions??mode.max_positions??6} positions/orders · Early Exit by strategy · Settings${mode.error?' · '+mode.error:''}`:'ANALYSIS ONLY · Demo execution requires the explicit --demo-execution command.';
 $('execution-banner').className='exec-detail '+(running?'execution-on':mode.enabled?'execution-blocked':'');
 $('execution-mode').textContent=running?(mode.account_type||'DEMO')+' orders on':mode.status;
 $('execution-footer').textContent=running?'MT5 '+(mode.account_type||'DEMO')+' execution enabled':'Analysis only · no new MT5 orders';
 const lf=$('ledger-filter')?.value||'ALL',rows=(s.demo_orders||[]).filter(d=>lf==='ALL'||(lf==='FILLED')===(d.actual_entry!=null));
 paginate('demo-orders','demo-orders-pager',rows,d=>{const fresh=running&&now()-(d.last_broker_epoch||d.updated)<=60;
 const value=d.status==='CLOSED'?d.realised:d.profit;
 const decision=['OPEN','OPEN_PARTIAL'].includes(d.status)&&(!fresh||d.quote_fresh===false)?'REVIEW_DATA':d.decision||'REVIEW_DATA';
 const review=decision==='CLOSE_REVIEW'||decision==='PROTECTION_REVIEW',note=ledgerNote(d.note);
 return `<tr data-trade="${esc(d.key)}" tabindex="0" role="button" aria-label="Trade details ${esc(d.symbol)}"><td class="nowrap">${mt5Time(d.created)}${d.exit_epoch?`<small>Closed ${serverTime(d.exit_epoch,true)}</small>`:''}</td><td><b>${esc(d.symbol)}</b> ${sideChip(d.side)}<small>${esc(stratLabel(d.strategy))}</small></td><td>${chip(d.tp1_observed&&d.status==='CLOSED'?'Closed, TP1 hit':(t=>t.charAt(0)+t.slice(1).toLowerCase())(tradeAction(d)),['OPEN','OPEN_PARTIAL'].includes(d.status)?'good':d.actual_entry==null?'warn':'')}${review?chip(decision,'warn'):''}</td><td>${d.actual_entry==null?`<span class="muted">${d.status==='SKIPPED_WINDOW'||String(d.status).startsWith('BLOCKED')?'Not sent':esc(d.volume)+' lots, no fill'}</span>`:`${esc(d.volume)} @ ${esc(pricePx(d.actual_entry,d.symbol,s))}`}</td><td class="r ${(value||0)>=0?'buy':'sell'}">${value==null?'—':(value>=0?'+':'')+Number(value).toFixed(2)+' '+esc(d.currency||'')}${['OPEN','OPEN_PARTIAL'].includes(d.status)?`<small>${fresh&&d.quote_fresh!==false?'Floating':'Last reported'}</small>`:''}</td><td class="ledger-note">${note?`<span class="${d.actual_entry==null?'why':''}">${esc(note)}</span>`:''}${structuralTargetNote(d)}${d.status==='CLOSED'?`<small>${esc(closeLabel(d))}${d.exit_price!=null?' @ '+esc(pricePx(d.exit_price,d.symbol,s)):''}</small>`:d.trade_monitor?`<small>${esc(d.trade_monitor.status)} · ${esc(d.trade_monitor.reason)}${d.trade_monitor.remaining_r==null?'':' · '+fmt(d.trade_monitor.remaining_r,2)+'R to TP'}</small>`:''}${d.early_exit_order?`<small>Auto exit · ${esc(d.early_exit_order.status)}</small>`:''}${d.weekend_close_order?`<small>Weekend close · ${esc(d.weekend_close_order.status)}</small>`:''}${d.early_exit_review?`<small>Original TP/SL follow-up · ${esc(d.early_exit_review.outcome)}</small>`:''}</td></tr>`;},{pageSize:10,colspan:6,empty:'No demo order requests yet. Only new qualifying setups can submit orders.'});
}
function factors(x,digits){
 if(!x?.factors)return '';
 return `<div class="factors"><div class="scoreline"><div><b>Five-factor score</b><br><small class="muted">Threshold ${x.min_score??4}/5 · H4 and H1 must both pass · not a win probability</small></div><strong>${x.score}/5</strong></div>${x.factors.map(f=>`<div class="factor"><span>${esc(f.name)}<br><small>${esc(f.detail)}</small></span><b class="${f.passed?'buy':'muted'}">${f.passed?'PASS':'—'}</b></div>`).join('')}<div class="small muted">H1 support ${fmt(x.support,digits)} · resistance ${fmt(x.resistance,digits)}<br>M15 ATR ${fmt(x.atr,digits)}<br>Analysis ${date(x.analysis_utc,true)}</div></div>`;
}
// ---- v1.49 Auto pair: the chart follows the most active OPEN market, re-checked every hour ----
// Activity = average range of the last 2 closed H1 candles ÷ that pair's own average H1 range (last 80 hours),
// so pairs are comparable and the pick follows the sessions (London morning, New York…). Only pairs whose market
// is open and whose data is fresh count, so at the weekend only the crypto pairs (BTCUSD, ETHUSD) compete.
let autoPair=true,autoPick={hour:null,view:null,symbol:null,ratio:null};
try{autoPair=localStorage.getItem('gtd.autoPair')!=='0';}catch{}
// The broker day (what 'Today net P/L' counts) starts at MT5 server midnight, e.g. 06:00 Malaysia time in winter.
function mt5DayStart(){const off=(data?.meta?.tick_offset??2)*3600,t=now()+off;return t-t%86400-off;}
function pairActivity(x){
 if(x?.charts_omitted)return x.activity??null;   // server sends the ratio for pairs not on screen
 const b=(chartFrames(x).H1||[]).filter(v=>Number.isFinite(v.high)&&Number.isFinite(v.low));
 if(b.length<20)return null;
 const rng=v=>v.high-v.low,base=b.slice(0,-2).reduce((a,v)=>a+rng(v),0)/(b.length-2);
 return base>0?(rng(b.at(-1))+rng(b.at(-2)))/2/base:null;
}
function mostActivePair(s){
 return s.symbols.filter(x=>x.health==='OK'&&x.fresh).map(x=>({symbol:x.symbol,ratio:pairActivity(x)}))
  .filter(r=>r.ratio!=null).sort((a,b)=>b.ratio-a.ratio)[0]||null;
}
function applyAutoPair(s){
 const hour=Math.floor(Date.now()/3600000);
 const stillOpen=s.symbols.some(x=>x.symbol===autoPick.symbol&&x.health==='OK'&&x.fresh);
 if(autoPick.hour!==hour||autoPick.view!==view||!stillOpen){
  const p=mostActivePair(s);
  if(p)autoPick={hour,view,symbol:p.symbol,ratio:p.ratio};
  else if(autoPick.view!==view)autoPick={hour:null,view,symbol:null,ratio:null};   // nothing open with candles: keep the pair
 }
 if(autoPick.symbol&&autoPick.view===view)selected=autoPick.symbol;
}
function autoPairNote(){
 if(!autoPair||chartAgent||autoPick.symbol!==selected||autoPick.view!==view||autoPick.ratio==null)return '';
 const next=new Date((Math.floor(Date.now()/3600000)+1)*3600000);
 return ` · Auto: most active open market this hour (H1 range ${autoPick.ratio.toFixed(1)}× its usual) · next check ${mt5Time(next/1000,false).slice(0,5)} ${tzTag()}`;
}
function renderPairOptions(ns,allowAuto){
 const el=$('chart-symbol'),auto=allowAuto&&autoPair;
 const label=auto&&autoPick.symbol&&autoPick.view===view?`Auto · most active (${autoPick.symbol})`:'Auto · most active';
 const sig=JSON.stringify([ns,allowAuto,label]);
 if(el.dataset.sig!==sig){el.dataset.sig=sig;el.innerHTML=(allowAuto?`<option value="__AUTO__">${esc(label)}</option>`:'')+ns.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join('');}
 el.value=auto?'__AUTO__':selected;
}
// ---- v1.48 promoted Live Test agents in the chart's Strategy picker ----
let chartAgent=null;   // agent_id while a promoted agent is picked; `view` keeps the last live strategy
function chartAgentInfo(s){
 if(!chartAgent)return null;
 const a=(s?.meta?.agent_execution||data?.meta?.agent_execution||{})[chartAgent];
 if(!a){chartAgent=null;return null;}   // switched off since: back to the live strategy
 return {id:chartAgent,...a};
}
function renderChartStrategyOptions(s){
 const agents=Object.entries(s.meta.agent_execution||{}).sort((x,y)=>(x[1].symbol||'').localeCompare(y[1].symbol||'')||(x[1].label||'').localeCompare(y[1].label||''));
 const el=$('chart-strategy'),sig=JSON.stringify(agents.map(([id,a])=>[id,a.label,a.symbol]));
 if(el.dataset.sig===sig)return;el.dataset.sig=sig;
 el.innerHTML='<optgroup label="Live strategies"><option value="BBMA">BBMA</option><option value="CONFLUENCE">Confluence</option><option value="ORB">ORB</option></optgroup>'
  +(agents.length?'<optgroup label="Promoted agents">'+agents.map(([id,a])=>`<option value="agent:${esc(id)}">${esc(a.label||a.strategy_id)} · ${esc(a.symbol)}</option>`).join('')+'</optgroup>':'');
}
// Candles for the agent's pair from whichever live strategy scans it (same MT5 data).
function agentSymbolData(s,sym){
 const rows=s.allSymbols.filter(x=>x.symbol===sym);
 return rows.find(x=>chartFrames(x)&&Object.keys(chartFrames(x)).length)||rows[0];
}
// The agent's newest live trade (ledger strategy AGENT:<hash>): active first, else the last one.
// The server shows agent trades as strategy "LT · <label>" and keeps the ledger id in ledger_strategy.
const isAgentLedger=(d,ledger)=>(d.ledger_strategy||d.strategy)===ledger;
function agentTrade(s,agent){
 const rows=(s.demo_orders||[]).filter(d=>isAgentLedger(d,agent.ledger)).sort((a,b)=>(b.created||0)-(a.created||0));
 const active=new Set(['PRECHECK','SENDING','UNCERTAIN','SUBMITTED','PENDING','OPEN','OPEN_PARTIAL','CANCEL_UNCERTAIN','REVIEW_UNKNOWN']);
 return {active:rows.find(d=>active.has(d.status))||null,last:rows[0]||null};
}
function renderAgentBrief(s,agent){
 const x=agentSymbolData(s,agent.symbol),t=agentTrade(s,agent),d=t.active,digits=x?.quote?.digits??(d?rowDigits(d.actual_entry,d.reference,d.sl,d.tp2):5);
 $('brief-side').textContent=d?tradeAction(d):'WAITING';
 let html=`<div class="brief-context"><b>Agent</b><p>${esc(agent.label||agent.strategy_id)} · ${esc(agent.symbol)}</p><b>Live trading</b><p>On since ${agent.enabled_epoch?esc(date(agent.enabled_epoch,true)):'—'} · entries copy the Live Test simulation, exits mirror it.</p>`
  +`<b>Now</b><p>${d?esc(tradeAction(d)):'No live trade · waiting for the agent\'s next simulated entry'}</p></div>`;
 if(d)html+=`<div class="levels">${[['Entry',d.actual_entry??d.reference],['SL',d.actual_sl??d.sl],['TP',d.actual_tp??d.tp2],['Volume',d.volume]].map(([k,v])=>`<div class="level"><span>${esc(k)}</span><strong>${k==='Volume'?esc(v??'—'):fmt(v,digits)}</strong></div>`).join('')}</div><button class="button" data-trade="${esc(d.key)}">Open trade detail</button>`;
 else if(t.last)html+=`<p class="small muted">Last live trade: ${esc(t.last.status)}${t.last.realised!=null?' · '+fmt(t.last.realised,2)+' '+esc(t.last.currency||''):''} · <button type="button" class="button small" data-trade="${esc(t.last.key)}">Detail</button></p>`;
 html+='<p class="small muted">The agent\'s simulated positions and record are on the Live Test page; its settings are in Settings → Strategies.</p>';
 $('brief').innerHTML=html;
}
function renderBrief(s){
 {const agent=chartAgentInfo(s);if(agent)return renderAgentBrief(s,agent);}
 const x=s.symbols.find(x=>x.symbol===selected),p=latest(s,selected),digits=x?.quote?.digits??(p?rowDigits(p.entry,p.stop_loss,p.tp1,p.tp2):5);
 const last=(s.demo_orders||[]).find(d=>d.strategy===view&&d.symbol===selected);
 const d=last&&['PRECHECK','SENDING','SUBMITTED','PENDING','OPEN','OPEN_PARTIAL'].includes(last.status)?last:null;   // only a live order is "now"
 $('brief-side').textContent=d?tradeAction(d):'WAITING';
 let html=view==='CONFLUENCE'?factors(x,digits):view==='ORB'?orbBrief(x,digits):'';
 html+=`<div class="brief-context"><b>1 · Condition</b><p>${esc(x?.condition?.name||'Waiting')}</p><b>2 · Setup</b><p>${esc(setupName(p?.setup||x?.setup?.type||'Waiting'))}</p><b>3 · Entry</b><p>${esc(d?tradeAction(d):'WAITING')} · ${esc(x?.reason||'Waiting for analysis')}</p></div>`;
 if(p)html+=`<div class="levels">${[['Planned entry',p.entry],['SL',p.stop_loss],['TP1',p.tp1],['TP2',p.tp2]].map(([k,v])=>`<div class="level"><span>${esc(k)}</span><strong>${fmt(v,digits)}</strong></div>`).join('')}</div>`;
 html+=riskHTML(x?.risk_preview);
 if(p)html+=structuralTargetNote(p);
 if(last)html+=`<p>${d?'':`Last order ${esc(mt5Time(last.created))} ${tzTag()} · ${esc(tradeAction(last).toLowerCase())}`}${last.actual_entry!=null?`${d?'':' · '}Actual fill: ${fmt(last.actual_entry,digits)} · ${esc(last.volume)} lots`:''}</p><button class="button" data-trade="${esc(last.key)}">Open trade detail</button>`;
 $('brief').innerHTML=html;
}

const setupName=t=>{t=String(t||'').replaceAll('_',' ').toLowerCase().replace(/reentry/g,'re-entry').replace(/\bcsa\b/g,'CSA');return t.charAt(0).toUpperCase()+t.slice(1);};
// Strategy filter: the fixed choices, then every promoted agent ("LT · <label>") found in the journal's orders.
function journalStrategyOptions(s){
 const el=$('filter-strategy'),old=el.value,orders=s.demo_orders||[];
 const agents=[...new Set(orders.filter(d=>String(d.ledger_strategy||'').startsWith('AGENT')).map(d=>d.strategy))].sort();
 const items=[['CURRENT','Current strategy'],['ALL','All strategies'],['BBMA','BBMA'],['CONFLUENCE','Confluence'],['ORB','ORB']];
 if(agents.length)items.push(['AGENTS','All promoted agents'],...agents.map(a=>[a,a.replace(/^LT · /,'')]));
 const signature=JSON.stringify(items);if(el.dataset.signature===signature)return;el.dataset.signature=signature;
 el.innerHTML=items.map(([v,t])=>(v==='AGENTS'?'<option disabled>──────────</option>':'')+`<option value="${esc(v)}">${esc(t)}</option>`).join('');
 el.value=items.some(([v])=>v===old)?old:'CURRENT';
}
function renderHistory(s){
 journalStrategyOptions(s);
 const st=$('filter-status').value,fs=$('filter-symbol').value,strategy=$('filter-strategy').value;
 const isAgent=d=>String(d.ledger_strategy||'').startsWith('AGENT');
 const rows=(s.demo_orders||[]).filter(d=>(strategy==='ALL'||(strategy==='AGENTS'?isAgent(d):d.strategy===(strategy==='CURRENT'?view:strategy)))&&(fs==='ALL'||d.symbol===fs)&&(st==='ALL'||tradeAction(d)===st));
 $('journal-count').textContent='/ '+rows.length+' shown';
 paginate('signals','signals-pager',rows,d=>{const v=d.status==='CLOSED'?d.realised:d.profit,rd=rowDigits(d.actual_entry??d.reference,d.actual_sl??d.sl,d.tp1,d.actual_tp??d.tp2),px=x=>esc(pricePx(x,d.symbol,s,rd)),note=d.actual_entry==null?ledgerNote(d.note):'';
 return `<tr data-trade="${esc(d.key)}" role="button" tabindex="0"><td class="nowrap">${mt5Time(d.created)}</td><td><b>${esc(d.symbol)}</b><small>${esc(d.strategy)} · ${esc(setupName(d.context?.setup))}</small></td><td>${sideChip(d.side)}</td><td><span class="lv">${px(d.actual_entry??d.reference)}<span class="sell">${px(d.actual_sl??d.sl)}</span><span class="buy">${px(d.tp1)} / ${px(d.actual_tp??d.tp2)}</span></span>${note?`<small class="why">${esc(note)}</small>`:''}</td><td class="r ${v==null?'':v>=0?'buy':'sell'}">${v==null?'—':(v>=0?'+':'')+Number(v).toFixed(2)+' '+esc(d.currency||'')}</td><td>${chip(tradeAction(d),d.actual_entry==null?'warn':'')}</td></tr>`;},{pageSize:10,colspan:6,empty:'No broker trade records match this view.'});
}

// ---- v1.25 another bot copy on the same account ----
function renderDuplicate(s){
 const d=s.meta.duplicate_bot,trades=d?.status==='WARNING'?d.trades||[]:[];
 $('duplicate-banner').classList.toggle('hidden',!trades.length);
 if(!trades.length)return;
 $('duplicate-text').textContent=` ${trades.length} trade(s) carry this bot's identity but were not placed by this copy: `+trades.map(t=>`${t.symbol} ${t.side} ${t.volume} (${t.strategy}, #${t.ticket})`).join(', ')+'. New entries are PAUSED. Existing trades and their SL/TP are not touched. Stop the bot on the other PC/VPS, then acknowledge.';
 $('duplicate-ack').dataset.tickets=JSON.stringify(trades.map(t=>t.ticket));
}
$('duplicate-ack').onclick=async()=>{
 if(demo){$('duplicate-msg').textContent='Sample view: nothing sent.';return;}
 const tickets=JSON.parse($('duplicate-ack').dataset.tickets||'[]');if(!tickets.length)return;
 if(!confirm('Acknowledge '+tickets.length+' trade(s) from another bot copy and resume new entries?\n\nOnly do this after stopping the other bot. These trades stay open with their own SL/TP; this bot will not manage them.'))return;
 try{const r=await fetch('api/duplicate-ack',{method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Request':'controls'},body:JSON.stringify({tickets})});
  if(!r.ok)throw Error(r.status===404?'Restart the bot to enable this (v1.25 backend).':'HTTP '+r.status);
  $('duplicate-msg').textContent='Acknowledged. New entries resume.';await refresh();}
 catch(err){$('duplicate-msg').textContent='Not saved: '+err.message;}
};

// ---- v1.74 trading on/off and Close all (trading_switch.py) ----
let tsOff=false;
function renderTradeSwitch(s){
 const t=s.meta.trading_switch||{},c=s.meta.close_all||{},off=!!(t.off||t.admin_off);tsOff=off;
 $('trade-switch').classList.toggle('is-off',off);
 $('ts-chip').className='chip '+(off?'bad':'good');$('ts-chip').textContent=off?'OFF':'ON';
 $('ts-note').textContent=t.admin_off?'Admin switched trading off for this account. Open trades keep their SL/TP.':off?'No new entries. Open trades keep their SL/TP and management.':'Bot strategies and live agents may open trades.';
 $('ts-toggle').textContent=off?'Switch trading on':'Switch trading off';$('ts-toggle').disabled=!!t.admin_off;
 if(c.id&&!c.done)$('ts-msg').textContent=`Closing${c.left?' · '+c.left+' trade(s) left':''}…`;
 else if(c.done&&now()-c.done<600)$('ts-msg').textContent=c.note||`Close all done ${new Date(c.done*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}${c.by==='admin'?' (sent by Admin)':''}.`;
}
async function tsPost(path,body,okText){
 if(demo){$('ts-msg').textContent='Sample view: nothing sent.';return;}
 try{const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Request':'controls'},body:JSON.stringify(body)});
  if(!r.ok)throw Error(r.status===404?'Restart the bot to enable this.':await r.text()||'HTTP '+r.status);
  $('ts-msg').textContent=okText;await refresh();}
 catch(err){$('ts-msg').textContent='Not sent: '+err.message;}
}
$('ts-toggle').onclick=()=>{
 const off=!tsOff;
 if(!confirm(off?'Switch trading OFF?\n\nNo new entries from any bot strategy or live agent, and pending entries are cancelled. Open trades stay open with their SL/TP. It stays off until you switch it on.':'Switch trading back ON?'))return;
 tsPost('api/trading-switch',{off},off?'Trading switched off.':'Trading switched on.');
};
$('ts-close').onclick=()=>{
 if(!confirm('Close ALL bot trades now at market price?\n\nEvery open bot trade is closed (losing ones at their loss) and pending entries are cancelled. Manual trades and B6 Guide trades are not touched. Trading stays on unless you switch it off.'))return;
 tsPost('api/close-all',{},'Close all sent: the bot closes them within about 5 seconds.');
};

// ---- v1.26 ORB agent ----
function orbBrief(x,digits){
 if(!x)return '<div class="hint">ORB scans XAUUSD only. Select XAUUSD to see the opening range.</div>';
 const r=x.range||{},pending=x.pending||{};
 return `<div class="factors"><div class="scoreline"><div><b>ORB status</b><br><small class="muted">${esc(x.session?('Session '+x.session):'')}</small></div><strong>${esc((x.orb_status||'—').replaceAll('_',' '))}</strong></div>`+
  `<div class="factor"><span>Range high</span><b>${r.high!=null?fmt(r.high,digits):'—'}</b></div><div class="factor"><span>Range low</span><b>${r.low!=null?fmt(r.low,digits):'—'}</b></div>`+
  `<div class="factor"><span>Range size</span><b>${r.points!=null?Math.round(r.points)+' pts':'—'}</b></div>`+
  `<div class="factor"><span>Breakout waiting for retest</span><b>${pending.BUY?'BUY':''}${pending.BUY&&pending.SELL?' / ':''}${pending.SELL?'SELL':''}${!pending.BUY&&!pending.SELL?'None':''}</b></div>`+
  `<div class="factor"><span>H4 trend (EMA20)</span><b>${esc(x.condition?.side||'—')}</b></div></div>`;
}

// ---- v1.29 database backup ----
function renderBackup(s){
 const b=s.meta.db_backup||{},age=b.last_ok_epoch?now()-b.last_ok_epoch:null,every=(b.every_hours||24)*3600;
 const state=b.running?'BACKING UP':!b.last_ok_epoch?'NO BACKUP YET':b.last_error&&b.last_error_epoch>b.last_ok_epoch?'LAST TRY FAILED':age>every*2?'OVERDUE':'OK';
 $('backup-state').textContent=state;
 $('backup-state').className='chip '+(state==='OK'?'good':state==='BACKING UP'?'':'warn');
 $('backup-detail').textContent=b.last_ok_epoch?`Last backup ${mt5Time(b.last_ok_epoch)} ${tzTag()} (${ageText(age)}) · ${b.last_folder} · ${((b.last_size||0)/1e6).toFixed(1)} MB · ${b.kept||1} of ${b.keep||14} kept · every ${b.every_hours||24} h${b.folder?' · '+b.folder:''}`+(b.last_error&&b.last_error_epoch>b.last_ok_epoch?' · last problem: '+b.last_error:''):
  'Daily verified copy of trades, history and settings (not the Telegram token). The first backup runs shortly after the bot starts.';
}
$('backup-now').onclick=async()=>{
 if(demo){$('backup-msg').textContent='Sample view: nothing backed up.';return;}
 $('backup-msg').textContent='Starting…';
 try{const r=await fetch('api/backup-now',{method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Request':'controls'},body:'{}'});
  if(!r.ok)throw Error(r.status===404?'Restart the bot to enable this (v1.29 backend).':'HTTP '+r.status);
  const j=await r.json();$('backup-msg').textContent=j.started?'Backup started · status updates in a few seconds':'A backup is already running';setTimeout(refresh,4000);}
 catch(err){$('backup-msg').textContent='Not started: '+err.message;}
};
