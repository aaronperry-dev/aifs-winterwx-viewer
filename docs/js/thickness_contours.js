// 1000-500 hPa thickness contour renderer for AIFS Winter Weather Viewer
// Standardized convention: 6 dam (60 m) interval (468-600 dam), solid bold
// purple 540 dam reference (#5b21b6 light / #c084fc dark), dashed blue
// (< 540 dam), dashed red (> 540 dam); labels on 540 and 12 dam multiples.
// Standalone ES module matching the inline ThicknessCanvasLayer renderer in docs/index.html.

export function smoothGrid2D(grid, nx, ny, passes = 1) {
  let src = Float32Array.from(grid);
  let dst = new Float32Array(grid.length);
  for (let p = 0; p < passes; p++) {
    for (let y = 0; y < ny; y++) {
      for (let x = 0; x < nx; x++) {
        const i = y * nx + x;
        const center = src[i];
        if (!Number.isFinite(center)) {
          dst[i] = NaN;
          continue;
        }
        let sum = 0.4 * center;
        let wsum = 0.4;
        const neighbors = [
          x > 0 ? src[i - 1] : NaN,
          x < nx - 1 ? src[i + 1] : NaN,
          y > 0 ? src[i - nx] : NaN,
          y < ny - 1 ? src[i + nx] : NaN,
        ];
        for (let k = 0; k < 4; k++) {
          const nb = neighbors[k];
          if (Number.isFinite(nb)) {
            sum += 0.15 * nb;
            wsum += 0.15;
          }
        }
        dst[i] = wsum > 0 ? sum / wsum : NaN;
      }
    }
    const tmp = src;
    src = dst;
    dst = tmp;
  }
  return src;
}

function thicknessBlueColor(level, refLevel = 540, dark = false) {
  const d = Math.min(1, Math.max(0, (refLevel - level) / 60));
  if (dark) {
    const r = Math.round(96 * (1 - d) + 59 * d);
    const g = Math.round(165 * (1 - d) + 130 * d);
    return `rgba(${r}, ${g}, 250, 0.9)`;
  }
  const r = Math.round(37 * (1 - d) + 12 * d);
  const g = Math.round(99 * (1 - d) + 36 * d);
  const b = Math.round(235 * (1 - d) + 140 * d);
  return `rgba(${r}, ${g}, ${b}, 0.88)`;
}

function thicknessRedColor(level, refLevel = 540, dark = false) {
  const d = Math.min(1, Math.max(0, (level - refLevel) / 60));
  if (dark) {
    const g = Math.round(113 * (1 - d) + 68 * d);
    return `rgba(248, ${g}, ${g}, 0.9)`;
  }
  const r = Math.round(220 * (1 - d) + 153 * d);
  const g = Math.round(38 * (1 - d) + 15 * d);
  const b = Math.round(38 * (1 - d) + 25 * d);
  return `rgba(${r}, ${g}, ${b}, 0.88)`;
}

function interpLonLat(v1, v2, lon1, lat1, lon2, lat2, level) {
  const denom = v2 - v1;
  const t = Math.abs(denom) < 1e-9 ? 0.5 : Math.min(1, Math.max(0, (level - v1) / denom));
  return [lon1 + t * (lon2 - lon1), lat1 + t * (lat2 - lat1)];
}

function marchingSquaresLonLatSegs(field, nx, ny, level, gridMeta) {
  const { lon_min, dx, lat_max, dy } = gridMeta;
  const segs = [];
  for (let y = 0; y < ny - 1; y++) {
    const lat0 = lat_max - y * dy;
    const lat1 = lat_max - (y + 1) * dy;
    for (let x = 0; x < nx - 1; x++) {
      const lon0 = lon_min + x * dx;
      const lon1 = lon_min + (x + 1) * dx;
      const i00 = y * nx + x;
      const i10 = i00 + 1;
      const i01 = i00 + nx;
      const i11 = i01 + 1;

      const v00 = field[i00], v10 = field[i10], v11 = field[i11], v01 = field[i01];
      if (!Number.isFinite(v00) || !Number.isFinite(v10) || !Number.isFinite(v11) || !Number.isFinite(v01)) {
        continue;
      }

      let mask = 0;
      if (v00 >= level) mask |= 1;
      if (v10 >= level) mask |= 2;
      if (v11 >= level) mask |= 4;
      if (v01 >= level) mask |= 8;
      if (mask === 0 || mask === 15) continue;

      const top = interpLonLat(v00, v10, lon0, lat0, lon1, lat0, level);
      const right = interpLonLat(v10, v11, lon1, lat0, lon1, lat1, level);
      const bottom = interpLonLat(v01, v11, lon0, lat1, lon1, lat1, level);
      const left = interpLonLat(v00, v01, lon0, lat0, lon0, lat1, level);

      switch (mask) {
        case 1: case 14: segs.push([left, top]); break;
        case 2: case 13: segs.push([top, right]); break;
        case 3: case 12: segs.push([left, right]); break;
        case 4: case 11: segs.push([right, bottom]); break;
        case 5: segs.push([left, top], [right, bottom]); break;
        case 6: case 9: segs.push([top, bottom]); break;
        case 7: case 8: segs.push([left, bottom]); break;
        case 10: segs.push([top, right], [left, bottom]); break;
      }
    }
  }
  return segs;
}

