const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const root=path.resolve(__dirname,'..');
const script=fs.readFileSync(path.join(root,'docs/app.js'),'utf8');
const html=fs.readFileSync(path.join(root,'docs/index.html'),'utf8');
const codec=require('../docs/frame-codec.js');
const fflate=require('../docs/fflate.js');
const units=require('../docs/map-annotations.js');

test('viewer script parses and page loads it after its dependencies',()=>{
 assert.doesNotThrow(()=>new vm.Script(script));
 const order=['leaflet.js','fflate.js','basemap.js','frame-codec.js','map-annotations.js','app.js'].map(s=>html.indexOf(`src="${s}"`));
 assert.ok(order.every((v,i)=>v>0&&(i===0||v>order[i-1])),order.join());
 assert.ok(html.includes('href="style.css"'));
 assert.ok(!/src="(js|vendor)\//.test(html),'flat docs folder');
});
test('house style: shared basemap, ramps and wet-bulb line colors',()=>{
 const basemap=fs.readFileSync(path.join(root,'docs/basemap.js'),'utf8');
 assert.ok(basemap.includes("counties: true"),'counties on by default');
 assert.ok(script.includes("'#bdd7e7', '#6baed6', '#3182bd', '#08519c', '#082694'"),'NWS BOX snow legend');
 assert.ok(script.includes("'#c7e9c0', '#a1d99b', '#74c476', '#31a353', '#006d2c'"),'NWS BOX QPF legend');
 assert.ok(script.includes("RED = '#e31a1c', BLUE = '#1f4fd8'"));
 assert.ok(script.includes('Data compiled and map created by Aaron Perry (aaronperry-dev.github.io)'));
});
test('pressure in mb, thickness in dam, no feet/inHg labels',()=>{
 assert.ok(script.includes('tag: `${Math.round(c.level)} mb`'));
 assert.ok(script.includes('tag: `${c.level} dam`'));
 for(const text of [script,html]){
  assert.ok(!/17,716|196\.9|6\.6-ft|Thickness \(ft\)|inHg/.test(text));
  assert.ok(!/msl_hpa|t2m_c|tw2m_c|tw_zero_agl_m/.test(text));
 }
});
test('ramps: every rate type has 10 colors for 10 bins; totals match their bins',()=>{
 const a=script.indexOf('const SNOW_BINS'),b=script.indexOf('const rgb =',a);
 const ctx={};vm.createContext(ctx);vm.runInContext(script.slice(a,b).replace(/const /g,'var '),ctx);
 assert.equal(ctx.SNOW_BINS.length,ctx.SNOW_COLORS.length);assert.equal(ctx.QPF_BINS.length,ctx.QPF_COLORS.length);
 for(const k of [1,2,3,4,5]) assert.equal(ctx.RATE_COLORS[k].length,ctx.RATE_BINS.length);
 assert.equal(ctx.RATE_TICKS.length,ctx.RATE_BINS.length);
});
function fixtureFrame(dir,step){
 const docs=path.join(root,dir);
 const entry=JSON.parse(fs.readFileSync(path.join(docs,'data/manifest.json'))).cycles[0];
 const entries=fflate.unzipSync(fs.readFileSync(path.join(docs,entry.files[String(step)])));
 const expected={id:entry.id,step,nx:entry.grid.nx,ny:entry.grid.ny,schema:entry.schema_version,algorithm:entry.algorithm_version};
 return {entry,entries,expected};
}
test('schema 8 real AIFS frame decodes in display units',()=>{
 const {entries,expected}=fixtureFrame('tests/fixtures',6);
 assert.equal(expected.schema,codec.CURRENT);
 const frame=codec.decode(entries,expected),a=frame.arrays;
 assert.equal(a.ptype.length,253*121);
 for(const k of ['swe_6h_in','slr','t2m_f','tw2m_f','tw_aloft_max_f','wbz_ft_agl','msl_mb','thickness_dam']) assert.ok(a[k],k);
 const finite=x=>[...x].filter(Number.isFinite);
 const t=finite(a.t2m_f);assert.ok(Math.min(...t)>-60&&Math.max(...t)<120,'degF range');
 const p=finite(a.msl_mb);assert.ok(Math.min(...p)>940&&Math.max(...p)<1070,'mb range');
 const th=finite(a.thickness_dam);assert.ok(Math.min(...th)>470&&Math.max(...th)<600,'dam range');
 for(let i=0;i<a.ptype.length;i++){
  assert.ok(a.swe_6h_in[i]<=a.precip_6h_in[i]+1e-5);
  assert.ok(a.snow_6h_in[i]<=25*a.precip_6h_in[i]+1e-4);
 }
 assert.throws(()=>codec.decode(entries,{...expected,step:12}),/manifest/);
 assert.throws(()=>codec.decode({...entries,'ptype.bin':new Uint8Array(1)},expected),/length/);
});
test('legacy (SI) frames are normalized to schema-8 names and degF',()=>{
 const docs=path.join(root,'tests/fixtures/legacy');
 const m=JSON.parse(fs.readFileSync(path.join(docs,'data/manifest.json')));
 for(const entry of m.cycles){
  const entries=fflate.unzipSync(fs.readFileSync(path.join(docs,entry.files['6'])));
  const raw=new Float32Array(entries['t2m_c.bin'].slice().buffer);
  const frame=codec.decode(entries,{id:entry.id,step:6,nx:entry.grid.nx,ny:entry.grid.ny,schema:entry.schema_version});
  assert.ok(!frame.arrays.t2m_c&&!frame.arrays.msl_hpa);
  assert.ok(Math.abs(frame.arrays.t2m_f[100]-(raw[100]*9/5+32))<1e-3);
  assert.ok(frame.arrays.msl_mb);
 }
});
test('US-unit formatting keeps light nonzero amounts visible',()=>{
 assert.equal(units.degF(32),'32.0');
 assert.equal(units.mb(1013.25),'1013');
 assert.equal(units.dam(540),'540');
 assert.equal(units.feet(3420),'3,420');
 assert.equal(units.precip(.004),'<0.01');
 assert.equal(units.precip(.256),'0.26');
 assert.equal(units.snow(.04),'<0.1');
 assert.equal(units.snow(0),'0.0');
 assert.equal(units.snow(1.56),'1.6');
 assert.equal(units.percent(75.4),'75%');
});
test('shared label geometry avoids every previously occupied box and controls',()=>{
 const bounds={l:0,r:400,t:0,b:200};
 const layout=new units.LabelLayout(bounds,[{l:0,r:40,t:0,b:80}]);
 assert.equal(layout.claim({l:8,r:45,t:20,b:38}),false);
 assert.equal(layout.claim({l:80,r:150,t:60,b:78}),true);
 assert.equal(layout.claim({l:130,r:200,t:65,b:84}),false);
 assert.equal(layout.claim({l:150,r:220,t:82,b:100}),false); // padding collision
 assert.equal(layout.claim({l:170,r:230,t:90,b:111}),true);
 assert.equal(layout.claim({l:380,r:420,t:20,b:40}),false);
});
test('visible contour segments are labeled even when the full path midpoint is offscreen',()=>{
 const bounds={l:0,r:300,t:0,b:100};
 const runs=units.visibleRuns([[-200,50],[100,50],[500,50],[900,50]],bounds);
 assert.equal(runs.length,1);assert.equal(units.pathLength(runs[0]),300);
 const anchors=units.anchorGroups(runs[0],210,40).flat();
 assert.ok(anchors.length>1);assert.ok(anchors.every(([x,y])=>x>=0&&x<=300&&y===50));
 assert.equal(units.visibleRuns([[10,-20],[200,-20]],bounds).length,0);
});
