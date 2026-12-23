// Page wiring: every page in the menu list has one tab and one panel, and the removed Research Lab
// (22 Dec 2026, this file used to test it) left nothing behind. Run: node test_replay_ui.cjs
const fs=require('node:fs'),assert=require('node:assert/strict');
const src=require('./dashboard_source.cjs'),html=fs.readFileSync(__dirname+'/dashboard.html','utf8');
const pages=JSON.parse(src.match(/const pageNames=(\[[^\]]*\])/)[1].replaceAll("'",'"'));
const count=id=>(html.match(new RegExp('id="'+id+'"','g'))||[]).length;
assert.ok(pages.length>=10&&new Set(pages).size===pages.length,'page list');
for(const p of pages)for(const id of ['tab-'+p,'panel-'+p])assert.equal(count(id),1,id);
for(const [,p] of html.matchAll(/id="panel-([a-z]+)" role="tabpanel"/g))assert.ok(pages.includes(p),'panel not in the page list: '+p);
assert.ok(!pages.includes('lab'));
for(const left of ['renderLab','labData'])assert.ok(!src.includes(left),left);
assert.ok(!/id="(tab|panel)-lab"/.test(html));
console.log('Page wiring: '+pages.length+' pages each have a tab and a panel, no Research Lab left');
