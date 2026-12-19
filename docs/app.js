/* AIFS Winter Weather Viewer.
 * Same map, layout and conventions as the Live Radar + Precipitation Type and Winter Weather Blender pages: the self-drawn vector basemap
 * (basemap.js), boundaries and place names above the forecast colors, a floating legend (click to minimize), the value next to the cursor,
 * red 32 °F / blue 28 °F wet-bulb lines, and the NWS Boston/Taunton snow and precipitation legends.
 * Frames are schema-8 archives already in display units (in, °F, ft, mb, dam); frame-codec.js converts older cycles. */
'use strict';
(function () {
const $ = (s) => document.querySelector(s);
const U = MapAnnotations;
const CREDIT = 'Data compiled and map created by Aaron Perry (aaronperry-dev.github.io)';
const FONT = '"Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif';

// ---------------------------------------------------------------- color ramps (shared with the other projects)
// NWS Boston/Taunton total snow legend: 0.1-1, 1-2, 2-3, 3-4, 4-6, 6-8, 8-12, 12-18, 18-24, 24-30, 30-36, 36+ in
const SNOW_BINS = [0.1, 1, 2, 3, 4, 6, 8, 12, 18, 24, 30, 36];
const SNOW_COLORS = ['#bdd7e7', '#6baed6', '#3182bd', '#08519c', '#082694', '#ffff96', '#ffc400', '#ff8700', '#db1400', '#9e0000', '#690000', '#360000'];
// NWS Boston/Taunton total precipitation legend: 0.01, 0.10, 0.25, 0.50, 1, 1.5, 2, 3, 4, 6, 8, 10, 15, 20, 30+ in
const QPF_BINS = [0.01, 0.1, 0.25, 0.5, 1, 1.5, 2, 3, 4, 6, 8, 10, 15, 20, 30];
const QPF_COLORS = ['#c7e9c0', '#a1d99b', '#74c476', '#31a353', '#006d2c', '#ffff8a', '#ffcc4f', '#fe8d3c', '#fc4e2a', '#d61a1c', '#ad0026', '#700026', '#3b0030', '#4c0073', '#ffdbff'];
// 6-hour average liquid rate (in/hr), one stepped ramp per type. Rain: the radar page's rate colors; snow, sleet and freezing rain: the
// Winter Weather Blender's precipitation-type colors (light to dark); mix: the radar page's rain/snow mix amber.
const RATE_BINS = [0.004, 0.01, 0.02, 0.04, 0.06, 0.1, 0.15, 0.25, 0.5, 1];
const RATE_TICKS = ['Tr', '.01', '.02', '.04', '.06', '.10', '.15', '.25', '.50', '1+'];
const TYPE_NAME = ['None', 'Rain', 'Snow', 'Sleet', 'Freezing rain', 'Mix'];
const TYPE_ORDER = [1, 2, 3, 4, 5];
const RATE_COLORS = {
  1: ['#c7e9c0', '#a1d99b', '#41ab5d', '#006d2c', '#ffff3b', '#ffb000', '#ff6a00', '#e31a1c', '#99000d', '#ee16f5'],
  2: ['#93d7ff', '#6ab7ff', '#4299ff', '#2885ff', '#005ef5', '#0050e1', '#003cc0', '#002eab', '#001a8d', '#00076c'],
  3: ['#f9ddcc', '#f9c5b7', '#f9aca0', '#f99f94', '#f88d85', '#f98078', '#f8766f', '#f96963', '#e0443f', '#a50f15'],
  4: ['#fc92ef', '#f386e9', '#eb78df', '#e36cd7', '#dc5fcf', '#d14dc3', '#c740ba', '#b524a7', '#a9119b', '#5e0881'],
  5: ['#ffe6a8', '#ffd27a', '#ffc04d', '#ffb000', '#f59a00', '#e68200', '#cc6a00', '#b35400', '#8f3f00', '#6b2c00'],
};
const TYPE_BADGE = { 0: '#64748b', 1: '#2ca25f', 2: '#2885ff', 3: '#f8766f', 4: '#af189f', 5: '#ffb000' };
const rgb = (h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
const binOf = (bins, v) => { let k = -1; while (k + 1 < bins.length && v >= bins[k + 1]) k++; return k; };

// ---------------------------------------------------------------- contour lines
const RED = '#e31a1c', BLUE = '#1f4fd8';
const ISOBAR_MB = 4, THK_INT = 6, THK_REF = 540;
const LINES = {          // drawn bottom to top; tags of later fields get first pick of the room
  thickness: { name: '1000–500 mb', field: 'thickness_dam', width: 1.1, smooth: 1 },
  mslp: { name: 'Pressure', field: 'msl_mb', width: 1.1, color: '#263238', smooth: 2 },
  warm: { name: 'Aloft Tw', field: 'tw_aloft_max_f', width: 1.6, dash: [9, 5], smooth: 1, mask: true, levels: [[28, BLUE, '28°F aloft', '28°F'], [32, RED, '32°F aloft', '32°F']] },
  tw: { name: 'Surface Tw', field: 'tw2m_f', width: 1.6, smooth: 1, mask: true, levels: [[28, BLUE, '28°F', '28°F'], [32, RED, '32°F', '32°F']] },
};
const thkStyle = (lvl, dark) => lvl === THK_REF ? { color: dark ? '#c084fc' : '#5b21b6', width: 2, dash: [] }
  : { color: lvl < THK_REF ? (dark ? '#60a5fa' : '#1d4ed8') : (dark ? '#f87171' : '#b91c1c'), width: 1, dash: [6, 4] };

const REGIONS = {
  conus: [[24.5, -124.5], [49.5, -67]], nne: [[42.7, -73.5], [47.5, -66.9]], newengland: [[40.9, -73.8], [47.5, -66.9]], northeast: [[38.8, -80.6], [47.5, -66.9]],
  midatlantic: [[36.5, -83.5], [42.5, -73.8]], southeast: [[24.5, -92], [37, -75.5]], midwest: [[37, -97.5], [49.5, -80.5]], nplains: [[40, -111], [49.5, -92]],
  splains: [[25.8, -107], [40, -91]], rockies: [[36.5, -117], [49, -102]], southwest: [[31, -124.5], [42, -103]], northwest: [[41.5, -125], [49.5, -110]],
};

// ---------------------------------------------------------------- state
const S = {
  manifest: null, cycle: null, stepIdx: 0, product: 'ptype', windowH: 24, opacity: 0.88, cells: false, utc: false, theme: 'light', playing: false,
  // overlays per product: the synoptic lines on for precip type, only station values on for the totals (each remembered separately)
  overBy: { ptype: new Set(['mslp', 'hl', 'thickness', 'stations']), snow: new Set(['stations']), precip: new Set(['stations']) },
  get over() { return this.overBy[this.product]; },
  cache: new Map(), inFlight: new Map(), cumulative: new Map(), contourCache: new Map(), requestId: 0, loading: false,
  frame: null, grid: null, aux: null, max: 0, steps: [], shownProduct: null, iso: {}, hl: [], point: null,
};
const state = S;
S.model = 'aifs';
const MODELS = { aifs: { name: 'ECMWF AIFS', base: '', credit: 'ECMWF AIFS Single (CC-BY-4.0)' }, aigfs: { name: 'NOAA AIGFS', base: 'aigfs/', credit: 'NOAA AIGFS' },
  blend: { name: 'AIFS + AIGFS Blend', combo: true, credit: 'ECMWF AIFS Single (CC-BY-4.0) · NOAA AIGFS' },
  diff: { name: 'AIGFS − AIFS', combo: true, credit: 'ECMWF AIFS Single (CC-BY-4.0) · NOAA AIGFS' } };
// Difference ramps (AIGFS − AIFS): purple where AIGFS is higher, orange where AIFS is higher; |diff| below the first step is blank.
const DIFF_STEPS = { precip: [0.1, 0.25, 0.5, 1, 2, 4], snow: [1, 2, 4, 8, 12, 18] };
const DIFF_POS = ['#d8daeb', '#b2abd2', '#9884c4', '#8073ac', '#5e3c99', '#3b1f6e'], DIFF_NEG = ['#fee0b6', '#fdb863', '#f59e2a', '#e66101', '#b84a00', '#7a3100'];
const RGB_DPOS = DIFF_POS.map((h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)]);
const RGB_DNEG = DIFF_NEG.map((h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)]);
const isDiff = () => S.model === 'diff' && S.product !== 'ptype';
const isLegacy = () => !!(S.cycle && (S.cycle.schema_version || 0) < FrameCodec.CURRENT);
const has = (name) => !!(S.frame && S.frame.arrays[name] && S.frame.arrays[name].some(Number.isFinite));

function smoothGrid(src, nx, ny, passes, preserveMask=false) {
  let cur = new Float32Array(src);
  let tmp = new Float32Array(nx * ny);
  for (let p = 0; p < passes; p++) {
    for (let y = 0; y < ny; y++) {
      const y0 = Math.max(0, y - 1);
      const y1 = Math.min(ny - 1, y + 1);
      for (let x = 0; x < nx; x++) {
        const x0 = Math.max(0, x - 1);
        const x1 = Math.min(nx - 1, x + 1);
        if(preserveMask&&!Number.isFinite(src[y*nx+x])){tmp[y*nx+x]=NaN;continue;}
        let sum = 0;
        let wsum = 0;
        for (let yy = y0; yy <= y1; yy++) {
          const wy = yy === y ? 2 : 1;
          for (let xx = x0; xx <= x1; xx++) {
            const v = cur[yy * nx + xx];
            if (Number.isFinite(v)) {
              const w = wy * (xx === x ? 2 : 1);
              sum += v * w;
              wsum += w;
            }
          }
        }
        tmp[y * nx + x] = wsum > 0 ? sum / wsum : NaN;
      }
    }
    const sw = cur;
    cur = tmp;
    tmp = sw;
  }
  return cur;
}

// Marching squares edge lookup: corners (tl=8, tr=4, br=2, bl=1)
// Edges: 0=top(tl-tr), 1=right(tr-br), 2=bottom(bl-br), 3=left(tl-bl)
const MS_EDGES = {
  0: [],
  1: [[3, 2]],
  2: [[2, 1]],
  3: [[3, 1]],
  4: [[0, 1]],
  5: [[3, 0], [2, 1]],
  6: [[0, 2]],
  7: [[3, 0]],
  8: [[0, 3]],
  9: [[0, 2]],
  10: [[0, 1], [3, 2]],
  11: [[0, 1]],
  12: [[1, 3]],
  13: [[1, 2]],
  14: [[2, 3]],
  15: [],
};

function buildContours(field, g, intervalHpa, explicitLevels = null) {
  const nx = g.nx;
  const ny = g.ny;
  let minV = Infinity;
  let maxV = -Infinity;
  for (let i = 0; i < field.length; i++) {
    const v = field[i];
    if (Number.isFinite(v)) {
      if (v < minV) minV = v;
      if (v > maxV) maxV = v;
    }
  }
  if (!Number.isFinite(minV)) return [];

  const levelsToBuild = Array.isArray(explicitLevels)
    ? explicitLevels.filter((v) => v >= minV && v <= maxV)
    : (() => {
        const arr = [];
        const startLvl = Math.ceil(minV / intervalHpa) * intervalHpa;
        const endLvl = Math.floor(maxV / intervalHpa) * intervalHpa;
        for (let l = startLvl; l <= endLvl; l += intervalHpa) arr.push(l);
        return arr;
      })();
  const results = [];

  const interp = (a, b, lvl) => {
    const d = b - a;
    if (Math.abs(d) < 1e-6) return 0.5;
    return Math.max(0, Math.min(1, (lvl - a) / d));
  };

  const edgePoint = (edge, x, y, tl, tr, br, bl, lvl) => {
    if (edge === 0) return [g.lon_min + (x + interp(tl, tr, lvl)) * g.dx, g.lat_max - y * g.dy];
    if (edge === 1) return [g.lon_min + (x + 1) * g.dx, g.lat_max - (y + interp(tr, br, lvl)) * g.dy];
    if (edge === 2) return [g.lon_min + (x + interp(bl, br, lvl)) * g.dx, g.lat_max - (y + 1) * g.dy];
    return [g.lon_min + x * g.dx, g.lat_max - (y + interp(tl, bl, lvl)) * g.dy];
  };

  const keyOf = (pt) => `${Math.round(pt[0] * 1000)},${Math.round(pt[1] * 1000)}`;

  for (const lvl of levelsToBuild) {
    const segs = [];
    for (let y = 0; y < ny - 1; y++) {
      const row = y * nx;
      for (let x = 0; x < nx - 1; x++) {
        const tl = field[row + x];
        const tr = field[row + x + 1];
        const bl = field[row + nx + x];
        const br = field[row + nx + x + 1];
        if (!Number.isFinite(tl) || !Number.isFinite(tr) || !Number.isFinite(bl) || !Number.isFinite(br)) {
          continue;
        }
        let mask = 0;
        if (tl >= lvl) mask |= 8;
        if (tr >= lvl) mask |= 4;
        if (br >= lvl) mask |= 2;
        if (bl >= lvl) mask |= 1;
        const pairs = MS_EDGES[mask];
        if (!pairs || pairs.length === 0) continue;
        for (let k = 0; k < pairs.length; k++) {
          const p0 = edgePoint(pairs[k][0], x, y, tl, tr, br, bl, lvl);
          const p1 = edgePoint(pairs[k][1], x, y, tl, tr, br, bl, lvl);
          segs.push([p0, p1]);
        }
      }
    }
    if (segs.length === 0) continue;

    // Chain connected segments into continuous polylines for crisp inline labeling
    const adj = new Map();
    segs.forEach((seg, idx) => {
      const k0 = keyOf(seg[0]);
      const k1 = keyOf(seg[1]);
      if (!adj.has(k0)) adj.set(k0, []);
      if (!adj.has(k1)) adj.set(k1, []);
      adj.get(k0).push(idx);
      adj.get(k1).push(idx);
    });

    const used = new Uint8Array(segs.length);
    const paths = [];
    for (let i = 0; i < segs.length; i++) {
      if (used[i]) continue;
      used[i] = 1;
      const path = [segs[i][0], segs[i][1]];

      // Extend forward
      let headKey = keyOf(path[path.length - 1]);
      while (true) {
        const list = adj.get(headKey);
        let nextIdx = -1;
        if (list) {
          for (let j = 0; j < list.length; j++) {
            if (!used[list[j]]) { nextIdx = list[j]; break; }
          }
        }
        if (nextIdx === -1) break;
        used[nextIdx] = 1;
        const s = segs[nextIdx];
        if (keyOf(s[0]) === headKey) {
          path.push(s[1]);
          headKey = keyOf(s[1]);
        } else {
          path.push(s[0]);
          headKey = keyOf(s[0]);
        }
      }

      // Extend backward
      let tailKey = keyOf(path[0]);
      const back = [];
      while (true) {
        const list = adj.get(tailKey);
        let nextIdx = -1;
        if (list) {
          for (let j = 0; j < list.length; j++) {
            if (!used[list[j]]) { nextIdx = list[j]; break; }
          }
        }
        if (nextIdx === -1) break;
        used[nextIdx] = 1;
        const s = segs[nextIdx];
        if (keyOf(s[0]) === tailKey) {
          back.push(s[1]);
          tailKey = keyOf(s[1]);
        } else {
          back.push(s[0]);
          tailKey = keyOf(s[0]);
        }
      }

      const full = back.reverse().concat(path);
      if (full.length >= 4) paths.push(full);
    }

    if (paths.length > 0) results.push({ level: lvl, paths });
  }
  return results;
}

function findHighLowCenters(field, g) {
  const nx = g.nx;
  const ny = g.ny;
  const rLocal = 5;    // +/- 1.25 deg strict local extremum
  const rRing = 10;    // +/- 2.50 deg prominence check
  const minProm = 1.2; // hPa prominence threshold
  const margin = rLocal; // neighbourhood stays inside the grid (no row wrap-around at the east/west edges)
  const minSep = 14;   // ~3.5 deg non-max suppression

  const highs = [];
  const lows = [];

  for (let y = margin; y < ny - margin; y++) {
    for (let x = margin; x < nx - margin; x++) {
      const v = field[y * nx + x];
      if (!Number.isFinite(v)) continue;

      let isMax = true;
      let isMin = true;
      for (let dy = -rLocal; dy <= rLocal && (isMax || isMin); dy++) {
        for (let dx = -rLocal; dx <= rLocal; dx++) {
          if (dx === 0 && dy === 0) continue;
          const nb = field[(y + dy) * nx + (x + dx)];
          if (!Number.isFinite(nb)) { isMax = false; isMin = false; break; }
          if (nb >= v) isMax = false;
          if (nb <= v) isMin = false;
        }
      }
      if (!isMax && !isMin) continue;

      // Compute perimeter ring mean for synoptic prominence
      let rSum = 0;
      let rCnt = 0;
      const y0 = Math.max(0, y - rRing);
      const y1 = Math.min(ny - 1, y + rRing);
      const x0 = Math.max(0, x - rRing);
      const x1 = Math.min(nx - 1, x + rRing);
      for (let xx = x0; xx <= x1; xx += 2) {
        const va = field[y0 * nx + xx];
        const vb = field[y1 * nx + xx];
        if (Number.isFinite(va)) { rSum += va; rCnt++; }
        if (Number.isFinite(vb)) { rSum += vb; rCnt++; }
      }
      for (let yy = y0; yy <= y1; yy += 2) {
        const va = field[yy * nx + x0];
        const vb = field[yy * nx + x1];
        if (Number.isFinite(va)) { rSum += va; rCnt++; }
        if (Number.isFinite(vb)) { rSum += vb; rCnt++; }
      }
      if (rCnt === 0) continue;
      const rMean = rSum / rCnt;

      if (isMax && v - rMean >= minProm) {
        highs.push({ type: "H", val: v, prom: v - rMean, x, y, lon: g.lon_min + x * g.dx, lat: g.lat_max - y * g.dy });
      } else if (isMin && rMean - v >= minProm) {
        lows.push({ type: "L", val: v, prom: rMean - v, x, y, lon: g.lon_min + x * g.dx, lat: g.lat_max - y * g.dy });
      }
    }
  }

  const suppress = (cands) => {
    cands.sort((a, b) => b.prom - a.prom);
    const kept = [];
    for (const c of cands) {
      if (kept.every((k) => Math.hypot(k.x - c.x, k.y - c.y) >= minSep)) {
        kept.push(c);
      }
      if (kept.length >= 6) break;
    }
    return kept;
  };

  const kept = suppress(highs).concat(suppress(lows));
  // The deepest low and strongest high in the domain always get a symbol when they are true closed centers
  // (an interior local extreme, not a value pressed against the domain edge), even if their prominence is weak.
  for (const type of ['L', 'H']) {
    let bi = -1;
    for (let i = 0; i < field.length; i++) {
      const v = field[i]; if (!Number.isFinite(v)) continue;
      if (bi < 0 || (type === 'L' ? v < field[bi] : v > field[bi])) bi = i;
    }
    if (bi < 0) continue;
    const x = bi % nx, y = Math.floor(bi / nx);
    if (x < 2 || y < 2 || x > nx - 3 || y > ny - 3) continue;
    const c = { type, val: field[bi], prom: Infinity, x, y, lon: g.lon_min + x * g.dx, lat: g.lat_max - y * g.dy, global: true };
    const near = kept.findIndex((k) => k.type === type && Math.hypot(k.x - x, k.y - y) < minSep);
    if (near >= 0) kept[near] = c; else kept.push(c);          // the symbol sits on the true minimum / maximum
  }
  return kept;
}

const FRAME_CACHE_LIMIT = 36;
let frameWorker = null, workerSeq = 0;
const workerJobs = new Map();
try {
  frameWorker = new Worker("frame-worker.js");
  frameWorker.onmessage = ({data}) => {
    const job = workerJobs.get(data.id);
    if (!job) return;
    workerJobs.delete(data.id);
    data.error ? job.reject(Error(data.error)) : job.resolve(data.frame);
  };
  frameWorker.onerror = () => {
    frameWorker.terminate(); frameWorker = null;
    for (const job of workerJobs.values()) job.reject(Error("decode worker failed"));
    workerJobs.clear();
  };
} catch (_) { frameWorker = null; }

async function decodeFrame(buffer, expected) {
  if (frameWorker) {
    try {
      // Keep original buffer for a worker failure fallback.
      return await new Promise((resolve,reject) => {
        const id=++workerSeq;
        workerJobs.set(id,{resolve,reject});
        const copy=buffer.slice(0);
        frameWorker.postMessage({id,buffer:copy,expected},[copy]);
      });
    } catch (err) { if (frameWorker) throw err; }
  }
  return FrameCodec.decode(fflate.unzipSync(new Uint8Array(buffer)),expected);
}

function lruSet(cache,key,value,limit) {
  cache.delete(key); cache.set(key,value);
  while (cache.size>limit) cache.delete(cache.keys().next().value);
}
async function loadStepFrame(cycle, stepH) {
  if (cycle.comps) return comboFrame(cycle, stepH);
  const url=cycle.files[String(stepH)];
  if (!url) throw Error("Missing forecast step "+stepH);
  const key=url;
  if (state.cache.has(key)) {
    const frame=state.cache.get(key); lruSet(state.cache,key,frame,FRAME_CACHE_LIMIT); return frame;
  }
  if (state.inFlight.has(key)) return state.inFlight.get(key);
  const task=(async()=>{
    const res=await fetch(url, {cache:cycle.schema_version>=7?"default":"no-cache"});
    if (!res.ok) throw Error(`HTTP ${res.status} fetching ${url}`);
    const frame=await decodeFrame(await res.arrayBuffer(),{
      id:cycle.id,step:stepH,nx:cycle.grid.nx,ny:cycle.grid.ny,
      schema:cycle.schema_version,algorithm:cycle.algorithm_version
    });
    lruSet(state.cache,key,frame,FRAME_CACHE_LIMIT);
    return frame;
  })();
  state.inFlight.set(key,task);
  try { return await task; } finally { state.inFlight.delete(key); }
}

async function cumulativeGrid(cycle, stepH, field, requestId) {
  const key=(cycle.revision||cycle.id)+":"+field;
  let cache=state.cumulative.get(key);
  if (!cache) { cache=new Map(); lruSet(state.cumulative,key,cache,4); }
  const n=cycle.grid.nx*cycle.grid.ny;
  let best=0;
  for (const h of cache.keys()) if (h<=stepH&&h>best) best=h;
  let total=best?new Float32Array(cache.get(best)):new Float32Array(n);
  const pending=cycle.steps.filter(h=>h>best&&h<=stepH);
  for(let j=0;j<pending.length;j+=4) {
    if (requestId!==state.requestId) return null;
    const hs=pending.slice(j,j+4);
    const frames=await Promise.all(hs.map(h=>loadStepFrame(cycle,h)));
    if (requestId!==state.requestId) return null;
    for(let k=0;k<frames.length;k++){
      const a=frames[k].arrays[field]; if(!a) throw Error("Missing accumulation field "+field);
      for(let i=0;i<n;i++) total[i]+=a[i];
      cache.set(hs[k],new Float32Array(total));
    }
  }
  return total;
}

// ---------------------------------------------------------------- AIFS + AIGFS blend
// Local probability-matched mean (Ebert 2001; Clark 2017, local version). The two-model mean sets WHERE precipitation falls;
// within each ~10° neighborhood its values are replaced, rank for rank, by the pooled distribution of both models (each
// adjacent pair of pooled values averaged). Placement comes from the consensus, amounts keep the sharper model's peaks
// instead of the flattened average, and the neighborhood total equals the plain mean's total.
const PMM_TILE = 8, PMM_HALO = 16;
function lpmm(a, b, nx, ny) {
  const out = new Float32Array(nx * ny), side = PMM_TILE + 2 * PMM_HALO;
  const mBuf = new Float32Array(side * side), pBuf = new Float32Array(2 * side * side);
  const lowerBound = (arr, v) => { let lo = 0, hi = arr.length; while (lo < hi) { const m = (lo + hi) >> 1; if (arr[m] < v) lo = m + 1; else hi = m; } return lo; };
  const upperBound = (arr, v) => { let lo = 0, hi = arr.length; while (lo < hi) { const m = (lo + hi) >> 1; if (arr[m] <= v) lo = m + 1; else hi = m; } return lo; };
  for (let r0 = 0; r0 < ny; r0 += PMM_TILE) for (let c0 = 0; c0 < nx; c0 += PMM_TILE) {
    const r1 = Math.min(ny, r0 + PMM_TILE), c1 = Math.min(nx, c0 + PMM_TILE);
    let wet = false;
    for (let r = r0; r < r1 && !wet; r++) for (let c = c0; c < c1; c++) { const i = r * nx + c; if (a[i] > 0 || b[i] > 0 || !Number.isFinite(a[i]) || !Number.isFinite(b[i])) { wet = true; break; } }
    if (!wet) continue;          // both models dry across the tile: stays 0
    const ra = Math.max(0, r0 - PMM_HALO), rb = Math.min(ny, r1 + PMM_HALO), ca = Math.max(0, c0 - PMM_HALO), cb = Math.min(nx, c1 + PMM_HALO);
    let nm = 0, np = 0, zm = 0, zp = 0;          // only positive values are sorted; zeros are counted
    for (let r = ra; r < rb; r++) for (let c = ca; c < cb; c++) {
      const i = r * nx + c, x = a[i], y = b[i];
      if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
      const m = (x + y) / 2;
      if (m > 0) mBuf[nm++] = m; else zm++;
      if (x > 0) pBuf[np++] = x; else zp++;
      if (y > 0) pBuf[np++] = y; else zp++;
    }
    const M = mBuf.subarray(0, nm).sort(), P = pBuf.subarray(0, np).sort();
    const pooled = (j) => (j < zp ? 0 : P[j - zp]);
    for (let r = r0; r < r1; r++) for (let c = c0; c < c1; c++) {
      const i = r * nx + c, x = a[i], y = b[i];
      if (!Number.isFinite(x) || !Number.isFinite(y)) { out[i] = Number.isFinite(x) ? x : y; continue; }
      const v = Math.fround((x + y) / 2);
      if (v <= 0) continue;
      const k = zm + ((lowerBound(M, v) + upperBound(M, v) - 1) >> 1);          // mid-rank of ties, counting the zeros below
      out[i] = (pooled(2 * k) + pooled(2 * k + 1)) / 2;
    }
  }
  return out;
}
const PROBS = ['ptype_rain_prob', 'ptype_snow_prob', 'ptype_sleet_prob', 'ptype_frzr_prob'];
const WET_6H = 0.024;
function blendArrays(A, G, nx, ny) {
  const out = {}, n = nx * ny;
  for (const k of Object.keys(A)) {
    const x = A[k], y = G[k];
    if (!y || k === 'ptype' || k === 'ptype_mix' || PROBS.includes(k)) continue;
    if (k === 'swe_6h_in' || k === 'snow_6h_in') continue;
    if (k === 'precip_6h_in') { out[k] = lpmm(x, y, nx, ny); continue; }
    const o = new Float32Array(n);
    for (let i = 0; i < n; i++) o[i] = Number.isFinite(x[i]) && Number.isFinite(y[i]) ? (x[i] + y[i]) / 2 : (Number.isFinite(x[i]) ? x[i] : y[i]);
    out[k] = o;
  }
  // Snow water and snowfall: the plain mean scaled by the same factor the PMM applied to the liquid at that cell.
  for (const k of ['swe_6h_in', 'snow_6h_in']) if (A[k] && G[k]) {
    const o = new Float32Array(n), P = out.precip_6h_in, x = A[k], y = G[k];
    for (let i = 0; i < n; i++) { const m = (A.precip_6h_in[i] + G.precip_6h_in[i]) / 2, s = (x[i] + y[i]) / 2; o[i] = m > 0 ? s * P[i] / m : s; }
    out[k] = o;
  }
  // Type: average the type scores of the models that are wet there and take the top one; "Mix" where the models disagree.
  if (A.ptype && G.ptype && A.ptype_rain_prob && G.ptype_rain_prob) {
    const pt = new Uint8Array(n), mix = new Uint8Array(n), pr = PROBS.map(() => new Uint8Array(n)), wetP = out.precip_6h_in;
    for (let i = 0; i < n; i++) {
      const wa = A.ptype[i] > 0, wg = G.ptype[i] > 0, w = (wa ? 1 : 0) + (wg ? 1 : 0);
      let best = 0, top = -1;
      for (let t = 0; t < 4; t++) {
        const v = w ? ((wa ? A[PROBS[t]][i] : 0) + (wg ? G[PROBS[t]][i] : 0)) / w : (A[PROBS[t]][i] + G[PROBS[t]][i]) / 2;
        pr[t][i] = Math.round(v);
        if (v > top) { top = v; best = t + 1; }
      }
      if (!w || !(wetP[i] >= WET_6H)) continue;
      pt[i] = best;
      mix[i] = (wa && wg && A.ptype[i] !== G.ptype[i]) || (wa && A.ptype_mix && A.ptype_mix[i]) || (wg && G.ptype_mix && G.ptype_mix[i]) ? 1 : 0;
    }
    out.ptype = pt; out.ptype_mix = mix; PROBS.forEach((k, t) => { out[k] = pr[t]; });
  }
  return out;
}
async function comboFrame(cycle, stepH) {
  const key = 'combo|' + cycle.revision + '|' + stepH;
  if (state.cache.has(key)) { const f = state.cache.get(key); lruSet(state.cache, key, f, FRAME_CACHE_LIMIT); return f; }
  if (state.inFlight.has(key)) return state.inFlight.get(key);
  const task = (async () => {
    const [fa, fg] = await Promise.all(cycle.comps.map((c) => loadStepFrame(c.cycle, stepH + c.off)));
    const { nx, ny } = cycle.grid, late = cycle.comps.find((c) => !c.off);
    const frame = { header: Object.assign({}, (late === cycle.comps[0] ? fa : fg).header, { cycle_id: cycle.id, step_h: stepH }), arrays: blendArrays(fa.arrays, fg.arrays, nx, ny), parts: [fa, fg] };
    lruSet(state.cache, key, frame, FRAME_CACHE_LIMIT);
    return frame;
  })();
  state.inFlight.set(key, task);
  try { return await task; } finally { state.inFlight.delete(key); }
}
// One model's sum over the blend's window: hours are counted from the newer run's start, so the older run is offset and its
// run total starts at the same time (its accumulation before the newer run began is subtracted).
async function compSums(comp, stepH, fields, requestId) {
  const c = comp.cycle, o = comp.off, n = c.grid.nx * c.grid.ny;
  if (S.windowH === 'total') {
    return Promise.all(fields.map(async (f) => {
      const t = await cumulativeGrid(c, stepH + o, f, requestId);
      if (!t || !o) return t;
      const base = await cumulativeGrid(c, o, f, requestId); if (!base) return null;
      const out = new Float32Array(n); for (let i = 0; i < n; i++) out[i] = t[i] - base[i]; return out;
    }));
  }
  const frames = await Promise.all(windowSteps(S.cycle, stepH).map((s) => loadStepFrame(c, s + o)));
  return fields.map((f) => { const out = new Float32Array(n); for (const fr of frames) { const a = fr.arrays[f]; for (let i = 0; i < n; i++) out[i] += a[i]; } return out; });
}
async function comboSums(cycle, stepH, fields, requestId) {
  const [sa, sg] = await Promise.all(cycle.comps.map((c) => compSums(c, stepH, fields, requestId)));
  if (sa.some((x) => !x) || sg.some((x) => !x)) return null;
  const { nx, ny } = cycle.grid, n = nx * ny;
  const merged = fields.map((f, k) => {
    if (S.model !== 'diff') return lpmm(sa[k], sg[k], nx, ny);
    const d = new Float32Array(n); for (let i = 0; i < n; i++) d[i] = sg[k][i] - sa[k][i]; return d;
  });
  return { merged, parts: [sa[0], sg[0]] };
}

// ---------------------------------------------------------------- map and its panes
const map = L.map('map', { minZoom: 3, maxZoom: 10, zoomSnap: 0.5, zoomDelta: 0.5, wheelPxPerZoomLevel: 90, zoomAnimation: false, fadeAnimation: false, markerZoomAnimation: false });
for (const [n, z] of [['base', 200], ['wx', 250], ['iso', 280], ['bnd', 300], ['tags', 320]]) { const p = map.createPane(n); p.style.zIndex = z; p.style.pointerEvents = 'none'; }
map.fitBounds(REGIONS.conus);
map.setMaxBounds([[15, -140], [59, -50]]);
L.control.scale({ metric: false, position: 'bottomright' }).addTo(map);
map.attributionControl.setPrefix(false);
map.attributionControl.addAttribution(`ECMWF AIFS Single (CC-BY-4.0) &middot; NOAA AIGFS &middot; Natural Earth &middot; GeoNames &middot; ${CREDIT}`);
BM.init(map);
BM.load('basemap.json');

function makeCanvas(pane, cls) { const c = document.createElement('canvas'); c.className = cls; c.style.position = 'absolute'; map.getPane(pane).appendChild(c); return c; }
const wxCanvas = makeCanvas('wx', 'aifs-grid-canvas'), isoCanvas = makeCanvas('iso', 'aifs-iso-canvas'), tagCanvas = makeCanvas('tags', 'aifs-annotation-canvas');
function fit(c) {          // canvas exactly over the map window; returns a context in CSS pixels
  const size = map.getSize(), dpr = Math.min(window.devicePixelRatio || 1, 2);
  c.width = Math.max(1, Math.round(size.x * dpr)); c.height = Math.max(1, Math.round(size.y * dpr));
  c.style.width = `${size.x}px`; c.style.height = `${size.y}px`;
  L.DomUtil.setPosition(c, map.containerPointToLayerPoint([0, 0]));
  const ctx = c.getContext('2d'); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, size.x, size.y);
  return { ctx, W: size.x, H: size.y };
}

