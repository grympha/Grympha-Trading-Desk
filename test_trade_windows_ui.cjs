// Trade windows are shown, entered and stored in MT5 server time (since v1.59): no shift,
// a lossless round-trip and HH:MM normalising.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const settings=fs.readFileSync(__dirname+'/js/settings.js','utf8');
const slice=settings.slice(settings.indexOf('const twDelta'),settings.indexOf('function twZoneLabel'));
assert.ok(slice.includes('twServerToLocal')&&slice.includes('twLocalToServer'),'helpers present');

const c={};vm.createContext(c);
// `const` arrow fns stay lexically scoped in vm; export them onto the context.
vm.runInContext(slice+';this.twDelta=twDelta;this.twServerToLocal=twServerToLocal;this.twLocalToServer=twLocalToServer;',c);

assert.equal(c.twDelta(),0,'no shift: windows are in MT5 time');
assert.equal(c.twServerToLocal('10:00'),'10:00');
assert.equal(c.twLocalToServer('21:00'),'21:00');
assert.equal(c.twServerToLocal('9:5'),'09:05','pads to HH:MM');
assert.equal(c.twServerToLocal('24:30'),'00:30','wraps past midnight');
for(let m=0;m<1440;m+=30){const hh=String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0');
 assert.equal(c.twLocalToServer(c.twServerToLocal(hh)),hh,'round-trip '+hh);}

console.log('Trade windows: MT5 time, no shift, HH:MM normalising and round-trip passed');
