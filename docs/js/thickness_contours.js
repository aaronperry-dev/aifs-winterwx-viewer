// 1000-500 hPa thickness contour renderer for AIFS Winter Weather Viewer
// Standardized convention: 6 dam (60 m) interval, 540 dam thickest reference,
// dashed blue (< 540 dam) and red (> 540 dam).

export function smoothGrid2D(grid, nx, ny, passes = 1) {
  let src = Float32Array.from(grid);
  let dst = new Float32Array(grid.length);
  for (let p = 0; p < passes; p++) {
    for (let y = 0; y < ny; y++) {
      for (let x = 0; x < nx; x++) {
        const i = y * nx + x;
        const l = x > 0 ? src[i - 1] : src[i];
        const r = x < nx - 1 ? src[i + 1] : src[i];
        const u = y > 0 ? src[i - nx] : src[i];
        const d = y < ny - 1 ? src[i + nx] : src[i];
        dst[i] = 0.4 * src[i] + 0.15 * (l + r + u + d);
      }
    }
    const tmp = src;
    src = dst;
    dst = tmp;
  }
  return src;
}

function thicknessBlueColor(level, refLevel = 540) {
  const d = Math.min(1, Math.max(0, (refLevel - level) / 60));
  const r = Math.round(37 * (1 - d) + 12 * d);
  const g = Math.round(99 * (1 - d) + 36 * d);
  const b = Math.round(235 * (1 - d) + 140 * d);
  return `rgba(${r}, ${g}, ${b}, 0.88)`;
}

function thicknessRedColor(level, refLevel = 540) {
  const d = Math.min(1, Math.max(0, (level - refLevel) / 60));
  const r = Math.round(220 * (1 - d) + 153 * d);
  const g = Math.round(38 * (1 - d) + 15 * d);
  const b = Math.round(38 * (1 - d) + 25 * d);
  return `rgba(${r}, ${g}, ${b}, 0.88)`;
}

function interpEdge(v1, v2, p1, p2, level) {
  const denom = v2 - v1;
  const t = Math.abs(denom) < 1e-9 ? 0.5 : (level - v1) / denom;
  const clamped = Math.min(1, Math.max(0, t));
  return [p1[0] + clamped * (p2[0] - p1[0]), p1[1] + clamped * (p2[1] - p1[1])];
}

export function marchingSquaresSegments(field, nx, ny, level, gridMeta, projectFn) {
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
      let mask = 0;
      if (v00 >= level) mask |= 1;
      if (v10 >= level) mask |= 2;
      if (v11 >= level) mask |= 4;
      if (v01 >= level) mask |= 8;
      if (mask === 0 || mask === 15) continue;

      const p00 = projectFn(lat0, lon0);
      const p10 = projectFn(lat0, lon1);
      const p11 = projectFn(lat1, lon1);
      const p01 = projectFn(lat1, lon0);

      const top = interpEdge(v00, v10, p00, p10, level);
      const right = interpEdge(v10, v11, p10, p11, level);
      const bottom = interpEdge(v01, v11, p01, p11, level);
      const left = interpEdge(v00, v01, p00, p01, level);

      const add = (a, b) => segs.push([a[0], a[1], b[0], b[1]]);
      switch (mask) {
        case 1: case 14: add(left, top); break;
        case 2: case 13: add(top, right); break;
        case 3: case 12: add(left, right); break;
        case 4: case 11: add(right, bottom); break;
        case 5: add(left, top); add(right, bottom); break;
        case 6: case 9: add(top, bottom); break;
        case 7: case 8: add(left, bottom); break;
        case 10: add(top, right); add(left, bottom); break;
      }
    }
  }
  return segs;
}

export function drawThicknessContours(ctx, thicknessDam, header, gridMeta, projectFn, opts = {}) {
  const interval = opts.interval ?? 6;
  const refLevel = opts.refLevel ?? 540;
  const nx = header.nx;
  const ny = header.ny;
  const field = smoothGrid2D(thicknessDam, nx, ny, opts.smoothPasses ?? 1);

  ctx.save();
  ctx.lineJoin = "round";
  ctx.lineCap = "round";

  for (let level = 468; level <= 600; level += interval) {
    const isRef = Math.abs(level - refLevel) < 1e-6;
    const isCold = level < refLevel;
    const segs = marchingSquaresSegments(field, nx, ny, level, gridMeta, projectFn);
    if (!segs.length) continue;

    ctx.beginPath();
    ctx.lineWidth = isRef ? 3.2 : (level % 12 === 0 ? 1.6 : 1.15);
    ctx.setLineDash(isRef ? [] : (isCold ? [6, 4] : [3, 3]));
    ctx.strokeStyle = isRef
      ? (opts.refColor ?? "#5b21b6")
      : (isCold ? thicknessBlueColor(level, refLevel) : thicknessRedColor(level, refLevel));

    for (const [x1, y1, x2, y2] of segs) {
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
    }
    ctx.stroke();

    if (opts.showLabels !== false && (isRef || level % 12 === 0)) {
      const mid = segs[Math.floor(segs.length / 2)];
      ctx.save();
      ctx.setLineDash([]);
      ctx.font = isRef ? "700 11px system-ui, sans-serif" : "600 10px system-ui, sans-serif";
      ctx.fillStyle = "#ffffff";
      ctx.strokeStyle = "rgba(0,0,0,0.75)";
      ctx.lineWidth = 3;
      ctx.strokeText(`${level}`, mid[0] + 3, mid[1] - 3);
      ctx.fillText(`${level}`, mid[0] + 3, mid[1] - 3);
      ctx.restore();
    }
  }
  ctx.restore();
}