// ---------------------------------------------------------------- forecast colors
function colorAt(i, v) {          // [r,g,b] or null for cell i with mapped value v
  if (!Number.isFinite(v)) return null;
  if (isDiff()) {
    const k = binOf(DIFF_STEPS[S.product], Math.abs(v));
    return k < 0 ? null : (v > 0 ? RGB_DPOS : RGB_DNEG)[k];
  }
  if (S.product === 'ptype') {
    if (v < RATE_BINS[0]) return null;
    const a = S.frame.arrays, raw = a.ptype ? a.ptype[i] : 0;
    if (!raw) return null;
    const code = a.ptype_mix && a.ptype_mix[i] === 1 ? 5 : raw;
    return RGB_RATE[code][Math.max(0, binOf(RATE_BINS, v))];
  }
  const bins = S.product === 'snow' ? SNOW_BINS : QPF_BINS, k = binOf(bins, v);
  return k < 0 ? null : (S.product === 'snow' ? RGB_SNOW : RGB_QPF)[k];
}
const RGB_RATE = Object.fromEntries(Object.entries(RATE_COLORS).map(([k, v]) => [k, v.map(rgb)]));
const RGB_SNOW = SNOW_COLORS.map(rgb), RGB_QPF = QPF_COLORS.map(rgb);

