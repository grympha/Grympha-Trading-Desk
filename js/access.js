// Grympha Trading Desk dashboard · js/access.js
// Admin vs licensed User (licence.py / dashboard_access.py). The SERVER enforces every rule; this file only
// shows the tabs the licence allows and greys out the settings a User cannot change.
// Load order: after the page scripts, before app.js. Shares the global scope.
'use strict';
const USER_LOCKED_CONTROLS=['partial_enabled','partial_percent','breakeven_enabled','breakeven_offset_points','trailing_enabled','trailing_start_r','trailing_distance_r'];
function accessInfo(){return data?.meta?.access||null;}
function isAdminView(){const a=accessInfo();return !a||a.role==='admin';}   // sample view / older backend: unchanged page
function pageAllowed(page){
 const a=accessInfo();
 if(!a)return page!=='users';
 if(a.role==='admin')return true;
 return (a.tabs||[]).includes(page);
}
// Follow Admin (the default on a User licence): only lots and risk sizing stay editable. The trade-window rows
// are redrawn by settings.js, so they are re-locked after every render (settings.js calls this too).
function lockFollowAdmin(){
 const lock=!isAdminView()&&accessInfo()?.follow_admin===true;
 for(const el of [$('max_positions'),...document.querySelectorAll('#trade-windows input,#trade-windows select')])if(el){el.disabled=lock;el.title=lock?'Set by Admin':'';}
}
let accessSig='';
function applyAccess(){
 const a=accessInfo(),sig=JSON.stringify(a);
 if(sig===accessSig)return;accessSig=sig;
 for(const name of pageNames){const tab=$('tab-'+name);if(tab)tab.hidden=!pageAllowed(name);}
 const home=document.querySelector('a[href="home"]');if(home)home.hidden=!pageAllowed('home');
 for(const link of document.querySelectorAll('main a[href^="#"]')){const target=link.getAttribute('href').slice(1);if(pageNames.includes(target))link.hidden=!pageAllowed(target);}
 const admin=isAdminView();
 // Settings → Strategies: a User sees their licensed live strategies and may change pairs on/off, lots and
 // the Confluence score / own hours per pair (strategies.js lockStrategyDialogForUser); trade management is Admin's.
 const noStrat=!admin&&!(a?.strategies||[]).length,jump=document.querySelector('#panel-settings .subtabs [data-pane="strategies"]');
 if(jump){jump.hidden=noStrat;if(noStrat&&jump.getAttribute('aria-selected')==='true')document.querySelector('#panel-settings .subtabs [data-pane="risk"]')?.click();}
 if(typeof strategyListRendered!=='undefined')strategyListRendered='';
 for(const id of USER_LOCKED_CONTROLS){const el=$(id);if(el){el.disabled=!admin;el.title=admin?'':'Set by Admin';}}
 lockFollowAdmin();
 let note=$('access-note');
 if(!admin){
  if(!note){note=document.createElement('p');note.id='access-note';note.className='small muted';$('controls-form')?.prepend(note);}
  note.textContent=`Logged in: ${a.name||''} · account ${a.acct||''}${a.expires?' · licence valid until '+new Date(a.expires*1000).toLocaleDateString():''}. `+(a.follow_admin
   ?'Your settings follow Admin: strategies, pairs, trading hours and the position limit. You can change your lot size, risk sizing, daily profit target and daily loss limit.'
   :'Partial close, break-even and trailing are set by Admin; you can change lots, risk, the daily profit target and loss limit, the position limit and trading hours, and in Strategies the pairs on/off and the Confluence score and own hours per pair.');
 }else if(note)note.remove();
 const page=currentPage();
 if(!pageAllowed(page))location.hash='#overview';
 else if($('panel-'+page)?.hidden)showPage();     // the first load decided before the access info arrived
}
