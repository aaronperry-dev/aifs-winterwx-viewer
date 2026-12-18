#!/usr/bin/env python3
"""Generate clearly labeled schema-v7 synthetic demo forecasts in a separate directory.

Copies the static viewer and local assets, never overwriting operational docs.
Synthetic scores and contours are for UI testing only, not meteorology.
"""

import argparse
import datetime as dt
import shutil
import json
import zipfile
from pathlib import Path
import numpy as np
from fetch_aifs_pipeline_2 import write_step, SCHEMA_VERSION
from validate_data import validate_cycle

DOCS_DIR = Path("demo-docs")
DATA_DIR = DOCS_DIR / "data"
STEPS = list(range(6, 246, 6))
MM_TO_IN = 0.03937007874015748


def generate_cycle(run_dt: dt.datetime, phase_shift: float) -> dict:
    cycle_label = f"{run_dt.strftime('%H')}Z"
    cycle_id = f"{run_dt.strftime('%Y%m%d_%H')}z"
    cdir = DATA_DIR / cycle_id
    cdir.mkdir(parents=True, exist_ok=True)

    lons = np.arange(-127.0, -63.75, 0.25)
    lats = np.arange(53.0, 22.75, -0.25)
    lon_g, lat_g = np.meshgrid(lons, lats)

    files = {}
    total_bytes = 0

    for step_h in STEPS:
        t = step_h / 240.0

        # Primary moving surface cyclone (Low) & broad anticyclone (High)
        lx1 = -104.0 + 38.0 * t + phase_shift
        ly1 = 38.5 + 6.5 * np.sin(t * np.pi * 1.15)
        hx1 = -114.0 + 32.0 * t - 0.5 * phase_shift
        hy1 = 46.5 - 4.0 * np.cos(t * np.pi)
        hx2 = -79.0 + 18.0 * t
        hy2 = 33.5 + 3.0 * np.sin(t * np.pi)

        # Secondary late-period system
        lx2 = -124.0 + 60.0 * max(0.0, t - 0.30)
        ly2 = 43.0 - 4.0 * np.sin(max(0.0, t - 0.30) * np.pi)
        low2 = -14.0 * np.exp(-((lon_g - lx2) ** 2 / 70.0 + (lat_g - ly2) ** 2 / 26.0)) if t > 0.30 else 0.0

        msl_hpa = (
            1016.0
            - 20.0 * np.exp(-((lon_g - lx1) ** 2 / 85.0 + (lat_g - ly1) ** 2 / 32.0))
            + 19.0 * np.exp(-((lon_g - hx1) ** 2 / 140.0 + (lat_g - hy1) ** 2 / 55.0))
            + 10.0 * np.exp(-((lon_g - hx2) ** 2 / 160.0 + (lat_g - hy2) ** 2 / 60.0))
            + low2
            + 2.5 * np.sin((lon_g + 90.0) * 0.06 + t * 2.0)
        )

        # Precipitation bands tied to both cyclones
        p1 = 22.0 * np.exp(-((lon_g - (lx1 + 3.5)) ** 2 / 38.0 + (lat_g - (ly1 + 0.8)) ** 2 / 14.0))
        p1_comma = 14.0 * np.exp(-((lon_g - (lx1 - 2.5)) ** 2 / 26.0 + (lat_g - (ly1 + 3.2)) ** 2 / 10.0))
        p2 = (18.0 * np.exp(-((lon_g - lx2) ** 2 / 34.0 + (lat_g - ly2) ** 2 / 12.0))) if t > 0.30 else 0.0
        # Add Gulf/Southeast warm rain band
        p3 = 16.0 * np.exp(-((lon_g - (-83.0 + 10.0 * t)) ** 2 / 65.0 + (lat_g - 29.0) ** 2 / 10.0))
        tp_6h_mm = (p1 + p1_comma + p2 + p3) * 0.72

        # Realistic surface temp & elevated warm nose crossing storm center
        t2m_c = 15.0 - 0.88 * (lat_g - 24.0) - 3.5 * np.cos(t * 2.0 * np.pi)
        # Warm nose protrudes slightly north of surface 0C line ahead of low
        warm_nose_c = t2m_c + 4.8 * np.exp(-((lon_g - (lx1 + 4.0)) ** 2 / 48.0 + (lat_g - (ly1 + 2.5)) ** 2 / 9.0))

        ptype = np.zeros_like(tp_6h_mm, dtype=np.uint8)
        wet = tp_6h_mm >= 0.6

        is_snow = (t2m_c <= 1.2) & (warm_nose_c <= 0.5)
        is_frzr = (t2m_c <= 0.0) & (warm_nose_c > 2.2) & (t2m_c > -4.5)
        is_sleet = (t2m_c <= 0.4) & (warm_nose_c > 0.5) & ~is_frzr
        is_rain = ~is_snow & ~is_sleet & ~is_frzr

        ptype[wet & is_rain] = 1
        ptype[wet & is_snow] = 2
        ptype[wet & is_sleet] = 3
        ptype[wet & is_frzr] = 4

        slr = np.interp(t2m_c, [-18, -12, -6, -1, 2], [20, 16, 12, 9, 6])
        swe_mm = np.where(ptype == 2, tp_6h_mm, np.where(ptype == 3, tp_6h_mm * 0.25, 0.0))
        snow_6h_in = swe_mm * slr * MM_TO_IN
        precip_6h_in = tp_6h_mm * MM_TO_IN

        valid_dt = run_dt + dt.timedelta(hours=step_h)
        mix = (wet & (np.abs(t2m_c) < 1.6)).astype(np.uint8)
        tw = t2m_c-0.8
        payload = {
            "precip_6h_in": precip_6h_in.astype("<f4"),
            "snow_6h_in": snow_6h_in.astype("<f4"),
            "t2m_c": np.round(t2m_c, 1).astype("<f4"),
            "msl_hpa": np.round(msl_hpa, 1).astype("<f4"),
            "ptype": ptype,
            "ptype_mix": mix,
            "tw2m_c": tw.astype("<f4"),
            "tw_aloft_max_c": (warm_nose_c-1.5).astype("<f4"),
            "tw_zero_agl_m": np.where(tw>0,tw*150,np.nan).astype("<f4"),
            "thickness_dam": (540+t2m_c*1.8).astype("<f4"),
        }
        for k,code in (("rain",1),("snow",2),("sleet",3),("frzr",4)):
            payload[f"ptype_{k}_prob"]=np.where(ptype==code,100,np.where(mix,40,0)).astype(np.uint8)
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
            "schema_version": SCHEMA_VERSION,
            "algorithm_version": "synthetic-demo",
            "ptype_method": "synthetic-demo",
            "snow_method": "synthetic-demo",
            "ptype_codes": {
                "0": "none",
                "1": "rain",
                "2": "snow",
                "3": "sleet",
                "4": "freezing_rain",
            },
            "fields": {
                k: {
                    "file": f"{k}.bin",
                    "dtype": "uint8" if v.dtype == np.uint8 else "float32le",
                    "units": (
                        "code" if k == "ptype"
                        else ("degC" if k == "t2m_c"
                              else ("hPa" if k == "msl_hpa" else "in"))
                    ),
                }
                for k, v in payload.items()
            },
        }
        zname = f"f{step_h:03d}.bin.zip"
        zpath = cdir / zname
        write_step(zpath,header,payload)
        total_bytes += zpath.stat().st_size
        files[str(step_h)] = f"data/{cycle_id}/{zname}"

    return {
        "id": cycle_id,
        "cycle": cycle_label,
        "init_time_utc": run_dt.isoformat(),
        "model": "aifs-single (DEMO)",
        "resolution": "0.25deg",
        "source_channel": "synthetic-demo",
        "schema_version": SCHEMA_VERSION,
        "algorithm_version": "synthetic-demo",
        "ptype_method": "synthetic-demo",
        "has_thickness_dam": True,
        "has_tw_contours": True,
        "has_msl": True,
        "has_native_sf": False,
        "has_t925": True,
        "has_t700": True,
        "snow_method": "synthetic-demo",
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
    global DOCS_DIR,DATA_DIR
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--docs-dir",default="demo-docs",help="Separate demo output")
    args=ap.parse_args()
    DOCS_DIR=Path(args.docs_dir);DATA_DIR=DOCS_DIR/"data"
    if DOCS_DIR.resolve()==Path("docs").resolve():
        ap.error("Use a separate output directory, not operational docs")
    if (DATA_DIR/"manifest.json").exists():
        old=json.loads((DATA_DIR/"manifest.json").read_text())
        if not old.get("demo"):ap.error("Refusing to overwrite non-demo data")
    shutil.copytree("docs",DOCS_DIR,dirs_exist_ok=True,ignore=shutil.ignore_patterns("data"))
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
    for c in cycles:validate_cycle(c,DOCS_DIR)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Generated DEMO cycles ({c00['id']}, {c12['id']}). Total zip size: {(c00['zip_bundle_bytes']+c12['zip_bundle_bytes'])/1e6:.2f} MB")


if __name__ == "__main__":
    main()