let cellCanvas = null, cellKey = null, offCanvas = null, codeCache = null;
function typeCodes() {          // per cell: 0 dry, 1-4 type, 5 mix
  if (codeCache && codeCache.frame === S.frame) return codeCache.codes;
  const a = S.frame.arrays, codes = new Uint8Array(a.ptype.length);
  for (let i = 0; i < codes.length; i++) codes[i] = a.ptype[i] && a.ptype_mix && a.ptype_mix[i] === 1 ? 5 : a.ptype[i];
  codeCache = { frame: S.frame, codes };
  return codes;
}
// Smooth precipitation type. Bilinear weights of the four surrounding cells: the field is drawn where the wet cells carry at
// least half the weight (a smooth edge midway between wet and dry cells, the same area as the grid cells), the type is the one
// with the most weight, and the rate is the weighted mean of the wet cells (so edges don't fade).
const PT_W = new Float32Array(6);
function ptypeColor(codes, rate, i00, i01, i10, i11, tx, ty) {
  PT_W.fill(0);
  const w00 = (1 - tx) * (1 - ty), w01 = tx * (1 - ty), w10 = (1 - tx) * ty, w11 = tx * ty;
  let wet = 0, sum = 0, c;
  if ((c = codes[i00])) { PT_W[c] += w00; wet += w00; sum += rate[i00] * w00; }
  if ((c = codes[i01])) { PT_W[c] += w01; wet += w01; sum += rate[i01] * w01; }
  if ((c = codes[i10])) { PT_W[c] += w10; wet += w10; sum += rate[i10] * w10; }
  if ((c = codes[i11])) { PT_W[c] += w11; wet += w11; sum += rate[i11] * w11; }
  if (wet < 0.5) return null;
  const v = sum / wet; if (v < RATE_BINS[0]) return null;
  let best = 1; for (let c = 2; c <= 5; c++) if (PT_W[c] > PT_W[best]) best = c;
  return RGB_RATE[best][Math.max(0, binOf(RATE_BINS, v))];
}
function drawWx() {
  const { ctx, W, H } = fit(wxCanvas);
  wxCanvas.style.opacity = String(S.opacity);
  const g = S.cycle && S.cycle.grid, grid = S.grid;
  if (!g || !grid || !S.frame) return;
  const z = map.getZoom(), worldSize = 256 * Math.pow(2, z), org = map.getPixelOrigin(), tl = map.containerPointToLayerPoint([0, 0]);
  const ox = org.x + tl.x, oy = org.y + tl.y;
  const X = (lon) => (lon + 180) / 360 * worldSize - ox;
  const Y = (lat) => (0.5 - Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360)) / (2 * Math.PI)) * worldSize - oy;
  if (S.cells) {
    // one image pixel per grid cell, stretched row by row onto Mercator (types are categories: never blended)
    const key = [grid, S.frame, S.product].join();
    if (cellKey !== key || !cellCanvas) {
      cellCanvas = cellCanvas || document.createElement('canvas');
      cellCanvas.width = g.nx; cellCanvas.height = g.ny;
      const c2 = cellCanvas.getContext('2d'), img = c2.createImageData(g.nx, g.ny);
      for (let i = 0; i < grid.length; i++) { const c = colorAt(i, grid[i]); if (c) { img.data[i * 4] = c[0]; img.data[i * 4 + 1] = c[1]; img.data[i * 4 + 2] = c[2]; img.data[i * 4 + 3] = 255; } }
      c2.putImageData(img, 0, 0); cellKey = key;
    }
    const x0 = X(g.lon_min - g.dx / 2), x1 = X(g.lon_max + g.dx / 2);
    ctx.imageSmoothingEnabled = false;
    for (let r = 0; r < g.ny; r++) {
      const lat = g.lat_max - r * g.dy, top = Y(lat + g.dy / 2), bottom = Y(lat - g.dy / 2);
      if (bottom < 0 || top > H) continue;
      ctx.drawImage(cellCanvas, 0, r, g.nx, 1, x0, top, x1 - x0, bottom - top);
    }
    return;
  }
  // bilinear between cell centers, then binned (precip type: see ptypeColor)
  const codes = S.product === 'ptype' ? typeCodes() : null;
  const step = z >= 6 ? 1 : 2, rw = Math.ceil(W / step), rh = Math.ceil(H / step);
  offCanvas = offCanvas || document.createElement('canvas');
  if (offCanvas.width !== rw || offCanvas.height !== rh) { offCanvas.width = rw; offCanvas.height = rh; }
  const octx = offCanvas.getContext('2d'), img = octx.createImageData(rw, rh), d = img.data;
  const cols = new Array(rw);
  for (let px = 0; px < rw; px++) {
    const lon = (ox + px * step) / worldSize * 360 - 180;
    if (lon < g.lon_min || lon > g.lon_max) continue;
    const fx = (lon - g.lon_min) / g.dx, x0 = Math.min(g.nx - 1, Math.floor(fx));
    cols[px] = [x0, Math.min(g.nx - 1, x0 + 1), fx - x0];
  }
  for (let py = 0; py < rh; py++) {
    const lat = Math.atan(Math.sinh(Math.PI * (1 - 2 * (oy + py * step) / worldSize))) * 180 / Math.PI;
    if (lat > g.lat_max || lat < g.lat_min) continue;
    const fy = (g.lat_max - lat) / g.dy, y0 = Math.min(g.ny - 1, Math.floor(fy)), y1 = Math.min(g.ny - 1, y0 + 1), ty = fy - y0;
    for (let px = 0; px < rw; px++) {
      const c = cols[px]; if (!c) continue;
      const [x0, x1, tx] = c;
      let col;
      if (codes) col = ptypeColor(codes, grid, y0 * g.nx + x0, y0 * g.nx + x1, y1 * g.nx + x0, y1 * g.nx + x1, tx, ty);
      else col = colorAt(-1, (grid[y0 * g.nx + x0] * (1 - tx) + grid[y0 * g.nx + x1] * tx) * (1 - ty) + (grid[y1 * g.nx + x0] * (1 - tx) + grid[y1 * g.nx + x1] * tx) * ty);
      if (!col) continue;
      const o = (py * rw + px) * 4; d[o] = col[0]; d[o + 1] = col[1]; d[o + 2] = col[2]; d[o + 3] = 255;
    }
  }
  octx.putImageData(img, 0, 0);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(offCanvas, 0, 0, rw * step, rh * step);
}

