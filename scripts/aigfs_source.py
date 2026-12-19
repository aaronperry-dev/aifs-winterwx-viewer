"""NOAA AIGFS (operational AI GFS, 0.25 deg) reader for the shared winter pipeline.

Files on NOMADS: aigfs.YYYYMMDD/HH/model/atmos/grib2/aigfs.tHHz.{sfc,pres}.fFFF.grib2 with wgrib2 .idx.
sfc: 2-m TMP, PRMSL, APCP (6-hour interval and 0-N total); pres: HGT/TMP/SPFH/VVEL on 13 levels.
AIGFS has no 2-m dewpoint, surface pressure, orography or snowfall, so the pipeline derives them:
terrain is the static ECMWF 0.25 deg orography (terrain_0p25.bin, same grid), surface pressure comes
from PRMSL and terrain, 2-m dewpoint from the specific humidity at the surface, and snowfall from the
thermal (Bourgouin) snow share of total precipitation.
"""
from __future__ import annotations
import datetime as dt
from pathlib import Path
import numpy as np

BASE = "https://nomads.ncep.noaa.gov/pub/data/nccf/com/aigfs/prod"
CHANNEL = "nomads"
TERRAIN = Path(__file__).with_name("terrain_0p25.bin")


def urls(run_dt: dt.datetime, step: int, kind: str):
    d, h = run_dt.strftime("%Y%m%d"), run_dt.strftime("%H")
    g = f"{BASE}/aigfs.{d}/{h}/model/atmos/grib2/aigfs.t{h}z.{kind}.f{step:03d}.grib2"
    return g + ".idx", g


def parse_idx(text: str):
    """wgrib2 inventory -> [{'var','level','fcst','_offset','_length'(None for last)}]."""
    rows = []
    for line in text.strip().splitlines():
        parts = line.split(":")
        if len(parts) < 6:
            continue
        rows.append({"var": parts[3], "level": parts[4], "fcst": parts[5], "_offset": int(parts[1]), "_length": None})
    for a, b in zip(rows, rows[1:]):
        a["_length"] = b["_offset"] - a["_offset"]
    return rows


def wanted(step: int, levels, omega_levels):
    """(key, file kind, var, level text, fcst text or None) for one step."""
    w = [("t2m", "sfc", "TMP", "2 m above ground", None), ("msl", "sfc", "PRMSL", "mean sea level", None)]
    if step:
        w.append(("tp", "sfc", "APCP", "surface", f"{step - 6}-{step} hour acc fcst"))
    for p in levels:
        w += [(f"t{p}", "pres", "TMP", f"{p} mb", None), (f"z{p}", "pres", "HGT", f"{p} mb", None),
              (f"q{p}", "pres", "SPFH", f"{p} mb", None)]
    w += [(f"w{p}", "pres", "VVEL", f"{p} mb", None) for p in omega_levels]
    return w


def file_size(client, url: str) -> int:
    r = client.get(url, headers={"Range": "bytes=0-0", "Accept-Encoding": "identity"})
    cr = r.headers.get("Content-Range", "") if r is not None else ""
    if "/" not in cr:
        raise RuntimeError(f"No size for {url}")
    return int(cr.rsplit("/", 1)[1])


def terrain(shape):
    zs = np.fromfile(TERRAIN, dtype="<f4").astype(float)
    if zs.size != shape[0] * shape[1]:
        raise ValueError("terrain_0p25.bin does not match the domain grid")
    return zs.reshape(shape), {"units": "m", "step_type": "instant", "start_step": 0, "end_step": 0}
