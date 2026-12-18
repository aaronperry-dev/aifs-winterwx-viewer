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
