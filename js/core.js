// Grympha Trading Desk dashboard · js/core.js
// Shared helpers ($, esc, fmt, date), global state, snapshot() and small shared utilities.
// Load order (dashboard.html): core → overview → charts → settings → history → research → alerts → equity → app. All files share one global scope.
'use strict';
const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const demo=new URLSearchParams(location.search).get('demo')==='1';
let view='BBMA';
let data=null,selected='',paused=false,apiOnline=false,serverDelta=0,fetching=false;
const now=()=>Date.now()/1000+serverDelta;
const fmt=(p,d=3)=>p!==null&&p!==undefined&&p!==''&&Number.isFinite(Number(p))?Number(p).toLocaleString(undefined,{minimumFractionDigits:d,maximumFractionDigits:d}):'—';
// Settings → Display: times on the MT5 server clock (default) or this computer's clock; kept in this browser.
let timeMode='MT5';try{if(localStorage.getItem('gtd.timeMode')==='LOCAL')timeMode='LOCAL';}catch{}
const tzTag=()=>timeMode==='LOCAL'?'local':'MT5';
const tzShift=()=>timeMode==='LOCAL'?0:(data?.meta?.tick_offset??2)*3600;
// real epoch (or date string) -> 'MM-DD HH:MM:SS' / 'HH:MM:SS' on the chosen clock
const clockTime=(e,full=true)=>{if(e==null||e==='')return '—';const s=typeof e==='number'?e:Date.parse(e)/1000;if(!Number.isFinite(s))return '—';const d=new Date((s+tzShift())*1000),L=timeMode==='LOCAL',z=n=>String(n).padStart(2,'0');const t=`${z(L?d.getHours():d.getUTCHours())}:${z(L?d.getMinutes():d.getUTCMinutes())}:${z(L?d.getSeconds():d.getUTCSeconds())}`;return full?`${z((L?d.getMonth():d.getUTCMonth())+1)}-${z(L?d.getDate():d.getUTCDate())} ${t}`:t;};
const axisLabel=(e,day)=>{const d=new Date((e+tzShift())*1000),o=timeMode==='LOCAL'?{}:{timeZone:'UTC'};return day?d.toLocaleDateString(undefined,{...o,day:'numeric',month:'short'}):d.toLocaleTimeString(undefined,{...o,hour:'2-digit',minute:'2-digit',hour12:false});};
const date=(s,full=false)=>clockTime(s,full);
// MT5 server (broker) wall clock. Broker deal epochs are stored as server time, so reading them
// in UTC reproduces the broker clock. full=true adds the date; otherwise just HH:MM:SS.
const serverTime=(s,full=false)=>clockTime(typeof s==='number'?s-(data?.meta?.tick_offset??2)*3600:s,full);   // s = MT5 server wall-clock epoch (deals, candles from MT5)
const mt5Time=(e,full=true)=>e?clockTime(e,full):'—';   // real epoch on the chosen clock
const ageText=s=>s<0?'Clock difference':s<60?`${Math.floor(s)}s ago`:s<3600?`${Math.floor(s/60)}m ago`:`${Math.floor(s/3600)}h ago`;
const chip=(s,cls='')=>`<span class="chip ${cls}">${esc(s)}</span>`;
// v1.20: rewrite an element only when its markup actually changed (keeps hover/scroll/focus and saves layout work)
const setHTML=(id,html)=>{const el=$(id);if(el&&el._html!==html){el.innerHTML=html;el._html=html;}};
// v1.32: reusable client-side pagination for any table body. Keeps the current page across 5s refreshes.
const pagerState={},pagerRerender={};
function paginate(bodyId,pagerId,items,rowHtml,opts={}){
 const size=opts.pageSize||10,colspan=opts.colspan||1,empty=opts.empty||'No data.';
 const body=$(bodyId);if(!body)return;
 const list=items||[],total=list.length,pages=Math.max(1,Math.ceil(total/size));
 let page=pagerState[bodyId]||0;page=Math.min(Math.max(0,page),pages-1);pagerState[bodyId]=page;
 const start=page*size,slice=list.slice(start,start+size);
 setHTML(bodyId,slice.map((it,i)=>rowHtml(it,start+i)).join('')||`<tr><td colspan="${colspan}" class="empty">${empty}</td></tr>`);
 pagerRerender[bodyId]=()=>paginate(bodyId,pagerId,list,rowHtml,opts);
 const pager=pagerId&&$(pagerId);
 if(pager){
  if(total<=size){setHTML(pagerId,'');}
  else{
   const from=page*size+1,to=Math.min(total,(page+1)*size);
   setHTML(pagerId,`<button type="button" class="pager-btn" data-page-prev ${page===0?'disabled':''}>‹ Prev</button>`+
    `<span class="pager-info">${from}–${to} of ${total} · page ${page+1}/${pages}</span>`+
    `<button type="button" class="pager-btn" data-page-next ${page>=pages-1?'disabled':''}>Next ›</button>`);
  }
 }
}
function pagerGo(bodyId,delta){if(pagerState[bodyId]==null)return;pagerState[bodyId]+=delta;pagerRerender[bodyId]&&pagerRerender[bodyId]();}
function snapshot(){
 if(!data)return null;
 const t=now(),ttl=data.freshness_seconds||60,meta=data.meta||{};
 const online=apiOnline&&!paused&&!!meta.running&&t-(meta.heartbeat||0)<=ttl;
 const allSymbols=data.symbols.map(x=>({...x,strategy:x.strategy||'BBMA',fresh:online&&t-x.updated_epoch<=(x.freshness_seconds||ttl)&&x.updated_epoch>=(meta.started||0)}));
 const by=Object.fromEntries(allSymbols.map(x=>[`${x.strategy}|${x.symbol}`,x]));
 const allSignals=data.signals.map(x=>({...x,strategy:x.strategy||'BBMA'}));
 const conf=meta.strategies?.[view]||{symbols:meta.symbols||[],check_seconds:meta.poll_seconds||15,enabled:view==='BBMA'};
 return {...data,bot_online:online,allSymbols,allSignals,symbols:allSymbols.filter(x=>x.strategy===view),signals:allSignals.filter(x=>x.strategy===view),meta:{...meta,symbols:conf.symbols,poll_seconds:conf.check_seconds,view_enabled:conf.enabled}};
}
function renderComparison(s){
 const cfg=data.meta?.strategies||{};
 const off=data.meta?.disabled_pairs||{};
 const common=(cfg.BBMA?.symbols||[]).filter(sym=>(cfg.CONFLUENCE?.symbols||[]).includes(sym)&&!(off.BBMA||[]).includes(sym)&&!(off.CONFLUENCE||[]).includes(sym));
 const isFresh=sym=>{const b=s.allSymbols.find(x=>x.strategy==='BBMA'&&x.symbol===sym),c=s.allSymbols.find(x=>x.strategy==='CONFLUENCE'&&x.symbol===sym);return b?.fresh&&c?.fresh&&b.health==='OK'&&c.health==='OK';};
 if(common.length&&!common.some(isFresh)){$('comparison').innerHTML=`<span class="muted small">No current data for the ${common.length} shared pairs (market closed or bot waiting). The comparison returns when fresh scans arrive.</span>`;return;}
 $('comparison').innerHTML=common.length?common.map(sym=>{
 const b=s.allSymbols.find(x=>x.strategy==='BBMA'&&x.symbol===sym),c=s.allSymbols.find(x=>x.strategy==='CONFLUENCE'&&x.symbol===sym);
 const fresh=b?.fresh&&c?.fresh&&b.health==='OK'&&c.health==='OK',bs=b?.condition?.side,cs=c?.condition?.side;
 const state=!fresh?'Waiting / stale':bs&&cs?(bs===cs?'Aligned bias':'Conflicting bias'):'No shared bias';
 return `<div class="compare-item"><strong>${esc(sym)}</strong><div class="directions"><span>BBMA: ${esc(fresh?bs||'NO BIAS':'Unavailable')}</span><span>Confluence: ${esc(fresh?cs||'HOLD':'Unavailable')}${fresh?' · '+(c.score??0)+'/5':''}</span></div>${chip(state,fresh&&bs&&cs?(bs===cs?'good':'warn'):'')}</div>`;
 }).join(''):'<span class="muted small">No pair is switched on for both BBMA and Confluence.</span>';
}
function names(s){return [...new Set([...(s.meta.symbols||[]),...s.symbols.map(x=>x.symbol)])];}
function latest(s,sym){return s.signals.find(x=>x.symbol===sym);}
function setOptions(el,items,includeAll){const signature=JSON.stringify([items,includeAll]);if(el.dataset.signature===signature)return;el.dataset.signature=signature;const old=el.value;el.innerHTML=(includeAll?'<option value="ALL">All pairs</option>':'')+items.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join('');if(items.includes(old)||old==='ALL'&&includeAll)el.value=old;}