// ---------------------------------------------------------------- contours
const frameKey = () => `${S.cycle.revision || S.cycle.id}|${S.model}|${S.frame.header.step_h}`;
function contoursFor(key) {          // [{level, color, width, dash, tag, paths}] for one overlay, cached per frame
  const spec = LINES[key], f = S.frame, g = S.cycle.grid, field = f.arrays[spec.field];
  if (!field) return [];
  const ck = `${frameKey()}:${key}:${S.theme}`;
  if (S.contourCache.has(ck)) return S.contourCache.get(ck);
  const sm = smoothGrid(field, g.nx, g.ny, spec.smooth, !!spec.mask);
  let out;
  if (key === 'thickness') out = buildContours(sm, g, THK_INT).filter((c) => c.level >= 468 && c.level <= 600)
    .map((c) => Object.assign(thkStyle(c.level, S.theme === 'dark'), { level: c.level, paths: c.paths, tag: `${c.level} dam`, prio: c.level === THK_REF ? 3 : 1 }));
  else if (key === 'mslp') out = buildContours(sm, g, ISOBAR_MB).map((c) => ({ level: c.level, paths: c.paths, color: S.theme === 'dark' ? '#cfd8dc' : spec.color, width: spec.width, dash: [], tag: `${Math.round(c.level)} mb`, prio: 2 }));
  else out = spec.levels.map(([lvl, color, tag]) => { const c = buildContours(sm, g, 1, [lvl])[0]; return c && { level: lvl, paths: c.paths, color, width: spec.width, dash: spec.dash || [], tag, prio: 4 }; }).filter(Boolean);
  lruSet(S.contourCache, ck, out, 60);
  return out;
}
const shownLines = () => (S.frame ? Object.keys(LINES).filter((k) => S.over.has(k) && has(LINES[k].field)) : []);

function drawIso() {
  const { ctx, W, H } = fit(isoCanvas), bounds = { l: 0, r: W, t: 0, b: H }, tags = [];
  const visible = { tw: 0, warm: 0, mslp: 0, thickness: 0 };
  S.iso = { tags, visible };
  if (!S.frame) return;
  const project = (lon, lat) => { const p = map.latLngToContainerPoint([lat, lon]); return [p.x, p.y]; };
  ctx.lineJoin = 'round';
  for (const key of shownLines()) {
    for (const c of contoursFor(key)) {
      const runs = [];
      for (const path of c.paths) for (const run of U.visibleRuns(path.map(([lon, lat]) => project(lon, lat)), bounds)) runs.push(run);
      if (!runs.length) continue;
      visible[key] += runs.length;
      const stroke = (style, width, dash, cap) => {
        ctx.strokeStyle = style; ctx.lineWidth = width; ctx.lineCap = cap; ctx.setLineDash(dash); ctx.beginPath();
        for (const pts of runs) pts.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
        ctx.stroke();
      };
      // a thin pale casing keeps lines readable over the colors without making a dense field of isobars look heavy
      const casing = S.theme === 'dark' ? 'rgba(8,12,16,0.5)' : 'rgba(255,255,255,0.55)';
      stroke(casing, c.width + 1.4, [], 'round');
      ctx.globalAlpha = key === 'mslp' || key === 'thickness' ? 0.85 : 1;
      stroke(c.color, c.width, c.dash, c.dash.length ? 'butt' : 'round');
      ctx.globalAlpha = 1;
      for (const pts of runs) for (const anchors of U.anchorGroups(pts, c.prio >= 3 ? 360 : 460, 60)) tags.push({ anchors, text: c.tag, color: c.color, prio: c.prio, len: U.pathLength(pts), key });
    }
  }
  ctx.setLineDash([]);
  isoCanvas.dataset.twSurfacePaths = String(visible.tw); isoCanvas.dataset.twAloftPaths = String(visible.warm);
}

