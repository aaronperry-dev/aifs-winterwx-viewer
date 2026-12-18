const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const root=path.resolve(__dirname,'..');
const html=fs.readFileSync(path.join(root,'docs/index.html'),'utf8');
const script=html.match(/<script>\s*\/\* global L,[\s\S]*?<\/script>/)[0].replace(/^<script>|<\/script>$/g,'');
const codec=require('../docs/js/frame-codec.js');
const fflate=require('../docs/vendor/fflate.js');
test('inline viewer parses',()=>assert.doesNotThrow(()=>new vm.Script(script)));
test('all five palettes have working LUTs (regression for transparent mixed cells)',()=>{
 const a=script.indexOf('const RATE_ANCHORS'),b=script.indexOf('function cssGradientFromStops',a);
 const ctx={Uint8ClampedArray,Math};vm.createContext(ctx);
 vm.runInContext(script.slice(a,b)+'\nthis.tables=PTYPE_LUTS;this.stops=PTYPE_STOPS;',ctx);
 for(const code of [1,2,3,4,5]){
  assert.equal(ctx.tables[code].length,384);
  assert.ok(ctx.tables[code].some(x=>x>0));
 }
 assert.notDeepEqual([...ctx.tables[5]],[...ctx.tables[1]]);
});
test('schema 7 real AIFS frame decodes, mixed points exist',()=>{
 const docs=path.join(root,'tests/fixtures');
 const entry=JSON.parse(fs.readFileSync(path.join(docs,'data/manifest.json'))).cycles[0];
 const bytes=fs.readFileSync(path.join(docs,entry.files['6']));
 const entries=fflate.unzipSync(bytes), expected={id:entry.id,step:6,nx:entry.grid.nx,ny:entry.grid.ny,schema:7,algorithm:entry.algorithm_version};
 const frame=codec.decode(entries,expected);
 assert.equal(frame.arrays.ptype.length,253*121);
 assert.ok(frame.arrays.ptype_mix.some(x=>x===1));
 assert.ok(frame.arrays.ptype_snow_prob.some(x=>x>0));
 assert.throws(()=>codec.decode(entries,{...expected,step:12}),/manifest/);
 const corrupt={...entries,'ptype.bin':new Uint8Array(1)};
 assert.throws(()=>codec.decode(corrupt,expected),/length/);
});
const units=require('../docs/js/map-annotations.js');
test('imperial formatting at tenths preserves light nonzero values',()=>{
 assert.equal(units.fahrenheit(0),'32.0');
 assert.equal(units.fahrenheit(-6.8),'19.8');
 assert.equal(units.inHg(1013.25),'29.9');
 assert.equal(units.feet(5400),'17,716.5');
 assert.equal(units.feet(60),'196.9');
 assert.equal(units.amount(.004),'<0.1');
 assert.equal(units.amount(0),'0.0');
 assert.equal(units.amount(1.56),'1.6');
 assert.equal(units.percent(75),'75.0%');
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
 const path=[[-200,50],[100,50],[500,50],[900,50]];
 const runs=units.visibleRuns(path,bounds);
 assert.equal(runs.length,1);assert.equal(units.pathLength(runs[0]),300);
 const anchors=units.anchorGroups(runs[0],210,40).flat();
 assert.ok(anchors.length>1);assert.ok(anchors.every(([x,y])=>x>=0&&x<=300&&y===50));
 assert.equal(units.visibleRuns([[10,-20],[200,-20]],bounds).length,0);
});
