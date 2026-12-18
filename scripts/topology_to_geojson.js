const fs=require("fs"),path=require("path"),topo=require("../docs/vendor/topojson-client.js");
const dir=process.argv[2];if(!dir)throw Error("Specify source directory");
const read=n=>JSON.parse(fs.readFileSync(path.join(dir,n+".json")));
const w=read("countries"),s=read("states"),c=read("counties");
for(const [n,obj] of Object.entries({land:topo.feature(w,w.objects.countries),borders:topo.mesh(w,w.objects.countries,(a,b)=>a!==b),statesUs:topo.mesh(s,s.objects.states,(a,b)=>a!==b),counties:topo.mesh(c,c.objects.counties,(a,b)=>a!==b)}))
  fs.writeFileSync(path.join(dir,n+".geojson"),JSON.stringify(obj));
