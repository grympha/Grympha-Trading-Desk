// Trade windows are shown, entered and stored in MT5 server time (since v1.59): no shift,
// a lossless round-trip and HH:MM normalising.
process.env.TZ='Asia/Kuala_Lumpur';   // the hint uses the PC clock
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const settings=fs.readFileSync(__dirname+'/js/settings.js','utf8');
const slice=settings.slice(settings.indexOf('const twDelta'),settings.indexOf('function twZoneLabel'));
assert.ok(slice.includes('twServerToLocal')&&slice.includes('twLocalToServer'),'helpers present');

const made=[];
const c={data:{meta:{tick_offset:2}},document:{addEventListener(type,fn){c.onInput=type==='input'?fn:null;},
 createElement(){const el={style:{},className:'',textContent:'',classList:{contains:k=>el.className.split(' ').includes(k)}};made.push(el);return el;}}};
vm.createContext(c);
// `const` arrow fns stay lexically scoped in vm; export them onto the context.
vm.runInContext(slice+';this.twDelta=twDelta;this.twServerToLocal=twServerToLocal;this.twLocalToServer=twLocalToServer;this.twPcHint=twPcHint;',c);

assert.equal(c.twDelta(),0,'no shift: windows are in MT5 time');
assert.equal(c.twServerToLocal('10:00'),'10:00');
assert.equal(c.twLocalToServer('21:00'),'21:00');
assert.equal(c.twServerToLocal('9:5'),'09:05','pads to HH:MM');
assert.equal(c.twServerToLocal('24:30'),'00:30','wraps past midnight');
for(let m=0;m<1440;m+=30){const hh=String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0');
 assert.equal(c.twLocalToServer(c.twServerToLocal(hh)),hh,'round-trip '+hh);}

// the small MYT hint beside each hours box (server is UTC+2, MYT is UTC+8)
assert.equal(c.twPcHint('10:00'),'4:00 PM MYT');
assert.equal(c.twPcHint('18:00'),'12:00 AM MYT','midnight');
assert.equal(c.twPcHint('21:30'),'3:30 AM MYT','next day');
const box={value:'10:00',nextElementSibling:null,after(s){this.nextElementSibling=s;},matches:q=>q==='input[type=time]'};
box.parentElement={querySelectorAll:()=>[box]};
c.onInput({target:box});assert.equal(box.nextElementSibling.textContent,'= 4:00 PM MYT');
box.value='11:00';c.onInput({target:box});assert.equal(box.nextElementSibling.textContent,'= 5:00 PM MYT');
assert.equal(made.length,1,'typing again reuses the hint');
box.value='';c.onInput({target:box});assert.equal(box.nextElementSibling.textContent,'','empty box, no hint');

console.log('Trade windows: MT5 time, no shift, HH:MM normalising and round-trip, MYT hints passed');
