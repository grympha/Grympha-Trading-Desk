// Grympha Trading Desk dashboard · js/users.js
// Admin only: register Users and manage their signed licences (licence.py). Create licence = a new User
// (temporary password shown once, file handed over once). Edit an existing User with Save changes (same
// password and end date), Renew (+ days) or Reset password: each publishes the licence encrypted to
// GitHub (licence_sync.py) and the User's launcher fetches it by itself.
'use strict';
let usersData=null,usersFormDirty=false,usersEditing=null,usersMode='create';
const USER_STRATEGY_NAMES={BBMA:'BBMA',CONFLUENCE:'Confluence',ORB:'ORB'};
async function refreshUsers(){
 if(demo){$('users-list').innerHTML='<tr><td colspan="7" class="small">Sample view: no users.</td></tr>';return;}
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
 if(!acct){usersFormDirty=false;$('users-form').reset();renderUsersForm();$('user-password').value=usersTempPassword();$('users-message').textContent='';}
}
function usersOnline(x){
 if(!x.online)return '<span class="chip warn">old file</span> <span class="small muted">Save changes once, then send this file one last time</span>';
 if(x.published===undefined)return '<span class="small muted">—</span>';
 return x.published?`<span class="chip good">published</span> <span class="small muted">${new Date(x.published_at*1000).toLocaleString()}</span>`
  :`<span class="chip bad">not published</span> <span class="small muted">${esc(x.publish_message||'')}</span>`;
}
function usersResult(r,on){
 if(!r)return on?'<span class="muted">No report yet</span>':'<span class="muted">Reports off</span>';
 const m=v=>`<span class="${v>0?'good':v<0?'bad':''}">${v>0?'+':''}${Number(v).toFixed(2)}</span>`,age=Math.round((Date.now()/1000-r.sent)/3600);
 return `Balance ${Number(r.balance).toFixed(2)} ${esc(r.currency||'')} · equity ${Number(r.equity).toFixed(2)}<br>Today ${m(r.today)} (${r.trades_today} trades) · 7 days ${m(r.week)} (${r.trades_week})<br>${r.open_positions} open (${m(r.floating)}) · ${r.agents_on} agents live · <span class="${age>3?'bad':'muted'}">${age<1?'sent this hour':age+' h ago'}</span>`;
}
function renderUsers(){
 const u=usersData;if(!u)return;
 if(!usersFormDirty&&!usersEditing){renderUsersForm();if(!$('user-password').value)$('user-password').value=usersTempPassword();}
 const rows=Object.entries(u.issued||{}).sort((a,b)=>b[1].issued-a[1].issued);
 const left=e=>Math.ceil((e*1000-Date.now())/86400000);
 $('users-list').innerHTML=rows.length?rows.map(([acct,x])=>{const d=left(x.expires);return `<tr><td><b>${esc(acct)}</b></td><td>${esc(x.name)}</td><td>${new Date(x.expires*1000).toLocaleDateString()} <span class="chip ${d<=0?'bad':d<=5?'warn':'good'}">${d<=0?'expired':d+' d left'}</span></td><td class="small">${(x.tabs||[]).map(t=>esc(u.tabs[t]||t)).join(', ')}</td><td class="small">${(x.strategies||[]).map(k=>USER_STRATEGY_NAMES[k]||esc(k)).join(', ')||'no strategy'} · ${(x.agents||[]).length} agent(s)<br>${x.follow_admin===false?'Own pairs and hours':'Follows your settings'}</td><td>${usersOnline(x)}</td><td class="small">${usersResult(u.reports&&u.reports[acct],u.report_on)}</td><td><button type="button" class="button small" data-user-edit="${esc(acct)}">Edit</button> <a class="button small" href="api/users-licence?acct=${encodeURIComponent(acct)}">Download</a></td></tr>`;}).join(''):'<tr><td colspan="8" class="small">No users registered yet.</td></tr>';
}
$('users-form').addEventListener('input',()=>{usersFormDirty=true;});
$('user-follow-admin').addEventListener('change',followLock);
$('user-new-password').onclick=()=>{$('user-password').value=usersTempPassword();};
$('user-edit-cancel').onclick=()=>setUsersEditing(null);
for(const b of document.querySelectorAll('[data-user-mode]'))b.addEventListener('click',()=>{usersMode=b.dataset.userMode;});
$('users-list').addEventListener('click',e=>{
 const b=e.target.closest('[data-user-edit]');if(!b||!usersData)return;
 const acct=b.dataset.userEdit,x=usersData.issued[acct];if(!x)return;
 renderUsersForm();setUsersEditing(acct);usersFormDirty=true;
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
  const net=pub.ok?'Published to GitHub: their launcher picks it up within 10 minutes.':`<b>Not published to GitHub</b> (${esc(pub.message||'unknown error')}): send them the file instead. ${dl}`;
  setUsersEditing(null);
  $('users-message').innerHTML=mode==='create'
   ?`Created <b>${esc(out.file)}</b> (valid until ${new Date(out.expires*1000).toLocaleDateString()}). ${dl} — send it to the user ONCE with the temporary password <b>${esc(body.password)}</b>. After that, changes reach them through GitHub.`
   :`${{save:'Saved',renew:'Renewed',reset:'Password reset'}[mode]} for ${esc(body.name)} (valid until ${new Date(out.expires*1000).toLocaleDateString()}). ${net}${mode==='reset'?` Tell them the temporary password <b>${esc(body.password)}</b>.`:''}`;
  $('user-password').value='';await refreshUsers();
 }catch(err){$('users-message').textContent='Not saved: '+err.message;}
};