function chainSegments(segs) {
  const keyOf = (pt) => `${Math.round(pt[0] * 1000)},${Math.round(pt[1] * 1000)}`;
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
    if (full.length >= 2) paths.push(full);
  }
  return paths;
}

// projectFn uses (lon, lat) argument order matching docs/index.html renderers
export function marchingSquaresSegments(field, nx, ny, level, gridMeta, projectFn) {
  const llSegs = marchingSquaresLonLatSegs(field, nx, ny, level, gridMeta);
  return llSegs.map(([a, b]) => {
    const p1 = projectFn(a[0], a[1]);
    const p2 = projectFn(b[0], b[1]);
    return [p1[0], p1[1], p2[0], p2[1]];
  });
}

// projectFn uses (lon, lat) argument order matching docs/index.html renderers
export function drawThicknessContours(ctx, thicknessDam, header, gridMeta, projectFn, opts = {}) {
  const interval = opts.interval ?? 6;
  const refLevel = opts.refLevel ?? 540;
  const dark = Boolean(opts.dark);
  const w = opts.width ?? (ctx.canvas ? ctx.canvas.width : Infinity);
  const h = opts.height ?? (ctx.canvas ? ctx.canvas.height : Infinity);
  const halo = dark ? "rgba(15, 23, 42, 0.92)" : "rgba(255, 255, 255, 0.92)";
  const nx = header.nx;
  const ny = header.ny;
  const field = smoothGrid2D(thicknessDam, nx, ny, opts.smoothPasses ?? 1);

  let minV = Infinity;
  let maxV = -Infinity;
  for (let i = 0; i < field.length; i++) {
    const v = field[i];
    if (Number.isFinite(v)) {
      if (v < minV) minV = v;
      if (v > maxV) maxV = v;
    }
  }
  if (!Number.isFinite(minV)) return;

  const startLvl = Math.max(468, Math.ceil(minV / interval) * interval);
  const endLvl = Math.min(600, Math.floor(maxV / interval) * interval);

  ctx.save();
  ctx.lineJoin = "round";
  ctx.lineCap = "round";
  const labelCandidates = [];

  for (let level = startLvl; level <= endLvl; level += interval) {
    const isRef = Math.abs(level - refLevel) < 1e-6;
    const isCold = level < refLevel;
    const llSegs = marchingSquaresLonLatSegs(field, nx, ny, level, gridMeta);
    if (!llSegs.length) continue;

    const paths = chainSegments(llSegs);
    const stroke = isRef
      ? (opts.refColor ?? (dark ? "#c084fc" : "#5b21b6"))
      : (isCold ? thicknessBlueColor(level, refLevel, dark) : thicknessRedColor(level, refLevel, dark));

    ctx.beginPath();
    ctx.lineWidth = isRef ? 3.0 : (level % 12 === 0 ? 1.5 : 1.1);
    ctx.setLineDash(isRef ? [] : (isCold ? [7, 4] : [4, 3]));
    ctx.strokeStyle = stroke;

    for (const path of paths) {
      let accLen = 0;
      let ptsPrev = [0, 0];
      const pts = path.map(([lon, lat], i) => {
        const pt = projectFn(lon, lat);
        if (i > 0) accLen += Math.hypot(pt[0] - ptsPrev[0], pt[1] - ptsPrev[1]);
        ptsPrev = pt;
        return pt;
      });
      if (pts.length < 2) continue;

      ctx.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);

      if (opts.showLabels !== false && (isRef || level % 12 === 0) && accLen >= 160) {
        let walk = 0;
        const target = accLen * 0.52;
        for (let i = 1; i < pts.length; i++) {
          const dx = pts[i][0] - pts[i - 1][0];
          const dy = pts[i][1] - pts[i - 1][1];
          const seg = Math.hypot(dx, dy);
          if (walk + seg >= target) {
            const mx = (pts[i][0] + pts[i - 1][0]) * 0.5;
            const my = (pts[i][1] + pts[i - 1][1]) * 0.5;
            if (mx > 36 && mx < w - 36 && my > 36 && my < h - 90) {
              let ang = Math.atan2(dy, dx);
              if (ang > Math.PI / 2) ang -= Math.PI;
              if (ang < -Math.PI / 2) ang += Math.PI;
              labelCandidates.push({ level, isRef, stroke, x: mx, y: my, ang, len: accLen });
            }
            break;
          }
          walk += seg;
        }
      }
    }
    ctx.stroke();
  }

  if (opts.showLabels !== false && labelCandidates.length > 0) {
    labelCandidates.sort((a, b) => (b.isRef - a.isRef) || (b.len - a.len));
    const placed = [];
    ctx.setLineDash([]);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const c of labelCandidates) {
      if (placed.some((p) => Math.hypot(p.x - c.x, p.y - c.y) < 130)) continue;
      placed.push(c);
      ctx.save();
      ctx.translate(c.x, c.y);
      ctx.rotate(c.ang);
      ctx.font = c.isRef
        ? "800 11.5px -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"
        : "700 10px -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif";
      ctx.strokeStyle = halo;
      ctx.lineWidth = 4.0;
      ctx.strokeText(String(c.level), 0, 0);
      ctx.fillStyle = c.stroke;
      ctx.fillText(String(c.level), 0, 0);
      ctx.restore();
    }
  }
  ctx.restore();
}