// tags, H/L and station values go on the top canvas, around the base map's place names (BM.labelBoxes)
function drawTags() {
  const { ctx, W, H } = fit(tagCanvas), dark = S.theme === 'dark';
  const blocked = (BM.labelBoxes || []).map((r) => ({ l: r[0], t: r[1], r: r[2], b: r[3] }));
  for (const el of document.querySelectorAll('.leaflet-control-zoom, .leaflet-control-scale, .leaflet-control-attribution, #legend:not(.min)')) {
    const b = el.getBoundingClientRect(), o = map.getContainer().getBoundingClientRect();
    blocked.push({ l: b.left - o.left - 4, r: b.right - o.left + 4, t: b.top - o.top - 4, b: b.bottom - o.top + 4 });
  }
  const layout = new U.LabelLayout({ l: 0, r: W, t: 0, b: H }, blocked), placed = [];
  if (!S.frame) { tagCanvas.dataset.labelCount = '0'; tagCanvas.dataset.labelText = ''; return; }
  const project = (lon, lat) => { const p = map.latLngToContainerPoint([lat, lon]); return [p.x, p.y]; };
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.lineJoin = 'round';
  // 1. H and L (WPC style: big letter, central pressure under it)
  if (S.over.has('hl') && has('msl_mb')) {
    const hlBoxes = [], hit = (a, b) => a.l < b.r && a.r > b.l && a.t < b.b && a.b > b.t;
    for (const c of [...S.hl].sort((a, b) => b.prom - a.prom)) {
      const [x, y] = project(c.lon, c.lat), color = c.type === 'H' ? BLUE : RED, text = `${Math.round(c.val)} mb`;
      if (x < 0 || y < 0 || x > W || y > H) continue;
      ctx.font = `600 11px ${FONT}`;
      const w = Math.max(26, ctx.measureText(text).width + 8), box = { l: x - w / 2, r: x + w / 2, t: y - 16, b: y + 22 };
      if (hlBoxes.some((b) => hit(b, box)) || blocked.slice((BM.labelBoxes || []).length).some((b) => hit(b, box))) continue;
      hlBoxes.push(box); layout.boxes.push(box);          // line labels and station values keep clear of it
      ctx.lineWidth = 4; ctx.strokeStyle = dark ? 'rgba(8,12,16,0.9)' : 'rgba(255,255,255,0.92)'; ctx.fillStyle = color;
      ctx.font = `800 24px ${FONT}`; ctx.strokeText(c.type, x, y - 3); ctx.fillText(c.type, x, y - 3);
      ctx.font = `700 11px ${FONT}`; ctx.lineWidth = 3; ctx.strokeText(text, x, y + 15); ctx.fillText(text, x, y + 15);
      placed.push(c.type);
    }
  }
  // 2. line labels, wet-bulbs first: the line is broken under the label (cut out of the line canvas) and the text is drawn in
  // the line's color with a thin halo, so it reads over any color without a box
  const done = [], iso = isoCanvas.getContext('2d');
  ctx.font = `600 10.5px ${FONT}`;
  for (const t of (S.iso.tags || []).sort((a, b) => b.prio - a.prio || b.len - a.len)) {
    for (const [x, y] of t.anchors) {
      if (done.some((d) => d.text === t.text && Math.hypot(d.x - x, d.y - y) < 260)) continue;
      const w = ctx.measureText(t.text).width + 6, box = { l: x - w / 2, r: x + w / 2, t: y - 7, b: y + 7 };
      if (!layout.claim(box, 2)) continue;
      iso.save(); iso.globalCompositeOperation = 'destination-out'; iso.fillRect(box.l, box.t, w, 14); iso.restore();
      ctx.lineWidth = 3; ctx.strokeStyle = dark ? 'rgba(8,12,16,0.9)' : 'rgba(255,255,255,0.95)'; ctx.strokeText(t.text, x, y + 0.5);
      ctx.fillStyle = dark && t.key === 'mslp' ? '#e6eaee' : t.color; ctx.fillText(t.text, x, y + 0.5);
      done.push({ x, y, text: t.text }); placed.push(t.text); break;
    }
  }
  // 3. station values: a chip next to each place name the base map drew (totals only)
  if (S.product !== 'ptype' && S.over.has('stations') && S.grid) {
    const min = S.product === 'snow' ? 0.1 : 0.01, fmt = S.product === 'snow' ? U.snow : U.precip;
    ctx.font = `700 11px ${FONT}`;
    let n = 0;
    for (const t of BM.towns || []) {
      const v = sampleBilinear(S.grid, t.lat, t.lon);
      if (!(v >= min)) continue;
      const text = `${fmt(v)}"`, w = ctx.measureText(text).width + 8, [l, tp, r, b] = t.box, cy = (tp + b) / 2;
      for (const box of [{ l: r + 2, r: r + 2 + w, t: cy - 8, b: cy + 8 }, { l: l - 2 - w, r: l - 2, t: cy - 8, b: cy + 8 }, { l: (l + r) / 2 - w / 2, r: (l + r) / 2 + w / 2, t: b + 1, b: b + 17 }]) {
        if (!layout.claim(box, 1)) continue;
        const col = colorAt(-1, v), fill = col ? `rgb(${col.join(',')})` : '#fff', lum = col ? (0.299 * col[0] + 0.587 * col[1] + 0.114 * col[2]) : 255;
        ctx.fillStyle = fill; ctx.beginPath(); ctx.roundRect(box.l, box.t, w, 16, 4); ctx.fill();
        ctx.strokeStyle = 'rgba(26,34,48,0.55)'; ctx.lineWidth = 1; ctx.stroke();
        ctx.fillStyle = lum > 140 ? '#1a2230' : '#fff'; ctx.fillText(text, (box.l + box.r) / 2, (box.t + box.b) / 2 + 0.5);
        n++; break;
      }
    }
    tagCanvas.dataset.stationValues = String(n);
  }
  tagCanvas.dataset.labelCount = String(placed.length); tagCanvas.dataset.labelText = placed.join(' | ');
}
function sampleBilinear(grid, lat, lon) {
  const g = S.cycle.grid;
  if (lat > g.lat_max || lat < g.lat_min || lon < g.lon_min || lon > g.lon_max) return NaN;
  const fx = (lon - g.lon_min) / g.dx, fy = (g.lat_max - lat) / g.dy, x0 = Math.floor(fx), y0 = Math.floor(fy);
  const x1 = Math.min(g.nx - 1, x0 + 1), y1 = Math.min(g.ny - 1, y0 + 1), tx = fx - x0, ty = fy - y0;
  return (grid[y0 * g.nx + x0] * (1 - tx) + grid[y0 * g.nx + x1] * tx) * (1 - ty) + (grid[y1 * g.nx + x0] * (1 - tx) + grid[y1 * g.nx + x1] * tx) * ty;
}
function recomputeHL() {
  S.hl = [];
  if (!S.frame || !S.over.has('hl') || !has('msl_mb')) return;
  const g = S.cycle.grid, ck = `${frameKey()}:hl`;
  if (!S.contourCache.has(ck)) lruSet(S.contourCache, ck, findHighLowCenters(smoothGrid(S.frame.arrays.msl_mb, g.nx, g.ny, 2), g), 60);
  S.hl = S.contourCache.get(ck);
}
let drawQueued = false;
function redraw() {          // everything over the base map
  if (drawQueued) return;
  drawQueued = true;
  requestAnimationFrame(() => { drawQueued = false; drawWx(); recomputeHL(); drawIso(); drawTags(); legend(); });
}
map.on('moveend resize', redraw);
function drawLines() { recomputeHL(); drawIso(); drawTags(); }
BM.onDraw = () => drawLines();          // the place names moved: put labels and values around them again

