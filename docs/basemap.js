/* Vector basemap drawn on two canvases from basemap.json (Natural Earth, public domain; place names also from GeoNames, CC BY 4.0, and the Census Bureau; US county lines are Census Bureau data republished by Natural Earth).
 *
 * Why not tiles: free tile servers now ask for API keys. This draws the map itself, so nothing can expire.
 *
 * Cartographic choices
 *   - Order, bottom to top: ocean, land, model-terrain relief, lakes, rivers, coast  |  (above the weather raster) graticule, counties, states and provinces,
 *     the international border, then labels.  Boundaries and labels sit above the data so they stay readable; the base stays quiet so the data leads.
 *   - Line hierarchy by weight, value and casing: international border > state/province > county.  The border is dark with a pale casing, states are
 *     mid-grey, counties thin and faint (fainter still below zoom 6).
 *   - Places are tiered by population and shown as zoom allows; labels have halos and are placed greedily in priority order (country, state or province,
 *     water, capitals, then cities by size) so a label that would overlap a more important one is dropped rather than stacked.
 *   - Water names are italic in blue, region names are spaced capitals, so type alone says what a label is.
 *   - The map is Web Mercator and always north-up, so there is no north arrow; the scale bar is Leaflet's, in miles.
 */
(function () {
  'use strict';
  const BM = {};
  window.BM = BM;

  const THEME = {
    light: {
      ocean: '#cfe0ec', land: '#f2f0ea', lake: '#cfe0ec', lakeEdge: '#9fbdd2', river: '#a7c3d8', coast: '#86a3b8',
      shore: '#3b6c93', shoreCase: 'rgba(255,255,255,0.55)', county: 'rgba(92,88,78,0.36)', state: 'rgba(58,55,50,0.82)', stateCase: 'rgba(255,255,255,0.5)', intl: '#1f1f1f', intlCase: 'rgba(255,255,255,0.8)',
      text: '#232d35', halo: 'rgba(255,255,255,0.88)', water: '#3a6f9a', region: '#5d584e', country: '#80796c', grat: 'rgba(60,85,110,0.30)', gratText: 'rgba(40,60,80,0.75)',
      shadow: [0, 0, 0], light: [255, 255, 255], shadowK: 0.8, lightK: 0.8,
    },
    dark: {
      ocean: '#0d1721', land: '#1d2125', lake: '#0d1721', lakeEdge: '#2c5877', river: '#24506f', coast: '#4b6c86',
      shore: '#8dbfe6', shoreCase: 'rgba(0,0,0,0.5)', county: 'rgba(200,205,212,0.26)', state: 'rgba(206,211,219,0.78)', stateCase: 'rgba(0,0,0,0.55)', intl: '#f5f5f5', intlCase: 'rgba(0,0,0,0.75)',
      text: '#e6eaee', halo: 'rgba(8,12,16,0.9)', water: '#6fa9d6', region: '#9aa1aa', country: '#7a8088', grat: 'rgba(190,205,222,0.24)', gratText: 'rgba(210,222,235,0.8)',
      shadow: [0, 0, 0], light: [255, 255, 255], shadowK: 0.9, lightK: 0.4,
    },
  };
  const FONT = '"Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif';

  let map = null, data = null, baseCv = null, topCv = null, relief = null, pending = 0;
  const opt = { theme: 'light', vector: true, states: true, counties: true, labels: true, relief: false, grat: false, shore: true };
  BM.opt = opt;

  // ------------------------------------------------------------------------------------------------ data prep
  const mercY = (lat) => { const r = Math.max(-85, Math.min(85, lat)) * Math.PI / 180; return (1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2; };
  const toWorld = (pts) => {                // [[lon, lat], ...] -> Float64Array of world fractions (u, v in 0..1) plus the bounding box
    const a = new Float64Array(pts.length * 2);
    let u0 = 1, u1 = 0, v0 = 1, v1 = 0;
    for (let i = 0; i < pts.length; i++) {
      const u = (pts[i][0] + 180) / 360, v = mercY(pts[i][1]);
      a[2 * i] = u; a[2 * i + 1] = v;
      if (u < u0) u0 = u; if (u > u1) u1 = u; if (v < v0) v0 = v; if (v > v1) v1 = v;
    }
    return { a, u0, u1, v0, v1 };
  };
  function prep(d) {
    const out = { land: d.land.map(toWorld), coast: d.coast.map(toWorld), states: d.states.map(toWorld), border: d.border.map(toWorld), counties: d.counties.map(toWorld) };
    out.lakes = d.lakes.map((l) => Object.assign(toWorld(l[1]), { z: l[0] }));
    out.rivers = d.rivers.map((l) => Object.assign(toWorld(l[2]), { z: l[0], w: l[1] }));
    const pt = (lat, lon) => [(lon + 180) / 360, mercY(lat)];
    out.places = d.places.map((p) => ({ name: p[0], p: pt(p[1], p[2]), lat: p[1], lon: p[2], z: p[3], rank: p[4] }));
    out.regions = d.regions.map((p) => ({ name: p[0], p: pt(p[1], p[2]), kind: p[3] }));
    out.water = d.water.map((p) => ({ name: p[0], p: pt(p[1], p[2]), z: p[3], size: p[4] }));
    out.countries = d.countries.map((p) => ({ name: p[0], p: pt(p[1], p[2]) }));
    return out;
  }

  // ------------------------------------------------------------------------------------------------ canvases
  function fitCanvas(c, pad) {
    const size = map.getSize(), px = Math.round(size.x * pad), py = Math.round(size.y * pad);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const cssW = size.x + 2 * px, cssH = size.y + 2 * py;
    const tl = map.containerPointToLayerPoint([-px, -py]);
    c.width = Math.round(cssW * dpr); c.height = Math.round(cssH * dpr);
    c.style.width = cssW + 'px'; c.style.height = cssH + 'px';
    L.DomUtil.setPosition(c, tl);
    const ctx = c.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);
    const z = map.getZoom(), Sx = 256 * Math.pow(2, z), org = map.getPixelOrigin();
    return { ctx, W: cssW, H: cssH, dpr, tl, Sx, ox: org.x + tl.x, oy: org.y + tl.y, z };
  }

  function trace(ctx, f, g, close) {
    // one polyline or ring; skips it when its box is off screen, and drops points closer than half a pixel to the last one
    const { Sx, ox, oy, W, H } = g, m = 40;
    if (f.u1 * Sx - ox < -m || f.u0 * Sx - ox > W + m || f.v1 * Sx - oy < -m || f.v0 * Sx - oy > H + m) return false;
    const a = f.a, n = a.length / 2;
    let lx = 0, ly = 0;
    for (let i = 0; i < n; i++) {
      const x = a[2 * i] * Sx - ox, y = a[2 * i + 1] * Sx - oy;
      if (i === 0) { ctx.moveTo(x, y); lx = x; ly = y; continue; }
      if (i < n - 1 && Math.abs(x - lx) + Math.abs(y - ly) < 0.7) continue;
      ctx.lineTo(x, y); lx = x; ly = y;
    }
    if (close) ctx.closePath();
    return true;
  }
  function strokeAll(ctx, feats, g, style, filter) {
    ctx.beginPath();
    for (const f of feats) if (!filter || filter(f)) trace(ctx, f, g, false);
    Object.assign(ctx, style); ctx.stroke();
  }

  // ------------------------------------------------------------------------------------------------ base canvas: water, land, relief, lakes, rivers
  function drawBase() {
    if (!baseCv) return;
    baseCv.style.display = opt.vector ? 'block' : 'none';
    if (!opt.vector || !data) { if (baseCv) baseCv.getContext('2d').clearRect(0, 0, baseCv.width, baseCv.height); return; }
    const T = THEME[opt.theme], g = fitCanvas(baseCv, 0.25), ctx = g.ctx, z = g.z;
    ctx.fillStyle = T.ocean; ctx.fillRect(0, 0, g.W, g.H);
    ctx.beginPath();
    for (const f of data.land) trace(ctx, f, g, true);
    ctx.fillStyle = T.land; ctx.fill('evenodd');
    if (opt.relief && relief) drawRelief(ctx, g, T);
    // lakes: fill, then a thin shoreline
    const lk = data.lakes.filter((l) => l.z <= z + 0.01);
    ctx.beginPath();
    for (const f of lk) trace(ctx, f, g, true);
    ctx.fillStyle = T.lake; ctx.fill('evenodd');
    strokeAll(ctx, lk, g, { strokeStyle: T.lakeEdge, lineWidth: 0.6, lineJoin: 'round' });
    // rivers, heavier for the bigger ones, thinning out at small scales
    const rk = 0.45 + 0.13 * Math.max(0, z - 5);
    for (const wgt of [1, 2, 3]) strokeAll(ctx, data.rivers, g, { strokeStyle: T.river, lineWidth: wgt * rk, lineCap: 'round', lineJoin: 'round' }, (f) => f.w === wgt && f.z <= z + 0.01);
    strokeAll(ctx, data.coast, g, { strokeStyle: T.coast, lineWidth: 0.8, lineJoin: 'round' });
  }

  // ------------------------------------------------------------------------------------------------ relief from the model terrain grid
  BM.setRelief = function (shade, grid) { relief = shade ? { shade, G: grid } : null; BM.redraw(); };
  function drawRelief(ctx, g, T) {
    const G = relief.G, sh = relief.shade, s = 0.5;                              // work at half resolution: the grid is 3 km anyway
    const W = Math.ceil(g.W * s), H = Math.ceil(g.H * s);
    const off = document.createElement('canvas'); off.width = W; off.height = H;
    const octx = off.getContext('2d'), img = octx.createImageData(W, H), buf = new Uint32Array(img.data.buffer);
    const colSin = new Float64Array(W), colCos = new Float64Array(W), rowRho = new Float64Array(H);
    for (let cx = 0; cx < W; cx++) {
      const lon = (g.ox + (cx + 0.5) / s) / g.Sx * 2 * Math.PI - Math.PI;
      let d = lon - G.lov; d = ((d + Math.PI) % (2 * Math.PI) + 2 * Math.PI) % (2 * Math.PI) - Math.PI;
      colSin[cx] = Math.sin(G.n * d); colCos[cx] = Math.cos(G.n * d);
    }
    for (let cy = 0; cy < H; cy++) {
      const lat = Math.atan(Math.sinh(Math.PI * (1 - 2 * (g.oy + (cy + 0.5) / s) / g.Sx)));
      rowRho[cy] = G.R * G.F / Math.pow(Math.tan(Math.PI / 4 + lat / 2), G.n);
    }
    const sc = T.shadow, lc = T.light, nx = G.nx, ny = G.ny;
    for (let cy = 0; cy < H; cy++) {
      const rho = rowRho[cy];
      for (let cx = 0; cx < W; cx++) {
        const fi = (rho * colSin[cx] - G.x0) / G.dx, fj = (G.rho0 - rho * colCos[cx] - G.y0) / G.dx;
        if (fi < 0 || fj < 0 || fi > nx - 1 || fj > ny - 1) continue;
        const i0 = Math.min(nx - 2, fi | 0), j0 = Math.min(ny - 2, fj | 0), tx = fi - i0, ty = fj - j0, k = j0 * nx + i0;
        const v = sh[k] * (1 - tx) * (1 - ty) + sh[k + 1] * tx * (1 - ty) + sh[k + nx] * (1 - tx) * ty + sh[k + nx + 1] * tx * ty;
        if (v < 0) { const a = Math.min(1, -v * T.shadowK * 2.2) * 255; buf[cy * W + cx] = ((a << 24) | (sc[2] << 16) | (sc[1] << 8) | sc[0]) >>> 0; }
        else { const a = Math.min(1, v * T.lightK * 2.2) * 255; buf[cy * W + cx] = ((a << 24) | (lc[2] << 16) | (lc[1] << 8) | lc[0]) >>> 0; }
      }
    }
    octx.putImageData(img, 0, 0);
    ctx.save(); ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = 'high';
    ctx.beginPath(); for (const f of data.land) trace(ctx, f, g, true); ctx.clip('evenodd');         // relief only on land
    ctx.drawImage(off, 0, 0, W, H, 0, 0, g.W, g.H);
    ctx.restore();
  }

  // ------------------------------------------------------------------------------------------------ top canvas: graticule, boundaries, labels
  function gratStep(z) { return z < 6 ? 5 : z < 8 ? 2 : z < 10 ? 1 : 0.5; }
  function drawGraticule(g, T) {
    const ctx = g.ctx, step = gratStep(g.z);
    const ll = (x, y) => { const lon = (g.ox + x) / g.Sx * 360 - 180, lat = Math.atan(Math.sinh(Math.PI * (1 - 2 * (g.oy + y) / g.Sx))) * 180 / Math.PI; return [lat, lon]; };
    const a = ll(0, g.H), b = ll(g.W, 0);                  // south-west and north-east corners
    ctx.save(); ctx.strokeStyle = T.grat; ctx.lineWidth = 0.7; ctx.setLineDash([2, 4]);
    const X = (lon) => (lon + 180) / 360 * g.Sx - g.ox, Y = (lat) => mercY(lat) * g.Sx - g.oy;
    ctx.beginPath();
    for (let lat = Math.ceil(a[0] / step) * step; lat <= b[0]; lat += step) { const y = Y(lat); ctx.moveTo(0, y); ctx.lineTo(g.W, y); }
    for (let lon = Math.ceil(a[1] / step) * step; lon <= b[1]; lon += step) { const x = X(lon); ctx.moveTo(x, 0); ctx.lineTo(x, g.H); }
    ctx.stroke(); ctx.setLineDash([]);
    ctx.font = `600 10px ${FONT}`; ctx.fillStyle = T.gratText; ctx.textBaseline = 'middle'; ctx.lineJoin = 'round'; ctx.lineWidth = 3; ctx.strokeStyle = T.halo;
    // the label strip stays inside the visible window, not the padded canvas
    const vx0 = -g.tl.x + map.containerPointToLayerPoint([0, 0]).x, vy0 = -g.tl.y + map.containerPointToLayerPoint([0, 0]).y, sz = map.getSize();
    for (let lat = Math.ceil(a[0] / step) * step; lat <= b[0]; lat += step) { const t = `${Math.abs(lat).toFixed(step < 1 ? 1 : 0)}°${lat >= 0 ? 'N' : 'S'}`; ctx.textAlign = 'left'; ctx.strokeText(t, vx0 + 4, Y(lat)); ctx.fillText(t, vx0 + 4, Y(lat)); }
    ctx.textBaseline = 'top'; ctx.textAlign = 'center';
    for (let lon = Math.ceil(a[1] / step) * step; lon <= b[1]; lon += step) { const t = `${Math.abs(lon).toFixed(step < 1 ? 1 : 0)}°${lon >= 0 ? 'E' : 'W'}`; ctx.strokeText(t, X(lon), vy0 + sz.y - 14); ctx.fillText(t, X(lon), vy0 + sz.y - 14); }
    ctx.restore();
  }

  function drawLabels(g, T) {
    const ctx = g.ctx, z = g.z, boxes = [], { Sx, ox, oy, W, H } = g, off = map.layerPointToContainerPoint(g.tl);
    BM.towns = [];
    const P = (p) => [p[0] * Sx - ox, p[1] * Sx - oy];
    const free = (r) => { for (const b of boxes) if (r[0] < b[2] && r[2] > b[0] && r[1] < b[3] && r[3] > b[1]) return false; return true; };
    const inside = (r) => r[0] > 4 && r[1] > 4 && r[2] < W - 4 && r[3] < H - 4;
    ctx.lineJoin = 'round'; ctx.textBaseline = 'middle';
    const put = (text, x, y, font, fill, o) => {
      o = o || {};
      ctx.font = font;
      if (o.spacing && 'letterSpacing' in ctx) ctx.letterSpacing = o.spacing + 'px';
      const w = ctx.measureText(text).width, hpx = +(/([\d.]+)px/.exec(font) || [0, 12])[1];
      const ax = o.align === 'left' ? x : o.align === 'right' ? x - w : x - w / 2, r = [ax - 3, y - hpx / 2 - 2, ax + w + 3, y + hpx / 2 + 2];
      const ok = inside(r) && free(r);
      if (ok) {
        ctx.textAlign = 'left'; ctx.lineWidth = o.haloW || 3.2; ctx.strokeStyle = T.halo; ctx.strokeText(text, ax, y);
        ctx.fillStyle = fill; ctx.fillText(text, ax, y);
        boxes.push(r);
      }
      if (o.spacing && 'letterSpacing' in ctx) ctx.letterSpacing = '0px';
      return ok ? r : null;
    };
    // 1. countries (small scales only), 2. states and provinces, 3. water, 4. cities
    if (z < 6.5) for (const c of data.countries) { const p = P(c.p); put(c.name, p[0], p[1], `700 ${z < 5.5 ? 15 : 17}px ${FONT}`, T.country, { spacing: 5, haloW: 4 }); }
    if (z < 9) for (const r of data.regions) { const p = P(r.p); put(r.name.toUpperCase(), p[0], p[1], `600 ${z < 7 ? 10.5 : 12}px ${FONT}`, T.region, { spacing: 2.5, haloW: 3.5 }); }
    for (const w of data.water) {
      if (w.z > z + 0.01) continue;
      const p = P(w.p);
      put(w.name, p[0], p[1], `italic ${w.size === 0 ? 600 : 500} ${w.size === 0 ? 13.5 : 11.5}px ${FONT}`, T.water, { spacing: w.size === 0 ? 2 : 0.4, haloW: 3 });
    }
    // the file lists places by zoom, then by size, so this keeps that order; only the ones near the window are measured, as there are thousands at the top zoom
    const places = data.places.filter((c) => c.z <= z + 0.01).sort((a, b) => (a.rank === 0 ? -1 : 0) - (b.rank === 0 ? -1 : 0) || a.z - b.z);
    const stn = [], clearOfStations = (r) => { for (const q of stn) if (r[0] < q[2] && r[2] > q[0] && r[1] < q[3] && r[3] > q[1]) return false; return true; };
    const town = (c) => {
      const p = P(c.p), big = c.z <= 5, cap = c.rank === 0;
      if (p[0] < -40 || p[0] > W + 40 || p[1] < -40 || p[1] > H + 40) return;
      if (stn.length && !clearOfStations([p[0] - 4, p[1] - 4, p[0] + 4, p[1] + 4])) return;          // the marker would sit on a station's number
      const font = `${cap || big ? 700 : c.z <= 7 ? 600 : 500} ${big ? 13 : c.z <= 7 ? 12 : 11}px ${FONT}`;
      // The name goes to the right of its marker; once the page's station values are on and that spot is taken, to the left, then below.
      const r = put(c.name, p[0] + 6, p[1] - 1, font, T.text, { align: 'left', haloW: 2.2 }) || (stn.length ? (put(c.name, p[0] - 6, p[1] - 1, font, T.text, { align: 'right', haloW: 2.2 }) || put(c.name, p[0], p[1] + 12, font, T.text, { haloW: 2.2 })) : null);
      if (r) BM.towns.push({ lat: c.lat, lon: c.lon, box: [r[0] + off.x, r[1] + off.y, r[2] + off.x, r[3] + off.y] });          // where each name is, for the page's value layer (it sits under the names and is placed around them)
      if (r) {                                              // marker only when the name found room, so there are no orphan dots
        ctx.beginPath();
        if (cap) { ctx.rect(p[0] - 3, p[1] - 3, 6, 6); } else { ctx.arc(p[0], p[1], big ? 3 : 2.3, 0, 6.2832); }
        ctx.fillStyle = cap ? T.text : T.halo; ctx.fill(); ctx.lineWidth = 1.3; ctx.strokeStyle = T.text; ctx.stroke();
        boxes.push([p[0] - 4, p[1] - 4, p[0] + 4, p[1] + 4]);
      }
    };
    // 1. capitals and the big cities, 2. the page's station values (when on): the big airports are placed around the names so far, 3. every other town, around both
    const major = (c) => c.rank === 0 || c.z <= 6;
    for (const c of places) if (major(c)) town(c);
    const o0 = map.layerPointToContainerPoint(g.tl), taken = boxes.map((r) => [r[0] + o0.x, r[1] + o0.y, r[2] + o0.x, r[3] + o0.y]);
    for (const r of (BM.reserve ? BM.reserve(taken) : [])) { const c = [r[0] - o0.x, r[1] - o0.y, r[2] - o0.x, r[3] - o0.y]; boxes.push(c); stn.push(c); }
    for (const c of places) if (!major(c)) town(c);
    return boxes;
  }

  function drawTop() {
    if (!topCv) return;
    const T = THEME[opt.theme], g = fitCanvas(topCv, 0.25), ctx = g.ctx, z = g.z;
    BM.labelBoxes = []; BM.towns = [];
    if (!data) return;
    if (opt.grat) drawGraticule(g, T);
    const k = Math.max(0, z - 5);
    if (opt.counties) {
      ctx.globalAlpha = z >= 6 ? 1 : 0.7;          // zoomed far out they are a light texture
      strokeAll(ctx, data.counties, g, { strokeStyle: T.county, lineWidth: z >= 6 ? 0.55 + 0.07 * k : 0.4, lineJoin: 'round' });
      ctx.globalAlpha = 1;
    }
    // shorelines (ocean coast, Great Lakes and the other lakes) sit above the weather layer so they stay visible on every base map, under the political lines
    if (opt.shore) {
      const lk = data.lakes.filter((l) => l.z <= z + 0.01), w = 0.95 + 0.12 * k;
      for (const st of [{ strokeStyle: T.shoreCase, lineWidth: w + 1.8 }, { strokeStyle: T.shore, lineWidth: w }]) {
        Object.assign(st, { lineJoin: 'round', lineCap: 'round' });
        strokeAll(ctx, data.coast, g, st);
        strokeAll(ctx, lk, g, st);
      }
    }
    if (opt.states) {
      strokeAll(ctx, data.states, g, { strokeStyle: T.stateCase, lineWidth: 2.6 + 0.3 * k, lineJoin: 'round', lineCap: 'round' });
      strokeAll(ctx, data.states, g, { strokeStyle: T.state, lineWidth: 0.9 + 0.18 * k, lineJoin: 'round', lineCap: 'round' });
      strokeAll(ctx, data.border, g, { strokeStyle: T.intlCase, lineWidth: 4.4 + 0.4 * k, lineJoin: 'round', lineCap: 'round' });
      strokeAll(ctx, data.border, g, { strokeStyle: T.intl, lineWidth: 1.7 + 0.25 * k, lineJoin: 'round', lineCap: 'round' });
    }
    if (opt.labels) {
      const boxes = drawLabels(g, T), o = map.layerPointToContainerPoint(g.tl);
      BM.labelBoxes = boxes.map((r) => [r[0] + o.x, r[1] + o.y, r[2] + o.x, r[3] + o.y]);          // where names and markers are on the screen, so the page's station values can keep clear of them
    }
  }

  // ------------------------------------------------------------------------------------------------ public
  let queued = false;
  BM.redraw = function () {
    if (!map || queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; drawBase(); drawTop(); BM.drawn = (BM.drawn || 0) + 1; if (BM.onDraw) BM.onDraw(); });
  };
  BM.pending = () => queued;          // a redraw is queued: the label boxes are about to change
  BM.set = function (o) { Object.assign(opt, o); BM.redraw(); };
  BM.init = function (m) {
    map = m;
    const mk = (pane) => { const c = document.createElement('canvas'); c.style.position = 'absolute'; c.style.pointerEvents = 'none'; map.getPane(pane).appendChild(c); return c; };
    baseCv = mk('base'); topCv = mk('bnd');
    map.on('moveend resize', BM.redraw);
  };
  BM.load = async function (url) {
    try {
      const r = await fetch(url, { priority: 'low' });          // the weather data is what the first screen waits for; the coastlines can arrive a moment later
      if (!r.ok) throw new Error('basemap.json ' + r.status);
      const j = await r.json();
      BM.stations = j.stations || [];          // [id, lat, lon, rank] for the page's Station values option
      BM.geo = { land: j.land, border: j.border };          // lon/lat, for the page's CONUS test of the winter hazard flags (prep() below makes its own copies)
      data = prep(j);
      BM.redraw();
      if (BM.onStations) BM.onStations();
      if (BM.onGeo) BM.onGeo(BM.geo);
      return true;
    } catch (e) { console.warn(e); BM.geo = false; if (BM.onGeo) BM.onGeo(false); return false; }
  };
  BM.geo = null;          // null while loading, then { land, border }, or false if the file could not be read
  BM.ready = () => !!data;
})();
