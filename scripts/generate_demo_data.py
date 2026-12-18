#!/usr/bin/env python3
"""
Generate synthetic zipped .bin forecast files (00Z & 12Z out to F+240h) so you
can preview and test the interactive panable/zoomable basemap locally before
running the live ECMWF GitHub Actions workflow.
"""

import datetime as dt
import json
import zipfile
from pathlib import Path
import numpy as np

DOCS_DIR = Path("docs")
DATA_DIR = DOCS_DIR / "data"
STEPS = list(range(6, 246, 6))


def generate_cycle(run_dt: dt.datetime, phase_shift: float) -> dict:
    cycle_label = f"{run_dt.strftime('%H')}Z"
    cycle_id = f"{run_dt.strftime('%Y%m%d_%H')}z"
    cdir = DATA_DIR / cycle_id
    cdir.mkdir(parents=True, exist_ok=True)

    lons = np.arange(-127.0, -63.75, 0.25)
    lats = np.arange(53.0, 22.75, -0.25)
    lon_g, lat_g = np.meshgrid(lons, lats)

    snow_cum = np.zeros_like(lon_g, dtype=np.float64)
    snow_cum_nat = np.zeros_like(lon_g, dtype=np.float64)
    files = {}
    total_bytes = 0

    for step_h in STEPS:
        t = step_h / 240.0
        # Two moving synthetic winter storm tracks
        cx1 = -102.0 + 36.0 * t + phase_shift
        cy1 = 38.0 + 7.5 * np.sin(t * np.pi * 1.1)
        storm1 = 18.0 * np.exp(-((lon_g - cx1) ** 2 / 48.0 + (lat_g - cy1) ** 2 / 14.0))

        t2 = max(0.0, t - 0.35)
        cx2 = -124.0 + 62.0 * t2
        cy2 = 43.0 - 4.0 * np.sin(t2 * np.pi)
        storm2 = 14.0 * np.exp(-((lon_g - cx2) ** 2 / 36.0 + (lat_g - cy2) ** 2 / 10.0)) if t > 0.35 else 0.0

        tp_6h_mm = (storm1 + storm2) * 0.22
        t2m_c = 16.0 - 0.85 * (lat_g - 24.0) - 4.0 * np.cos(t * 2.0 * np.pi)
        is_snow = (t2m_c <= 1.0)
        is_mix = (t2m_c > 1.0) & (t2m_c <= 3.0)
        is_rain = (t2m_c > 3.0)

        ptype = np.zeros_like(tp_6h_mm, dtype=np.uint8)
        wet = tp_6h_mm >= 0.15
        ptype[wet & is_rain] = 1
        ptype[wet & is_mix] = 2
        ptype[wet & is_snow] = 3

        slr = np.interp(t2m_c, [-18, -12, -6, -1, 2], [20, 16, 12, 9, 6])
        s6 = np.where(ptype == 3, tp_6h_mm, np.where(ptype == 2, tp_6h_mm * 0.5, 0.0)) * slr * 0.03937
        s6_nat = np.where(is_snow | (is_mix & (t2m_c < 1.8)), tp_6h_mm * 0.92, 0.0) * slr * 0.03937
        snow_cum += s6
        snow_cum_nat += s6_nat

        valid_dt = run_dt + dt.timedelta(hours=step_h)
        payload = {
            "snow_cum_ptype": np.round(snow_cum, 2).astype("<f4"),
            "snow_6h_ptype": np.round(s6, 2).astype("<f4"),
            "snow_cum_native": np.round(snow_cum_nat, 2).astype("<f4"),
            "snow_6h_native": np.round(s6_nat, 2).astype("<f4"),
            "t2m_c": np.round(t2m_c, 1).astype("<f4"),
            "ptype": ptype,
        }
        ny, nx = t2m_c.shape
        header = {
            "cycle_id": cycle_id,
            "init_time_utc": run_dt.isoformat(),
            "step_h": step_h,
            "valid_time_utc": valid_dt.isoformat(),
            "nx": int(nx),
            "ny": int(ny),
            "lats_desc": True,
            "demo": True,
            "fields": {
                k: {
                    "file": f"{k}.bin",
                    "dtype": "uint8" if v.dtype == np.uint8 else "float32le",
                    "units": "code" if k == "ptype" else ("degC" if k == "t2m_c" else "in"),
                }
                for k, v in payload.items()
            },
        }
        zname = f"f{step_h:03d}.bin.zip"
        zpath = cdir / zname
        with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            zf.writestr("header.json", json.dumps(header, separators=(",", ":")))
            for k, v in payload.items():
                zf.writestr(f"{k}.bin", v.tobytes(order="C"))
        total_bytes += zpath.stat().st_size
        files[str(step_h)] = f"data/{cycle_id}/{zname}"

    return {
        "id": cycle_id,
        "cycle": cycle_label,
        "init_time_utc": run_dt.isoformat(),
        "model": "aifs-single (DEMO)",
        "resolution": "0.25deg",
        "source_channel": "synthetic-demo",
        "has_native_sf": True,
        "mix_snow_fraction": 0.5,
        "grid": {
            "nx": int(len(lons)),
            "ny": int(len(lats)),
            "lon_min": float(lons.min()),
            "lon_max": float(lons.max()),
            "lat_min": float(lats.min()),
            "lat_max": float(lats.max()),
            "dx": 0.25,
            "dy": 0.25,
            "lats_desc": True,
        },
        "steps": STEPS,
        "zip_bundle_bytes": total_bytes,
        "files": files,
    }


def main():
    now = dt.datetime.now(dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    base_12 = now.replace(hour=12) if now.hour >= 12 else (now - dt.timedelta(days=1)).replace(hour=12)
    base_00 = base_12.replace(hour=0) if now.hour >= 12 else now.replace(hour=0)

    c12 = generate_cycle(base_12, phase_shift=0.0)
    c00 = generate_cycle(base_00, phase_shift=2.2)
    cycles = sorted([c12, c00], key=lambda c: c["init_time_utc"], reverse=True)
    manifest = {
        "updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "demo": True,
        "cycles": cycles,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Generated DEMO cycles ({c00['id']}, {c12['id']}). Total zip size: {(c00['zip_bundle_bytes']+c12['zip_bundle_bytes'])/1e6:.2f} MB")


if __name__ == "__main__":
    main()
