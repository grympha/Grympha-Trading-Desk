// Grympha Trading Desk dashboard · js/users.js
// Admin only: register Users and manage their signed licences (licence.py). Create licence = a new User
// (temporary password shown once, file handed over once). Edit an existing User with Save changes (same
// password and end date), Renew (+ days) or Reset password: each publishes the licence encrypted to
// GitHub (licence_sync.py) and the User's launcher fetches it by itself.
'use strict';
let usersData=null,usersFormDirty=false,usersEditing=null,usersMode='create';
const USER_STRATEGY_NAMES={BBMA:'BBMA',CONFLUENCE:'Confluence',ORB:'ORB'};
async function refreshUsers(){
 if(demo){$('users-list').innerHTML='<p class="user-empty small">Sample view: no users.</p>';return;}
 try{const r=await fetch('api/users',{cache:'no-store'});if(!r.ok)throw Error(r.status===403?'Admin only':'HTTP '+r.status);usersData=await r.json();renderUsers();}
 catch(err){$('users-message').textContent='Users unavailable: '+err.message;}
}
function usersTempPassword(){
 const abc='ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz',num='23456789',all=abc+num,b=new Uint32Array(10);crypto.getRandomValues(b);
 let p=abc[b[0]%abc.length]+num[b[1]%num.length];for(let i=2;i<10;i++)p+=all[b[i]%all.length];return p;
}
function usersAgentBox(id,label,checked){return `<label class="opt-inline"><input type="checkbox" data-user-agent="${esc(id)}" ${checked?'checked':''}> ${label}</label>`;}
function followLock(){   // Follow my settings = your whole live list, kept in step automatically
 const f=$('user-follow-admin').checked;
 for(const el of document.querySelectorAll('[data-user-strategy],[data-user-agent]'))el.disabled=f;
}
function renderUsersForm(){
 const u=usersData;
 $('user-tabs').innerHTML=Object.entries(u.tabs).map(([k,n])=>`<label class="opt-inline"><input type="checkbox" data-user-tab="${esc(k)}" ${u.default_tabs.includes(k)?'checked':''}> ${esc(n)}</label>`).join(' ');
 $('user-agents').innerHTML=u.agents.length?u.agents.map(a=>usersAgentBox(a.id,esc(a.label)+' · '+esc(a.symbol),false)).join('<br>'):'<span class="small muted">No agent trades live on this desk yet. Switch agents on to offer them to Users.</span>';
 $('user-strategies').innerHTML=Object.entries(u.strategies||{}).map(([k,pairs])=>`<label class="opt-inline"><input type="checkbox" data-user-strategy="${esc(k)}" ${k!=='ORB'&&pairs.length?'checked':''}> <b>${USER_STRATEGY_NAMES[k]||esc(k)}</b> <span class="muted">· ${pairs.length} pair(s) on${pairs.length?': '+esc(pairs.join(', ')):''}${k==='ORB'&&!u.orb_trades?' · ORB trading is OFF on this desk':''}</span></label>`).join('<br>');
 $('user-days').value=u.default_days;
 $('user-follow-admin').checked=true;followLock();
}
function setUsersEditing(acct){
 usersEditing=acct;
 $('user-create-buttons').hidden=!!acct;$('user-edit-buttons').hidden=!acct;
 $('user-acct').readOnly=!!acct;$('user-password-wrap').hidden=!!acct;$('user-new-password').hidden=!!acct;
 $('users-form-title').textContent=acct?'Edit '+((usersData&&usersData.issued[acct]||{}).name||acct):'New user';
 if(!acct){usersFormDirty=false;$('users-form').reset();renderUsersForm();$('user-password').value=usersTempPassword();$('users-message').textContent='';}
}
function usersOnline(x){
 if(!x.online)return '<span class="chip warn">old file</span> <span class="small muted">Save changes once, then send this file one last time</span>';
 if(x.published===undefined)return '<span class="small muted">—</span>';
 return x.published?`<span class="chip good" title="${esc(x.publish_message||'')}">published ${new Date(x.published_at*1000).toLocaleString(undefined,{day:'numeric',month:'short',hour:'2-digit',minute:'2-digit'})}</span>`
  :`<span class="chip bad">not published</span> <span class="small muted">${esc(x.publish_message||'')}</span>`;
}
function usersMoney(v,sign){const n=Number(v)||0;return `${sign&&n>0?'+':''}${n.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2})}`;}
function usersResult(r,on){
 if(!r)return `<div class="ur-results ur-none"><span class="muted">${on?'No report yet. Their bot sends one every 5 minutes after they update Grympha.':'Reports are off on this PC.'}</span></div>`;
 const pl=(label,v,n)=>`<div class="ur-pl"><span class="ur-label">${label}</span><b class="${v>0?'up':v<0?'dn':''}">${usersMoney(v,true)}</b><span class="ur-sub">${n} trade${n===1?'':'s'}</span></div>`;
 const mins=Math.round((Date.now()/1000-r.sent)/60),ago=mins<60?`${Math.max(mins,1)} min ago`:`${Math.round(mins/60)} h ago`;
 return `<div class="ur-results"><div class="ur-bal"><span class="ur-label">Balance</span><b>${usersMoney(r.balance)}</b><span class="ur-sub">${esc(r.currency||'')}, equity ${usersMoney(r.equity)}</span></div>`
  +pl('Today',r.today,r.trades_today)+pl('7 days',r.week,r.trades_week)
  +`<div class="ur-pl"><span class="ur-label">Open</span><b class="${r.floating>0?'up':r.floating<0?'dn':''}">${r.open_positions?usersMoney(r.floating,true):'0'}</b><span class="ur-sub">${r.open_positions} position${r.open_positions===1?'':'s'}, ${r.agents_on} agents live</span></div>`
  +`<span class="ur-age ${mins>30?'late':''}">Report ${ago}</span></div>`;
}
const UR_BOT={816001:'BBMA',816002:'Confluence',816003:'ORB',816004:'Agent'};
function usersCompare(c,r){   // their 7-day trades against yours (user_report.compare), MT5 server clock
 if(!r)return '';
 if(!c)return `<div class="ur-compare small muted">Trade compare starts once their bot runs the latest Grympha.</div>`;
 const t=e=>new Date(e*1000).toISOString().slice(5,16).replace('T',' ');
 const who=x=>x.magic===816004&&x.comment?esc(x.comment.replace(/^LT /,'').replace(/ #\w+$/,'')):(UR_BOT[x.magic]||'Manual');
 const side=x=>x?`${x.lots} lot · <b class="${x.pl>0?'up':x.pl<0?'dn':''}">${usersMoney(x.pl,true)}</b>`:'<span class="muted">—</span>';
 const note={same:x=>x.delay?`${x.delay>0?'+':''}${x.delay}s`:'same time',mine_only:()=>'<span class="chip warn">you only</span>',theirs_only:()=>'<span class="chip warn">them only</span>'};
 const rows=c.rows.map(x=>{const o=x.mine||x.theirs;return `<tr><td class="nowrap">${t(x.open)}</td><td>${esc(o.symbol)} ${o.side}</td><td>${who(o)}</td><td>${side(x.mine)}</td><td>${side(x.theirs)}</td><td>${note[x.status](x)}</td></tr>`;}).join('');
 return `<details class="ur-compare"><summary>Trades vs yours, 7 days: <b>${c.same}</b> same, <b>${c.mine_only}</b> you only, <b>${c.theirs_only}</b> them only${c.lots_ratio?`, their lots ≈ ${c.lots_ratio}× yours`:''} · you ${usersMoney(c.mine_pl,true)}, them ${usersMoney(c.theirs_pl,true)}</summary>
  <div class="table-wrap"><table><thead><tr><th>Opened (MT5)</th><th>Trade</th><th>Bot</th><th>Yours</th><th>Theirs</th><th>Note</th></tr></thead><tbody>${rows||'<tr><td colspan="6" class="muted">No closed trades to compare yet.</td></tr>'}</tbody></table></div></details>`;
}
function usersTrading(acct,c,r){   // v1.74: Admin's switch and Close all for this User (trading_switch.py)
 const off=!!c.off,rc=r&&r.control||null,want=c.close_all;
 let got='';
 if(rc){
  if(!!rc.admin_off!==off)got=`<span class="chip warn">waiting for their bot</span>`;
  if(want){const mine=rc.close_id===want.id;
   got+=mine&&rc.close_done?` <span class="chip good">closed${rc.close_left?' · '+rc.close_left+' left':''}</span>`
    :mine?` <span class="chip warn">closing</span>`:(Date.now()/1000-want.at<3600?` <span class="chip warn">Close all waiting for their bot</span>`:'');}
 }else if(off||want)got=`<span class="small muted">No report from their bot yet</span>`;
 return `<div class="ur-trading"><span class="chip ${off?'bad':'good'}">Trading ${off?'OFF':'ON'}</span>${got}
  <button type="button" class="button small" data-user-off="${esc(acct)}" data-off="${off?'0':'1'}">${off?'Switch on':'Switch off'}</button>
  <button type="button" class="button small ur-close" data-user-close="${esc(acct)}">Close all</button></div>`;
}
function renderUsers(){
 const u=usersData;if(!u)return;
 if(!usersFormDirty&&!usersEditing){renderUsersForm();if(!$('user-password').value)$('user-password').value=usersTempPassword();}
 const rows=Object.entries(u.issued||{}).sort((a,b)=>b[1].issued-a[1].issued);
 const left=e=>Math.ceil((e*1000-Date.now())/86400000);
 const fresh=rows.filter(([acct])=>u.reports&&u.reports[acct]).length;
 $('users-summary').textContent=rows.length?`${rows.length} user${rows.length===1?'':'s'}, ${fresh} reporting`:'';
 $('users-list').innerHTML=rows.length?rows.map(([acct,x])=>{const d=left(x.expires);
  const tabs=(x.tabs||[]).map(t=>u.tabs[t]||t).join(', ');
  const meta=[(x.strategies||[]).map(k=>USER_STRATEGY_NAMES[k]||esc(k)).join(', ')||'No strategy',`${(x.agents||[]).length} agents`,
   `<span title="${esc(tabs)}">${(x.tabs||[]).length} tabs</span>`,
   `ends ${new Date(x.expires*1000).toLocaleDateString(undefined,{day:'numeric',month:'short',year:'numeric'})} <span class="chip ${d<=0?'bad':d<=5?'warn':'good'}">${d<=0?'expired':d+' d left'}</span>`,usersOnline(x)];
  return `<article class="user-row"><div class="ur-head"><div class="ur-who"><b class="ur-name">${esc(x.name)}</b>
   <span class="ur-acct">${esc(acct)} <span class="ur-mode">${x.follow_admin===false?'own pairs and hours':'follows your settings'}</span></span></div>
   <div class="ur-side">${usersTrading(acct,(u.controls||{})[acct]||{},u.reports&&u.reports[acct])}
   <div class="ur-actions"><button type="button" class="button small" data-user-edit="${esc(acct)}">Edit</button><a class="button small" href="api/users-licence?acct=${encodeURIComponent(acct)}">Download</a></div></div></div>
   ${usersResult(u.reports&&u.reports[acct],u.report_on)}
   ${usersCompare((u.compare||{})[acct],u.reports&&u.reports[acct])}
   <div class="ur-meta">${meta.join('<span class="ur-dot" aria-hidden="true"></span>')}</div></article>`;}).join('')
  :'<p class="user-empty small">No users yet. Fill in the form below to create the first licence.</p>';
}
$('users-form').addEventListener('input',()=>{usersFormDirty=true;});
$('user-follow-admin').addEventListener('change',followLock);
$('user-new-password').onclick=()=>{$('user-password').value=usersTempPassword();};
const usersFormShow=on=>{$('users-edit-panel').hidden=!on;};
$('user-edit-cancel').onclick=()=>{setUsersEditing(null);usersFormShow(false);};
$('users-form-close').onclick=()=>{setUsersEditing(null);usersFormShow(false);};
$('user-new').onclick=()=>{setUsersEditing(null);usersFormShow(true);$('users-form').scrollIntoView({block:'start'});$('user-acct').focus({preventScroll:true});};
for(const b of document.querySelectorAll('[data-user-mode]'))b.addEventListener('click',()=>{usersMode=b.dataset.userMode;});
async function usersTradingPost(body,what){
 if(demo){$('users-message').textContent='Sample view: nothing sent.';return;}
 if(!confirm(what))return;
 $('users-message').textContent='Saving and publishing to GitHub…';
 try{const r=await fetch('api/user-trading',{method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Request':'controls'},body:JSON.stringify(body)});
  if(!r.ok)throw Error(await r.text()||'HTTP '+r.status);
  const out=await r.json();
  $('users-message').textContent=out.published?'Published: their bot applies it within about 3 minutes (when their PC and bot are running).':'Not published to GitHub: '+(out.message||'unknown error');
  await refreshUsers();}
 catch(err){$('users-message').textContent='Not sent: '+err.message;}
}
$('users-list').addEventListener('click',e=>{
 const t=e.target.closest('[data-user-off],[data-user-close]');
 if(t&&usersData){
  const acct=t.dataset.userOff||t.dataset.userClose,name=(usersData.issued[acct]||{}).name||acct;
  if(t.dataset.userClose)usersTradingPost({acct,close_all:true},`Close ALL bot trades on ${name}'s account (${acct}) at market price?\n\nIt reaches their bot within about 3 minutes. Manual and B6 Guide trades are not touched.`);
  else{const off=t.dataset.off==='1';usersTradingPost({acct,off},off?`Switch trading OFF for ${name} (${acct})?\n\nNo new entries on their account until you switch it on; they cannot switch it on themselves. Open trades keep their SL/TP.`:`Switch trading back ON for ${name} (${acct})?`);}
  return;
 }
 const b=e.target.closest('[data-user-edit]');if(!b||!usersData)return;
 const acct=b.dataset.userEdit,x=usersData.issued[acct];if(!x)return;
 renderUsersForm();setUsersEditing(acct);usersFormDirty=true;usersFormShow(true);
 $('user-acct').value=acct;$('user-name').value=x.name;$('user-password').value='';
 for(const el of document.querySelectorAll('[data-user-tab]'))el.checked=(x.tabs||[]).includes(el.dataset.userTab);
 const shown=new Set([...document.querySelectorAll('[data-user-agent]')].map(el=>el.dataset.userAgent));
 const gone=(x.agents||[]).filter(a=>!shown.has(a));     // licensed agents no longer live here stay visible (untick to remove)
 if(gone.length){if(!shown.size)$('user-agents').innerHTML='';$('user-agents').insertAdjacentHTML('beforeend',gone.map(a=>(shown.size?'<br>':'')+usersAgentBox(a,esc(a)+' <span class="muted">· not trading live on your desk now</span>',true)).join('<br>'));}
 for(const el of document.querySelectorAll('[data-user-agent]'))el.checked=(x.agents||[]).includes(el.dataset.userAgent);
 for(const el of document.querySelectorAll('[data-user-strategy]'))el.checked=(x.strategies||[]).includes(el.dataset.userStrategy);
 $('user-follow-admin').checked=x.follow_admin!==false;
 followLock();
 $('users-message').textContent=`Editing ${x.name}. Save changes keeps their password and end date; Renew adds the days above; Reset password gives them a new temporary password. All three reach their launcher through GitHub.`;
 $('users-form').scrollIntoView({block:'start'});
});
$('users-form').onsubmit=async e=>{
 e.preventDefault();if(demo){$('users-message').textContent='Sample view: nothing is created.';return;}
 const mode=usersEditing?(usersMode==='create'?'save':usersMode):'create';
 if(mode==='reset')$('user-password').value=usersTempPassword();
 const body={mode,acct:$('user-acct').value.trim(),name:$('user-name').value.trim(),password:(mode==='create'||mode==='reset')?$('user-password').value:'',days:Number($('user-days').value),
  tabs:[...document.querySelectorAll('[data-user-tab]:checked')].map(el=>el.dataset.userTab),
  agents:[...document.querySelectorAll('[data-user-agent]:checked')].map(el=>el.dataset.userAgent),
  strategies:[...document.querySelectorAll('[data-user-strategy]:checked')].map(el=>el.dataset.userStrategy),follow_admin:$('user-follow-admin').checked};
 if(mode==='create'&&body.password.length<8){$('users-message').textContent='Set a temporary password (New makes one).';return;}
 const what={create:`Create a ${body.days}-day licence for ${body.name} (account ${body.acct})?`,save:`Save changes for ${body.name} (account ${body.acct})? Their password and end date stay the same.`,
  renew:`Renew ${body.name} (account ${body.acct}) by ${body.days} days? Their password stays the same.`,reset:`Reset the password of ${body.name} (account ${body.acct})?`}[mode];
 const pw=(mode==='create'||mode==='reset')?`\nTemporary password: ${body.password}\n\nWrite the password down now: it is not shown again.`:'';
 if(!confirm(`${what}\n\nTabs: ${body.tabs.length} · live strategies: ${body.strategies.join(', ')||'none'} (with your current settings) · ${body.follow_admin?'follows your settings, except lot size':'User may change pairs, scores and hours'} · live agents: ${body.agents.length}${pw}`))return;
 $('users-message').textContent=mode==='create'?'Creating…':'Saving and publishing to GitHub…';
 try{
  const r=await fetch('api/users-issue',{method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Request':'controls'},body:JSON.stringify(body)});
  if(!r.ok)throw Error(await r.text());
  const out=await r.json(),pub=out.published||{};
  const dl=`<a class="button small" href="api/users-licence?acct=${encodeURIComponent(out.acct)}">Download licence file</a>`;
  const net=pub.ok?'Published to GitHub: their launcher picks it up within 2 minutes.':`<b>Not published to GitHub</b> (${esc(pub.message||'unknown error')}): send them the file instead. ${dl}`;
  setUsersEditing(null);
  $('users-message').innerHTML=mode==='create'
   ?`Created <b>${esc(out.file)}</b> (valid until ${new Date(out.expires*1000).toLocaleDateString()}). ${dl} — send it to the user ONCE with the temporary password <b>${esc(body.password)}</b>. After that, changes reach them through GitHub.`
   :`${{save:'Saved',renew:'Renewed',reset:'Password reset'}[mode]} for ${esc(body.name)} (valid until ${new Date(out.expires*1000).toLocaleDateString()}). ${net}${mode==='reset'?` Tell them the temporary password <b>${esc(body.password)}</b>.`:''}`;
  $('user-password').value='';await refreshUsers();
 }catch(err){$('users-message').textContent='Not saved: '+err.message;}
};