// ---------------------------------------------------------------- legend
function wetBulbNote() {
  if (!S.frame || !['tw', 'warm'].some((k) => S.over.has(k))) return '';
  if (!has('tw2m_f') && !has('tw_aloft_max_f')) return isLegacy() ? 'Wet-bulb lines: this older cycle has no wet-bulb fields; the next pipeline run rebuilds it with them.' : 'Wet-bulb lines: no valid samples in this frame.';
  const v = S.iso.visible || {}, miss = [];
  if (S.over.has('tw') && has('tw2m_f') && !v.tw) miss.push('surface');
  if (S.over.has('warm') && has('tw_aloft_max_f') && !v.warm) miss.push('aloft');
  return miss.length ? `No ${miss.join(' or ')} wet-bulb 28/32°F line in this view.` : '';
}
function legend() {
  const el = $('#legend'), bins = (labels, colors) => '<div class="bins">' + labels.map((t, k) => `<i><b style="background:${colors[k]}"></b>${t}</i>`).join('') + '</div>';
  let html;
  if (S.product === 'ptype') {
    html = '<b class="t">6-Hour Precip Rate &amp; Ending Type</b>'
      + `<div class="sub">in/hr, 6-hour average liquid equivalent${S.frame ? ` · max ${U.rate(S.max)}` : ''}</div>`
      + TYPE_ORDER.map((c) => `<div class="rate"><span>${TYPE_NAME[c]}</span>${bins(RATE_TICKS, RATE_COLORS[c])}</div>`).join('');
  } else if (isDiff()) {
    const snow = S.product === 'snow', f = snow ? U.snow : U.precip, st = DIFF_STEPS[S.product];
    const win = S.windowH === 'total' ? `Total since ${S.cycle ? S.cycle.startLabel : ""}` : `${S.windowH}-Hour`, lab = (v) => String(v).replace(/^0\./, '.');
    html = `<b class="t">${win} ${snow ? 'Snowfall' : 'Precipitation'}: AIGFS − AIFS</b>`
      + `<div class="sub">inches${snow ? '' : ' of liquid'}${S.frame ? ` · range ${f(S.min)}" to +${f(S.max)}"` : ''}</div>`
      + `<div class="rate"><span>AIGFS higher</span>${bins(st.map((v) => '+' + lab(v)), DIFF_POS)}</div>`
      + `<div class="rate"><span>AIFS higher</span>${bins(st.map((v) => '−' + lab(v)), DIFF_NEG)}</div>`;
  } else {
    const snow = S.product === 'snow', h = S.steps.length * 6, total = S.windowH === 'total';
    const win = total ? (S.cycle && S.cycle.comps ? `Blend Total since ${S.cycle ? S.cycle.startLabel : ""}` : `Run Total (F000–F${String(h).padStart(3, '0')})`) : `${S.cycle && S.cycle.comps ? "Blend " : ""}${S.windowH}-Hour`;
    const part = !total && h && h < S.windowH ? ` · first ${h} h only` : '';
    html = `<b class="t">${win} ${snow ? 'Snowfall' : 'Total Precipitation'}</b>`
      + `<div class="sub">inches${snow ? '' : ' of liquid'}${S.frame ? ` · max ${snow ? U.snow(S.max) : U.precip(S.max)}"` : ''}${part}</div>`
      + (snow ? bins(SNOW_BINS.map((v, k) => (k === SNOW_BINS.length - 1 ? '36+' : String(v))), SNOW_COLORS)
        : bins(QPF_BINS.map((v, k) => (k === QPF_BINS.length - 1 ? '30+' : String(v).replace(/^0\./, '.'))), QPF_COLORS));
  }
  const rows = [], dark = S.theme === 'dark', sw = (color, dash) => `<i style="background:${dash ? `repeating-linear-gradient(90deg,${color} 0 5px,#fff 5px 8px)` : color}"></i>`;
  for (const k of shownLines().reverse()) {
    if (k === 'tw' || k === 'warm') rows.push(`<div><span>${LINES[k].name}</span><span>${sw(RED, k === 'warm')}32°F</span><span>${sw(BLUE, k === 'warm')}28°F</span></div>`);
    else if (k === 'mslp') rows.push(`<div><span>Pressure</span><span>${sw(dark ? '#cfd8dc' : '#37474f')}every 4 mb</span>${S.over.has('hl') ? '<span><b style="color:#1f4fd8">H</b> / <b style="color:#e31a1c">L</b> mb</span>' : ''}</div>`);
    else rows.push(`<div><span>1000–500 mb</span><span>${sw(thkStyle(540, dark).color)}540 dam</span><span>${sw(thkStyle(534, dark).color, true)}&lt;540</span><span>${sw(thkStyle(546, dark).color, true)}&gt;540</span></div>`);
  }
  if (rows.length) html += `<div class="lines">${rows.join('')}</div>`;
  const note = wetBulbNote();
  if (note) html += `<div class="note">${note}</div>`;
  if (el.innerHTML !== html) el.innerHTML = html;
}

// ---------------------------------------------------------------- value next to the cursor, and point details on click
function cellAt(ll) {
  const g = S.cycle && S.cycle.grid;
  if (!g || !S.grid || !S.frame) return -1;
  const c = Math.round((ll.lng - g.lon_min) / g.dx), r = Math.round((g.lat_max - ll.lat) / g.dy);
  return c < 0 || r < 0 || c >= g.nx || r >= g.ny ? -1 : r * g.nx + c;
}
function typeOf(i) { const a = S.frame.arrays, raw = a.ptype ? a.ptype[i] : 0; return raw && a.ptype_mix && a.ptype_mix[i] === 1 ? 5 : raw; }
function valueText(ll) {          // "Type - value", nothing where there is nothing to show
  const i = cellAt(ll);
  if (i < 0) return null;
  if (S.product === 'ptype') { const t = typeOf(i); return t ? `${TYPE_NAME[t]} - ${U.rate(S.grid[i])} in/hr` : null; }
  const v = sampleBilinear(S.grid, ll.lat, ll.lng);
  if (isDiff()) { const f = S.product === 'snow' ? U.snow : U.precip; return Math.abs(v) >= DIFF_STEPS[S.product][0] / 2 ? `AIGFS − AIFS: ${v > 0 ? '+' : '−'}${f(Math.abs(v))} in` : null; }
  if (S.product === 'snow') return v >= 0.05 ? `Snowfall - ${U.snow(v)} in` : null;
  return v >= 0.005 ? `Precipitation - ${U.precip(v)} in` : null;
}
let tipTimer = 0;
function hover(e) {
  const tip = $('#tip'), text = S.loading ? null : valueText(e.latlng);
  if (!text) { tip.hidden = true; return; }
  tip.textContent = text; tip.hidden = false;
  const W = map.getSize(), x = e.containerPoint.x, y = e.containerPoint.y;
  tip.style.left = `${x + 16 + tip.offsetWidth > W.x ? x - tip.offsetWidth - 14 : x + 16}px`;
  tip.style.top = `${y + 16 + tip.offsetHeight > W.y ? y - tip.offsetHeight - 14 : y + 16}px`;
}
map.on('mousemove', hover);
map.on('mouseout movestart zoomstart', () => { $('#tip').hidden = true; });
map.on('click', (e) => {
  if (matchMedia('(pointer: coarse)').matches) { hover(e); clearTimeout(tipTimer); tipTimer = setTimeout(() => { $('#tip').hidden = true; }, 6000); }
  if (cellAt(e.latlng) < 0) return;
  S.point = e.latlng; showPoint();
});
function showPoint() {
  const el = $('#point');
  if (!S.point || !S.frame) { el.hidden = true; return; }
  const ll = S.point, i = cellAt(ll);
  if (i < 0) { el.hidden = true; return; }
  const a = S.frame.arrays, g = S.cycle.grid, r = Math.floor(i / g.nx), c = i % g.nx, num = (k) => a[k] && Number.isFinite(a[k][i]);
  const lat = g.lat_max - r * g.dy, lon = g.lon_min + c * g.dx, t = typeOf(i), rows = [];
  const row = (k, v) => rows.push(`<tr><td>${k}</td><td>${v}</td></tr>`);
  const deg = (k) => `${U.degF(a[k][i])}°F`;
  if (S.product === 'ptype') {
    row('6-h average rate', `${U.rate(S.grid[i])} in/hr`); row('6-h liquid', `${U.precip(a.precip_6h_in[i])}"`);
    if (S.frame.parts) { const [x, y] = S.frame.parts.map((p) => p.arrays); row('AIFS · AIGFS 6-h liquid, type', `${U.precip(x.precip_6h_in[i])}" ${TYPE_NAME[x.ptype[i]]} · ${U.precip(y.precip_6h_in[i])}" ${TYPE_NAME[y.ptype[i]]}`); }
    if (num('swe_6h_in') && a.swe_6h_in[i] > 0) row('6-h snow, SWE, SLR', `${U.snow(a.snow_6h_in[i])}" · ${U.precip(a.swe_6h_in[i])}" · ${a.slr[i].toFixed(1)}:1`);
  } else {
    const v = sampleBilinear(S.grid, ll.lat, ll.lng), win = S.windowH === 'total' ? (S.parts ? 'Total' : 'Run-total') : `${S.windowH}-h`;
    const f = S.product === 'snow' ? U.snow : U.precip;
    if (S.parts) {
      const pa = sampleBilinear(S.parts[0], ll.lat, ll.lng), pg = sampleBilinear(S.parts[1], ll.lat, ll.lng);
      if (S.model === 'diff') row(`${win} AIGFS − AIFS`, `${v >= 0 ? '+' : '−'}${f(Math.abs(v))}"`);
      else row(`${win} ${S.product === 'snow' ? 'snowfall' : 'precipitation'} (blend)`, `${f(v)}"`);
      row('AIFS · AIGFS · plain mean', `${f(pa)}" · ${f(pg)}" · ${f((pa + pg) / 2)}"`);
    } else row(`${win} ${S.product === 'snow' ? 'snowfall' : 'precipitation'}`, `${f(v)}"`);
    if (S.product === 'snow' && S.aux && !S.parts) { const swe = sampleBilinear(S.aux, ll.lat, ll.lng); row('Snow water equivalent', `${U.precip(swe)}"`); if (swe > 0.001) row('Effective snow ratio', `${(v / swe).toFixed(1)}:1`); }
  }
  row('Type at valid time', TYPE_NAME[t]);
  if (a.ptype_rain_prob) row('Scores RA / SN / PL / FZRA', [a.ptype_rain_prob, a.ptype_snow_prob, a.ptype_sleet_prob, a.ptype_frzr_prob].map((x) => U.percent(x[i])).join(' / '));
  row('2-m temperature', deg('t2m_f'));
  if (num('tw2m_f')) row('Surface wet-bulb', deg('tw2m_f'));
  if (num('tw_aloft_max_f')) row('Max wet-bulb 925–700 mb', deg('tw_aloft_max_f'));
  if (num('wbz_ft_agl')) row('Wet-bulb zero', a.wbz_ft_agl[i] <= 0 ? 'at surface' : `${U.feet(a.wbz_ft_agl[i])} ft AGL`);
  if (num('msl_mb')) row('Sea-level pressure', `${U.fixed(a.msl_mb[i], 1)} mb`);
  if (num('thickness_dam')) row('1000–500 mb thickness', `${U.dam(a.thickness_dam[i])} dam`);
  el.innerHTML = `<button class="x" type="button" aria-label="Close">×</button><h3>${lat.toFixed(2)}°N, ${Math.abs(lon).toFixed(2)}°W</h3>
    <div class="sub">${timeText(S.frame.header.valid_time_utc, S.frame.header.step_h)}</div><table>${rows.join('')}</table>`;
  el.querySelector('.x').onclick = () => { S.point = null; el.hidden = true; };
  el.hidden = false; $('#about').hidden = true;
}

// ---------------------------------------------------------------- About
function about() {
  const c = S.cycle, sm = (S.frame && S.frame.header.snow_method) || (c && c.snow_method) || '';
  $('#about').innerHTML = `<button class="x" type="button" aria-label="Close">×</button><h3>About this viewer</h3>
    ${isLegacy() ? `<p><b>Older cycle (schema v${c.schema_version}).</b> Built with the previous algorithm; the next pipeline run replaces it.</p>` : ''}
    <p><b>Data:</b> the newest complete ${S.model === 'aigfs' ? 'NOAA AIGFS (operational AI GFS, 0.25°, from NOMADS)' : 'ECMWF AIFS Single (0.25°)'} 00Z or 12Z run, F006–F240 in 6-hour steps. Switch models with the Model menu. Units: inches, in/hr, °F, feet; pressure in mb, thickness in dam.</p>
    <p><b>Precip rate &amp; type:</b> the 6-hour liquid equivalent ÷ 6, colored by the type at the end of the interval. Type is the Birk et al. (2021) modified Bourgouin method on wet-bulb melting and refreezing energies from the terrain up through 200 mb, with the cloud-ice check. Ties at 100% use the unclipped score, and the AIFS native snow share counts as evidence of ice in cloud. Less than 0.024" in 6 h gets no type. <b>Mix</b> = a second type ≥ 25%, a confident change since the last step, or a 15–85% native snow share where the profile is marginal.</p>
    <p><b>Snowfall:</b> ${sm.startsWith('aifs_sf_') || !sm ? 'AIFS native snowfall water equivalent' : 'thermal snow share of total precipitation'} × a DGZ / ice-saturation / ascent / surface-wet-bulb snow ratio (4:1–25:1) × ground-melt efficiency (1 at a 34.7°F surface wet-bulb, 0 at 37.4°F).</p>
    ${S.model === 'aigfs' ? '<p><b>AIGFS differences:</b> AIGFS publishes no snowfall, 2-m dewpoint, surface pressure or terrain. Snow water equivalent is total precipitation × the Bourgouin snow share (snow score ÷ all scores, averaged over the interval); surface pressure comes from MSLP and the ECMWF 0.25° terrain; 2-m dewpoint from the specific humidity at the surface. Without a native snow share, a column with no melting layer over a sub-freezing surface is treated as ice-initiated (snow), so freezing drizzle from ice-free cloud is not diagnosed; warm-nose freezing rain and sleet are unaffected.</p>' : ''}
    ${MODELS[S.model].combo ? '<p><b>Blend and difference:</b> both models at the same valid time, totals counted from the start of the newer run. The blend\'s precipitation, snow water and snowfall use a local probability-matched mean: the two-model average decides where it falls, and within each ~10° neighborhood the amounts are reassigned, rank for rank, from both models\' values pooled together, so the heavier cores are kept instead of being averaged down while the area total matches the plain average. Type is the top of the type scores averaged over the models that are wet there; <b>Mix</b> where the models give different types. Pressure, thickness and wet-bulb lines are plain averages. Click a point to see each model\'s value. The difference map is AIGFS minus AIFS: purple where AIGFS is higher, orange where AIFS is higher.</p>' : ''}
    <p><b>Lines:</b> sea-level pressure every 4 mb with H/L centers; 1000–500 mb thickness every 6 dam (540 bold); surface wet-bulb 32°F (red) and 28°F (blue), and the same values dashed for the warmest wet-bulb between 925 and 700 mb. A dashed red line on the warm side of a cold surface means a warm nose: sleet or freezing rain.</p>
    <p>Hover for the value; click a point for every field there. Space plays, arrow keys step, Esc closes panels.</p>
    <p>${CREDIT}. Forecast data © ECMWF, CC-BY-4.0. Base map: Natural Earth, GeoNames, US Census Bureau.</p>`;
  $('#about').querySelector('.x').onclick = () => { $('#about').hidden = true; };
}

// ---------------------------------------------------------------- time and status text
function timeText(iso, stepH) {
  const d = new Date(iso), tz = S.utc ? 'UTC' : 'America/New_York';
  const s = new Intl.DateTimeFormat('en-US', { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: tz, timeZoneName: 'short' }).format(d);
  return `F${String(stepH).padStart(3, '0')} · ${s}`;
}
function statusText() {
  const c = S.cycle; if (!c) return;
  const init = new Date(c.init_time_utc), age = (Date.now() - init) / 3.6e6;
  const day = new Intl.DateTimeFormat('en-US', { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' }).format(init);
  const st = $('#status');
  if (c.comps) { st.textContent = `${MODELS[S.model].name} · ${c.label} · hours from ${c.startLabel}`; st.classList.toggle('old', age > 30); return; }
  st.textContent = `${MODELS[S.model].name} · ${c.cycle} ${day} run · F006–F${String(c.steps[c.steps.length - 1]).padStart(3, '0')}${c.source_channel === 'synthetic-demo' ? ' · DEMO DATA' : ''}${isLegacy() ? ' · Older algorithm (rebuilt on next pipeline run)' : ''}${age > 30 ? ' · old run' : ''}`;
  st.classList.toggle('old', age > 30);
}
function banner(msg) { const b = $('#banner'); b.textContent = msg || ''; b.hidden = !msg; }

// ---------------------------------------------------------------- choosing what to show
const PRODUCT_FIELDS = { snow: ['snow_6h_in', 'swe_6h_in'], precip: ['precip_6h_in'] };
function windowSteps(cycle, stepH) {
  if (S.product === 'ptype') return [stepH];
  return S.windowH === 'total' ? cycle.steps.filter((s) => s <= stepH) : cycle.steps.filter((s) => s <= stepH && s > stepH - S.windowH);
}
async function windowSums(cycle, stepH, fields, steps, requestId) {
  const n = cycle.grid.nx * cycle.grid.ny;
  if (S.windowH === 'total') {
    const latest = await loadStepFrame(cycle, stepH);
    return Promise.all(fields.map((f, k) => (k && !latest.arrays[f] ? null : cumulativeGrid(cycle, stepH, f, requestId))));
  }
  const frames = await Promise.all(steps.map((s) => loadStepFrame(cycle, s)));
  return fields.map((field, k) => {
    const out = new Float32Array(n);
    for (const fr of frames) {
      const a = fr.arrays[field];
      if (!a) { if (!k) throw Error('Missing ' + field); return null; }
      for (let i = 0; i < n; i++) out[i] += a[i];
    }
    return out;
  });
}
function prefetch(cycle, idx) {
  const run = () => { for (const j of [idx + 1, idx - 1, idx + 2]) { const h = cycle.steps[j]; if (!h || S.cycle !== cycle) continue;
    if (cycle.comps) for (const c of cycle.comps) loadStepFrame(c.cycle, h + c.off).catch(() => {});
    else loadStepFrame(cycle, h).catch(() => {}); } };
  (window.requestIdleCallback || setTimeout)(run, { timeout: 400 });
}
async function show(idx) {
  const cycle = S.cycle; if (!cycle) return;
  const requestId = ++S.requestId, product = S.product, windowH = S.windowH;
  const k = Math.max(0, Math.min(cycle.steps.length - 1, idx)), stepH = cycle.steps[k];
  S.stepIdx = k; $('#rngTime').value = String(k); S.loading = true; $('#btnPng').disabled = true;
  const steps = windowSteps(cycle, stepH), current = () => requestId === S.requestId && S.cycle === cycle && S.product === product && S.windowH === windowH;
  try {
    const n = cycle.grid.nx * cycle.grid.ny, latestP = loadStepFrame(cycle, stepH);
    let grid, aux = null, parts = null;
    if (product === 'ptype') {
      const a = (await latestP).arrays.precip_6h_in;
      grid = new Float32Array(n); for (let i = 0; i < n; i++) grid[i] = a[i] / 6;
    } else {
      if (cycle.comps) {
        const r = await comboSums(cycle, stepH, PRODUCT_FIELDS[product], requestId);
        if (!r || !current()) return;
        grid = r.merged[0]; aux = S.model === 'diff' ? null : r.merged[1] || null; parts = r.parts;
      } else {
        const sums = await windowSums(cycle, stepH, PRODUCT_FIELDS[product], steps, requestId);
        if (!sums[0] || !current()) return;
        grid = sums[0]; aux = sums[1] || null;
      }
    }
    const frame = await latestP;
    if (!current()) return;
    let max = 0, min = 0; for (const v of grid) { if (v > max) max = v; if (v < min) min = v; }
    Object.assign(S, { frame, grid, aux, max, min, parts, steps, shownProduct: product, loading: false });
    banner('');
    $('#timeLabel').textContent = timeText(frame.header.valid_time_utc, stepH);
    redraw(); if (S.point) showPoint(); if (!$('#about').hidden) about();
    $('#btnPng').disabled = false; saveHash();
    prefetch(cycle, k);
  } catch (err) {
    if (!current()) return;
    S.loading = false; play(false);
    banner(`Could not load F${String(stepH).padStart(3, '0')}: ${err.message}`);
  }
}
function syncWindow() { const p = S.product === 'ptype'; $('#selWindow').disabled = p; $('#lblWindow').title = p ? 'The precip-type map is one 6-hour interval' : ''; }

// ---------------------------------------------------------------- playback and controls
let timer = 0;
function play(on) {
  S.playing = on && !!S.cycle;
  $('#btnPlay').textContent = S.playing ? 'Pause' : 'Play';
  clearTimeout(timer);
  const step = async () => {
    if (!S.playing) return;
    await show((S.stepIdx + 1) % S.cycle.steps.length);
    if (S.playing) timer = setTimeout(step, S.stepIdx === S.cycle.steps.length - 1 ? 1500 : 450);
  };
  if (S.playing) step();
}
$('#btnPlay').onclick = () => play(!S.playing);
$('#btnPrev').onclick = () => { play(false); show(S.stepIdx - 1); };
$('#btnNext').onclick = () => { play(false); show(S.stepIdx + 1); };
$('#rngTime').oninput = (e) => { play(false); show(+e.target.value); };
function syncOverlayBoxes() { for (const c of document.querySelectorAll('[data-ov]')) c.checked = S.over.has(c.dataset.ov); }
$('#selProduct').onchange = (e) => { S.product = e.target.value; syncWindow(); syncOverlayBoxes(); $('#tip').hidden = true; legend(); show(S.stepIdx); };
$('#selWindow').onchange = (e) => {
  S.windowH = e.target.value === 'total' ? 'total' : +e.target.value;
  show(S.windowH === 'total' ? S.stepIdx : Math.max(S.stepIdx, S.windowH / 6 - 1));
};
$('#selRegion').onchange = (e) => { if (!e.target.value) return; map.fitBounds(REGIONS[e.target.value]); e.target.value = ''; };
$('#rngOpacity').oninput = (e) => { S.opacity = e.target.value / 100; wxCanvas.style.opacity = String(S.opacity); };
$('#chkCells').onchange = (e) => { S.cells = e.target.checked; redraw(); };
$('#chkUtc').onchange = (e) => { S.utc = e.target.checked; if (S.frame) $('#timeLabel').textContent = timeText(S.frame.header.valid_time_utc, S.frame.header.step_h); if (S.point) showPoint(); };
for (const c of document.querySelectorAll('[data-ov]')) c.onchange = () => { S.over[c.checked ? 'add' : 'delete'](c.dataset.ov); redraw(); };
for (const c of document.querySelectorAll('[data-bm]')) c.onchange = () => BM.set({ [c.dataset.bm]: c.checked });
function setTheme(t) {
  S.theme = t; document.body.classList.toggle('dark', t === 'dark'); $('#btnTheme').textContent = t === 'dark' ? 'Light' : 'Dark';
  BM.set({ theme: t }); try { localStorage.setItem('aifs-theme', t); } catch (e) { /* private mode */ }
  redraw();
}
$('#btnTheme').onclick = () => setTheme(S.theme === 'dark' ? 'light' : 'dark');
$('#btnAbout').onclick = () => { const a = $('#about'); if (a.hidden) { about(); $('#point').hidden = true; } a.hidden = !a.hidden; };
$('#legend').onclick = () => { $('#legend').classList.toggle('min'); drawLines(); };
if (matchMedia('(max-width: 700px)').matches) $('#legend').classList.add('min');
document.addEventListener('keydown', (e) => {
  if (['SELECT', 'INPUT'].includes(e.target.tagName)) return;
  if (e.code === 'Escape') { $('#about').hidden = true; $('#point').hidden = true; S.point = null; $('#layers').open = false; }
  else if (e.code === 'Space') { e.preventDefault(); play(!S.playing); }
  else if (e.code === 'ArrowRight') { play(false); show(S.stepIdx + 1); }
  else if (e.code === 'ArrowLeft') { play(false); show(S.stepIdx - 1); }
});
document.addEventListener('click', (e) => { const l = $('#layers'); if (l.open && !l.contains(e.target)) l.open = false; });
$('#layers').addEventListener('toggle', () => {          // keep the drop-down on screen whichever end of the header the button wrapped to
  const d = $('#layers div'); d.style.left = ''; d.style.right = '';
  if (!$('#layers').open) return;
  const r = d.getBoundingClientRect();
  if (r.left < 4) { d.style.left = '0'; d.style.right = 'auto'; }
});

// ---------------------------------------------------------------- PNG: the map as drawn (base map, colors, lines, names) plus a title and legend strip
function exportPng() {
  if (!S.frame) return;
  const size = map.getSize(), headH = 50, footH = S.product === 'ptype' ? 168 : isDiff() ? 86 : 72, W = Math.max(900, size.x), sc = W / size.x, mapH = Math.round(size.y * sc);
  const out = document.createElement('canvas'); out.width = W; out.height = headH + mapH + footH;
  const ctx = out.getContext('2d'), dark = S.theme === 'dark', ink = dark ? '#e6eaee' : '#1a2230', muted = dark ? '#9aa6b4' : '#5b6676', o = map.getContainer().getBoundingClientRect();
  ctx.fillStyle = dark ? '#151b23' : '#fff'; ctx.fillRect(0, 0, W, out.height);
  ctx.save(); ctx.beginPath(); ctx.rect(0, headH, W, mapH); ctx.clip();
  ctx.fillStyle = getComputedStyle($('#map')).backgroundColor; ctx.fillRect(0, headH, W, mapH);
  for (const c of [...map.getPane('base').querySelectorAll('canvas'), wxCanvas, isoCanvas, ...map.getPane('bnd').querySelectorAll('canvas'), tagCanvas]) {
    if (!c.width || c.style.display === 'none') continue;
    const r = c.getBoundingClientRect();
    ctx.globalAlpha = c === wxCanvas ? S.opacity : 1;
    ctx.drawImage(c, (r.left - o.left) * sc, headH + (r.top - o.top) * sc, r.width * sc, r.height * sc);
  }
  ctx.restore(); ctx.globalAlpha = 1;
  ctx.fillStyle = ink; ctx.textAlign = 'left'; ctx.textBaseline = 'alphabetic';
  const title = $('#legend .t') ? $('#legend .t').textContent.replace(' ▸', '') : '';
  ctx.font = `700 17px ${FONT}`; ctx.fillText(`${MODELS[S.model].name} · ${title}`, 12, 22);
  ctx.font = `500 12px ${FONT}`; ctx.fillStyle = muted; ctx.fillText(`${$('#status').textContent}  ·  Valid ${timeText(S.frame.header.valid_time_utc, S.frame.header.step_h)}`, 12, 40);
  const fy = headH + mapH, rowW = Math.min(W - 160, 560);
  const strip = (y, label, labels, colors) => {
    const x = label ? 120 : 12, w = rowW / colors.length;
    if (label) { ctx.font = `600 11px ${FONT}`; ctx.fillStyle = ink; ctx.fillText(label, 12, y + 9); }
    colors.forEach((c, k) => { ctx.fillStyle = c; ctx.fillRect(x + k * w, y, w, 10); });
    ctx.font = `500 9.5px ${FONT}`; ctx.fillStyle = muted; ctx.textAlign = 'center';
    labels.forEach((t, k) => ctx.fillText(t, x + (k + 0.5) * w, y + 21)); ctx.textAlign = 'left';
  };
  if (isDiff()) { const st = DIFF_STEPS[S.product], lab = (v) => String(v).replace(/^0\./, '.'); strip(fy + 6, 'AIGFS higher', st.map((v) => '+' + lab(v)), DIFF_POS); strip(fy + 33, 'AIFS higher', st.map((v) => '−' + lab(v)), DIFF_NEG); }
  else if (S.product === 'ptype') TYPE_ORDER.forEach((c, k) => strip(fy + 10 + k * 27, TYPE_NAME[c], RATE_TICKS, RATE_COLORS[c]));
  else if (S.product === 'snow') strip(fy + 12, '', SNOW_BINS.map((v, k) => (k === SNOW_BINS.length - 1 ? '36+' : String(v))), SNOW_COLORS);
  else strip(fy + 12, '', QPF_BINS.map((v, k) => (k === QPF_BINS.length - 1 ? '30+' : String(v))), QPF_COLORS);
  ctx.font = `500 10.5px ${FONT}`; ctx.fillStyle = muted;
  ctx.fillText(`${S.product === 'ptype' ? 'in/hr, 6-hour average' : 'inches'} · ${CREDIT} · ${MODELS[S.model].credit} · Natural Earth`, 12, out.height - 10);
  const a = document.createElement('a');
  a.download = `${S.model}_${S.cycle.id}_${S.product === 'ptype' ? 'ptype6h' : S.product + S.windowH + 'h'}_f${String(S.frame.header.step_h).padStart(3, '0')}.png`;
  a.href = out.toDataURL('image/png'); a.click();
}
$('#btnPng').onclick = exportPng;

// ---------------------------------------------------------------- shareable link: product, window, hour and view
function saveHash() {
  if (!S.cycle) return;
  const c = map.getCenter(), p = new URLSearchParams({ model: S.model, product: S.product, window: String(S.windowH), hour: String(S.cycle.steps[S.stepIdx]), lat: c.lat.toFixed(2), lon: c.lng.toFixed(2), zoom: String(map.getZoom()) });
  history.replaceState(null, '', '#' + p.toString());
}
map.on('moveend', saveHash);
function loadHash() {
  const p = new URLSearchParams(location.hash.slice(1)), h = {};
  if (['ptype', 'snow', 'precip'].includes(p.get('product'))) h.product = p.get('product');
  if (MODELS[p.get('model')]) h.model = p.get('model');
  if (['6', '12', '24', 'total'].includes(p.get('window'))) h.window = p.get('window');
  if (p.get('hour') && isFinite(+p.get('hour'))) h.hour = +p.get('hour');
  if (['lat', 'lon', 'zoom'].every((k) => p.get(k) && isFinite(+p.get(k)))) map.setView([+p.get('lat'), +p.get('lon')], +p.get('zoom'));
  return h;
}

// ---------------------------------------------------------------- start
async function init() {
  let theme = 'light'; try { theme = localStorage.getItem('aifs-theme') || 'light'; } catch (e) { /* private mode */ }
  if (theme === 'dark') setTheme('dark');
  const h = loadHash();
  if (h.product) { S.product = h.product; $('#selProduct').value = h.product; }
  syncOverlayBoxes();
  if (h.window) { S.windowH = h.window === 'total' ? 'total' : +h.window; $('#selWindow').value = h.window; }
  syncWindow(); legend();
  try {
    if (h.model) { S.model = h.model; $('#selModel').value = h.model; }
    await loadModel(h.hour);
  } catch (err) { $('#status').textContent = 'No data'; banner(`Could not load the ${MODELS[S.model].name} forecast (${err.message}).`); }
}
// Each model has its own folder (AIFS: data/, AIGFS: aigfs/data/) with the same schema-8 manifest and frames.
async function fetchCycle(key) {
  const m = MODELS[key], r = await fetch(m.base + 'data/manifest.json', { cache: 'no-store' });
  if (!r.ok) throw Error(`${m.name}: HTTP ${r.status}`);
  const manifest = await r.json();
  if (!manifest.cycles || !manifest.cycles.length) return { manifest, cycle: null };
  const c = manifest.cycles[0];
  // file paths are relative to the model's folder; prefixing keeps every cache key model-specific
  return { manifest, cycle: Object.assign({}, c, { files: Object.fromEntries(Object.entries(c.files).map(([k, v]) => [k, m.base + v])), revision: m.base + (c.revision || c.id) }) };
}
function comboCycle(A, G) {
  const g = A.grid, h = G.grid;
  if (g.nx !== h.nx || g.ny !== h.ny || g.lon_min !== h.lon_min || g.lat_max !== h.lat_max) throw Error('the two models are on different grids');
  const ta = Date.parse(A.init_time_utc), tg = Date.parse(G.init_time_utc), late = tg >= ta ? G : A, early = late === G ? A : G;
  const off = Math.round(Math.abs(tg - ta) / 3.6e6);
  const steps = late.steps.filter((s) => early.steps.includes(s + off));
  if (!steps.length) throw Error('the AIFS and AIGFS runs do not overlap');
  const day = (c) => new Intl.DateTimeFormat('en-US', { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' }).format(new Date(c.init_time_utc));
  return { id: `combo_${A.id}_${G.id}`, revision: `combo:${A.revision}:${G.revision}`, init_time_utc: late.init_time_utc, cycle: late.cycle, steps, grid: late.grid,
    schema_version: Math.min(A.schema_version || 0, G.schema_version || 0), algorithm_version: late.algorithm_version, files: {},
    comps: [{ cycle: A, off: A === late ? 0 : off }, { cycle: G, off: G === late ? 0 : off }],
    label: `AIFS ${A.cycle} ${day(A)} + AIGFS ${G.cycle} ${day(G)}`, startLabel: `${late.cycle} ${day(late)}` };
}
async function loadModel(hour, validMs) {
  const m = MODELS[S.model];
  play(false); S.frame = null; S.grid = null; S.parts = null; S.contourCache.clear(); redraw();
  let cycle, manifest;
  if (m.combo) {
    const [a, g] = await Promise.all([fetchCycle('aifs'), fetchCycle('aigfs')]);
    if (!a.cycle || !g.cycle) { $('#status').textContent = `${m.name}: needs both models`; banner(`The ${m.name} needs both an AIFS and an AIGFS run; ${!a.cycle ? 'AIFS' : 'AIGFS'} has none yet.`); return; }
    cycle = comboCycle(a.cycle, g.cycle); manifest = a.manifest;
  } else {
    ({ manifest, cycle } = await fetchCycle(S.model));
    if (!cycle) { $('#status').textContent = `${m.name}: no forecast yet`; banner(`No ${m.name} cycle published yet.`); return; }
  }
  S.cycle = cycle;
  S.manifest = manifest;
  $('#rngTime').max = String(S.cycle.steps.length - 1);
  statusText(); banner('');
  let j = hour != null ? S.cycle.steps.indexOf(hour) : -1, note = '';
  if (validMs != null) {
    // Keep the same VALID time across models (their runs can start 6-12 h apart): F = valid - this run's init.
    const target = (validMs - Date.parse(S.cycle.init_time_utc)) / 3.6e6, steps = S.cycle.steps;
    j = steps.reduce((best, st, k) => (Math.abs(st - target) < Math.abs(steps[best] - target) ? k : best), 0);
    if (steps[j] !== target) {
      const when = new Intl.DateTimeFormat('en-US', { weekday: 'short', hour: 'numeric', timeZone: S.utc ? 'UTC' : 'America/New_York', timeZoneName: 'short' }).format(new Date(validMs));
      note = `${m.name} ${S.cycle.cycle} has no forecast valid ${when}; showing the closest step, F${String(steps[j]).padStart(3, '0')}.`;
    }
  }
  await show(j >= 0 ? j : Math.min(3, S.cycle.steps.length - 1));
  if (note) { banner(note); setTimeout(() => { if ($('#banner').textContent === note) banner(''); }, 6000); }
}
$('#selModel').onchange = (e) => {
  const validMs = S.frame ? Date.parse(S.frame.header.valid_time_utc) : null;
  S.model = e.target.value;
  loadModel(null, validMs).catch((err) => banner(`Could not load the ${MODELS[S.model].name} forecast (${err.message}).`));
};
init();
})();
