#!/usr/bin/env python3
"""
ECMWF AIFS Single 0.25-deg Winter Weather Pipeline (schema_version 5)
---------------------------------------------------------------------
- Fetches 00Z and 12Z operational runs out to F+240h (6-hour steps: 6..240).
- Pulls ONLY required and available optional GRIB2 messages via HTTP Range
  requests using each step's JSON-lines .index sidecar file (1 range request
  per message; no multipart).
- Respects server rate limits: single keep-alive HTTP connection, strictly
  sequential requests, configurable inter-request delay, Retry-After support,
  exponential backoff with jitter, and mirror fallback (ECMWF -> AWS -> GCS).
- Dynamically inspects GRIB2 grid origin/scanning/units via ecCodes.
- Classifies 6-hour precipitation type using a Birk et al. (2021)-style
  wet-bulb Bourgouin energy-area method (ME_Tw / RE_Tw, sfc-925-850-700 hPa)
  with q-derived RH_w (since AIFS omits r) and safe fallbacks:
    0 = None / Dry / Trace (tp_6h < 0.6 mm)
    1 = Rain
    2 = Snow
    3 = Sleet (Ice Pellets)
    4 = Freezing Rain
- Computes 6-hour snowfall (snow_6h_in) preferring native AIFS sf (falling
  back to tp) multiplied by a continuous DGZ / ice-RH / omega / surface Tw
  SLR (4:1 to 25:1) with endpoint phase weighting:
    - Native sf: sleet-only damping (0.5 both endpoints, 0.85 one endpoint)
    - tp fallback: full phase weighting (1.0 snow, 0.5 snow/mix or snow/rain,
      0.1 mix/mix or dry-to-mix, 0.0 pure rain)
    - Automatic fallback to 2m-temperature SLR (6:1 to 20:1) if <3 common
      t/q pressure levels are available.
  Note: Specific humidity (q) is fetched at 1000-400 hPa and vertical velocity
  omega (w) at 925-400 hPa.
- Stores compact little-endian binary grids inside fNNN.bin.zip:
    precip_6h_in  (float32le, inches)
    snow_6h_in    (float32le, inches)
    t2m_c         (float32le, deg C)
    thickness_dam (float32le, dam; 1000-500 hPa)
    msl_hpa       (float32le, hPa; optional)
    ptype         (uint8, 0..4)
    ptype_mix     (uint8, 0=pure, 1=transition/mixed)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import random
import shutil
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import requests
from requests.adapters import HTTPAdapter

try:
    import eccodes
except ImportError as exc:
    raise SystemExit(
        "eccodes Python package (and system libeccodes) is required. "
        "Install libeccodes-dev and `pip install eccodes`."
    ) from exc

DOMAIN = {
    "lon_min": -127.0,
    "lon_max": -64.0,
    "lat_min": 23.0,
    "lat_max": 53.0,
}

STEPS = list(range(6, 246, 6))

MIRRORS: List[Tuple[str, str]] = [
    ("ecmwf", "https://data.ecmwf.int/forecasts"),
    ("aws", "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com"),
    ("gcs", "https://storage.googleapis.com/ecmwf-open-data"),
]

REQUIRED_SPECS = [
    {"key": "tp",    "levtype": "sfc", "param": "tp", "levelist": None},
    {"key": "t2m",   "levtype": "sfc", "param": "2t", "levelist": None},
    {"key": "t850",  "levtype": "pl",  "param": "t",  "levelist": "850"},
    {"key": "z1000", "levtype": "pl",  "param": "z",  "levelist": "1000"},
    {"key": "z500",  "levtype": "pl",  "param": "z",  "levelist": "500"},
]

OPTIONAL_SPECS = [
    {"key": "msl",   "levtype": "sfc", "param": "msl", "levelist": None},
    {"key": "d2m",   "levtype": "sfc", "param": "2d",  "levelist": None},
    {"key": "sf",    "levtype": "sfc", "param": "sf",  "levelist": None},
    # Temperature profile for Bourgouin (925/850/700; t850 in REQUIRED_SPECS) + DGZ SLR (1000-400)
    {"key": "t1000", "levtype": "pl",  "param": "t",   "levelist": "1000"},
    {"key": "t925",  "levtype": "pl",  "param": "t",   "levelist": "925"},
    {"key": "t700",  "levtype": "pl",  "param": "t",   "levelist": "700"},
    {"key": "t600",  "levtype": "pl",  "param": "t",   "levelist": "600"},
    {"key": "t500",  "levtype": "pl",  "param": "t",   "levelist": "500"},
    {"key": "t400",  "levtype": "pl",  "param": "t",   "levelist": "400"},
    # Geopotential for exact Bourgouin layer thickness (z1000/z500 in REQUIRED_SPECS)
    {"key": "z925",  "levtype": "pl",  "param": "z",   "levelist": "925"},
    {"key": "z850",  "levtype": "pl",  "param": "z",   "levelist": "850"},
    {"key": "z700",  "levtype": "pl",  "param": "z",   "levelist": "700"},
    # Specific humidity (AIFS publishes q in kg kg**-1; r is absent) -> RH_w (Bourgouin) & RH_i (DGZ)
    {"key": "q1000", "levtype": "pl",  "param": "q",   "levelist": "1000"},
    {"key": "q925",  "levtype": "pl",  "param": "q",   "levelist": "925"},
    {"key": "q850",  "levtype": "pl",  "param": "q",   "levelist": "850"},
    {"key": "q700",  "levtype": "pl",  "param": "q",   "levelist": "700"},
    {"key": "q600",  "levtype": "pl",  "param": "q",   "levelist": "600"},
    {"key": "q500",  "levtype": "pl",  "param": "q",   "levelist": "500"},
    {"key": "q400",  "levtype": "pl",  "param": "q",   "levelist": "400"},
    # Vertical velocity omega (Pa s**-1; negative = upward lift) for DGZ lift weighting
    {"key": "w925",  "levtype": "pl",  "param": "w",   "levelist": "925"},
    {"key": "w850",  "levtype": "pl",  "param": "w",   "levelist": "850"},
    {"key": "w700",  "levtype": "pl",  "param": "w",   "levelist": "700"},
    {"key": "w600",  "levtype": "pl",  "param": "w",   "levelist": "600"},
    {"key": "w500",  "levtype": "pl",  "param": "w",   "levelist": "500"},
    {"key": "w400",  "levtype": "pl",  "param": "w",   "levelist": "400"},
]

SLEET_SNOW_FRACTION = 0.25  # Legacy constant retained; replaced by endpoint phase weighting
GRAVITY = 9.80665
MM_TO_IN = 0.03937007874015748

PTYPE_DRY = 0
PTYPE_RAIN = 1
PTYPE_SNOW = 2
PTYPE_SLEET = 3
PTYPE_FRZR = 4
PTYPE_MIX = 5

WET_6H_THRESHOLD_MM = 0.6

ME_MELT_THRESHOLD_JKG = 5.6
BOURGOUIN_MELT_FULL_JKG = 13.2
BOURGOUIN_SLEET_INTERCEPT_JKG = 56.0
BOURGOUIN_SLEET_SLOPE = 0.66
SFC_TW_FREEZING_MAX_C = 0.0
MIX_BORDER_BAND_JKG = 10.0

USER_AGENT = (
    "aifs-winterwx-viewer/2.1 "
    "(+https://aaronperry-dev.github.io/aifs-winterwx-viewer/; polite sequential byte-range client)"
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S UTC",
)
log = logging.getLogger("aifs-pipeline")


class RateLimitedSession:
    def __init__(
        self,
        min_interval_s: float = 0.35,
        max_retries: int = 5,
        timeout_s: float = 45.0,
        base_backoff_s: float = 2.0,
    ) -> None:
        self.min_interval_s = max(0.0, min_interval_s)
        self.max_retries = max_retries
        self.timeout_s = timeout_s
        self.base_backoff_s = base_backoff_s
        self._last_request_ts = 0.0
        self.total_bytes = 0
        self.total_requests = 0

        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=1, pool_maxsize=1, max_retries=0)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers.update({"User-Agent": USER_AGENT})

    def _throttle(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last_request_ts
        if elapsed < self.min_interval_s:
            time.sleep(self.min_interval_s - elapsed)
        self._last_request_ts = time.monotonic()

    @staticmethod
    def _parse_retry_after(header_val: Optional[str]) -> Optional[float]:
        if not header_val:
            return None
        try:
            return max(0.0, float(header_val.strip()))
        except ValueError:
            return None

    def get(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        allow_404: bool = False,
    ) -> Optional[requests.Response]:
        for attempt in range(self.max_retries + 1):
            self._throttle()
            self.total_requests += 1
            try:
                resp = self.session.get(url, headers=headers, timeout=self.timeout_s)
            except requests.RequestException as exc:
                if attempt >= self.max_retries:
                    raise RuntimeError(f"GET failed after retries for {url}: {exc}") from exc
                wait = self.base_backoff_s * (2 ** attempt) + random.uniform(0.0, 1.0)
                log.warning("Network error (%s). Backing off %.1fs...", exc, wait)
                time.sleep(wait)
                continue

            if resp.status_code == 404 and allow_404:
                return None

            if resp.status_code in (200, 206):
                self.total_bytes += len(resp.content)
                return resp

            if resp.status_code in (429, 500, 502, 503, 504):
                if attempt >= self.max_retries:
                    raise RuntimeError(
                        f"HTTP {resp.status_code} persisted after {self.max_retries} retries: {url}"
                    )
                retry_after = self._parse_retry_after(resp.headers.get("Retry-After"))
                wait = (
                    retry_after
                    if retry_after is not None
                    else self.base_backoff_s * (2 ** attempt) + random.uniform(0.25, 1.25)
                )
                wait = min(wait, 60.0)
                log.warning(
                    "HTTP %s on %s (attempt %d/%d). Sleeping %.1fs...",
                    resp.status_code,
                    url,
                    attempt + 1,
                    self.max_retries,
                    wait,
                )
                time.sleep(wait)
                continue

            raise RuntimeError(f"Unexpected HTTP {resp.status_code} for {url}")

        return None


def build_step_urls(base_url: str, run_dt: dt.datetime, step_h: int) -> Tuple[str, str]:
    ymd = run_dt.strftime("%Y%m%d")
    hh = run_dt.strftime("%H")
    prefix = f"{base_url}/{ymd}/{hh}z/aifs-single/0p25/oper"
    stem = f"{ymd}{hh}0000-{step_h}h-oper-fc"
    return f"{prefix}/{stem}.index", f"{prefix}/{stem}.grib2"


def parse_index_jsonl(text: str) -> List[dict]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def find_index_record(records: List[dict], spec: dict) -> Optional[dict]:
    target_levtype = str(spec["levtype"])
    target_param = str(spec["param"])
    target_level = None if spec["levelist"] is None else str(spec["levelist"])

    for rec in records:
        if str(rec.get("levtype", "")) != target_levtype:
            continue
        if str(rec.get("param", "")) != target_param:
            continue
        if target_level is not None and str(rec.get("levelist", "")) != target_level:
            continue
        if target_level is None and rec.get("levelist") not in (None, ""):
            continue
        if "_offset" in rec and "_length" in rec:
            return rec
    return None


def candidate_runs(
    now_utc: dt.datetime,
    forced_cycle: Optional[int] = None,
    forced_date: Optional[str] = None,
    lookback_runs: int = 6,
) -> List[dt.datetime]:
    if forced_date and forced_cycle is not None:
        d = dt.datetime.strptime(forced_date, "%Y-%m-%d").replace(
            hour=forced_cycle, tzinfo=dt.timezone.utc
        )
        return [d]

    base_hour = 12 if now_utc.hour >= 12 else 0
    latest = now_utc.replace(hour=base_hour, minute=0, second=0, microsecond=0)
    runs = []
    cur = latest
    while len(runs) < lookback_runs:
        if forced_cycle is None or cur.hour == forced_cycle:
            runs.append(cur)
        cur -= dt.timedelta(hours=12)
    return runs


def discover_latest_available_run(
    client: RateLimitedSession,
    now_utc: dt.datetime,
    forced_cycle: Optional[int] = None,
    forced_date: Optional[str] = None,
    final_step: int = 240,
) -> Tuple[dt.datetime, str, str]:
    runs = candidate_runs(now_utc, forced_cycle=forced_cycle, forced_date=forced_date)
    for run_dt in runs:
        for channel, base_url in MIRRORS:
            idx_url, _ = build_step_urls(base_url, run_dt, final_step)
            log.info("Probing cycle %s step +%dh on %s...", run_dt.strftime("%Y-%m-%d %HZ"), final_step, channel)
            try:
                resp = client.get(idx_url, allow_404=True)
            except RuntimeError as exc:
                log.warning("Mirror %s error while probing: %s", channel, exc)
                continue
            if resp is not None and resp.status_code == 200 and resp.text.strip():
                log.info("Found complete run %s on %s", run_dt.strftime("%Y-%m-%d %HZ"), channel)
                return run_dt, channel, base_url
    raise RuntimeError("No complete AIFS Single 00Z/12Z cycle (through F+240h) found on any mirror.")


def fetch_byte_range(
    client: RateLimitedSession,
    grib_url: str,
    offset: int,
    length: int,
) -> bytes:
    if offset < 0 or length <= 0:
        raise ValueError(f"Invalid byte range offset={offset}, length={length} for {grib_url}")
    end_byte = offset + length - 1
    resp = client.get(grib_url, headers={"Range": f"bytes={offset}-{end_byte}"})
    if resp is None or resp.status_code != 206 or len(resp.content) != length:
        raise RuntimeError(f"Range read failed for {grib_url} ({offset}-{end_byte})")
    return resp.content


def decode_grib2_message(
    raw_bytes: bytes, domain: dict
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, dict]:
    gid = eccodes.codes_new_from_message(raw_bytes)
    try:
        ni = int(eccodes.codes_get(gid, "Ni"))
        nj = int(eccodes.codes_get(gid, "Nj"))
        lat0 = float(eccodes.codes_get(gid, "latitudeOfFirstGridPointInDegrees"))
        lon0 = float(eccodes.codes_get(gid, "longitudeOfFirstGridPointInDegrees"))
        di = float(eccodes.codes_get(gid, "iDirectionIncrementInDegrees"))
        dj = float(eccodes.codes_get(gid, "jDirectionIncrementInDegrees"))
        i_neg = int(eccodes.codes_get(gid, "iScansNegatively"))
        j_pos = int(eccodes.codes_get(gid, "jScansPositively"))

        units = str(eccodes.codes_get(gid, "units"))
        short_name = str(eccodes.codes_get(gid, "shortName"))
        start_step = int(eccodes.codes_get(gid, "startStep"))
        end_step = int(eccodes.codes_get(gid, "endStep"))
        step_type = str(eccodes.codes_get(gid, "stepType"))
        bitmap_present = int(eccodes.codes_get(gid, "bitmapPresent"))
        missing_value = float(eccodes.codes_get(gid, "missingValue"))

        vals = np.asarray(eccodes.codes_get_values(gid), dtype=np.float64)
    finally:
        eccodes.codes_release(gid)

    if bitmap_present:
        vals = np.where(vals == missing_value, np.nan, vals)

    grid = vals.reshape((nj, ni))

    lons_raw = lon0 + (-di if i_neg else di) * np.arange(ni, dtype=np.float64)
    lons_norm = ((lons_raw + 180.0) % 360.0) - 180.0
    lon_order = np.argsort(lons_norm)
    lons_asc = lons_norm[lon_order]
    grid = grid[:, lon_order]

    lats_raw = lat0 + (dj if j_pos else -dj) * np.arange(nj, dtype=np.float64)
    if j_pos:
        lats_desc = lats_raw[::-1]
        grid = grid[::-1, :]
    else:
        lats_desc = lats_raw

    lat_mask = (lats_desc <= domain["lat_max"]) & (lats_desc >= domain["lat_min"])
    lon_mask = (lons_asc >= domain["lon_min"]) & (lons_asc <= domain["lon_max"])

    return (
        grid[np.ix_(lat_mask, lon_mask)],
        lons_asc[lon_mask],
        lats_desc[lat_mask],
        {
            "short_name": short_name,
            "units": units,
            "step_type": step_type,
            "start_step": start_step,
            "end_step": end_step,
            "dx": float(abs(di)),
            "dy": float(abs(dj)),
        },
    )


def precip_to_mm(arr: np.ndarray, units: str) -> np.ndarray:
    u = units.strip().lower()
    clean = np.nan_to_num(arr, nan=0.0)
    if "kg" in u:
        return clean
    if u in ("m", "m of water equivalent") or (u.startswith("m") and "mm" not in u):
        return clean * 1000.0
    return clean


def temp_to_c(arr: np.ndarray, units: str) -> np.ndarray:
    u = units.strip().lower()
    if u in ("k", "kelvin") or (u == "" and float(np.nanmean(arr)) > 100.0):
        return arr - 273.15
    return arr


def pressure_to_hpa(arr: np.ndarray, units: str) -> np.ndarray:
    u = units.strip().lower()
    if u in ("pa", "pascal") or (u not in ("hpa", "mb") and float(np.nanmean(arr)) > 2000.0):
        return arr / 100.0
    return arr


def compute_slr(t2m_c: np.ndarray) -> np.ndarray:
    """Fallback 2m-temperature SLR ramp (6:1 at +2 C to 20:1 at -18 C)."""
    xp = np.array([-18.0, -12.0, -6.0, -1.0, 2.0], dtype=np.float64)
    fp = np.array([20.0,  16.0,  12.0,  9.0, 6.0], dtype=np.float64)
    return np.interp(t2m_c, xp, fp)


def wet_bulb_from_t_rh_c(temp_c: np.ndarray, rh_pct: np.ndarray) -> np.ndarray:
    rh = np.clip(rh_pct, 1.0, 100.0)
    t = temp_c
    tw = (
        t * np.arctan(0.151977 * np.sqrt(rh + 8.313659))
        + np.arctan(t + rh)
        - np.arctan(rh - 1.676331)
        + 0.00391838 * (rh ** 1.5) * np.arctan(0.023101 * rh)
        - 4.686035
    )
    return np.minimum(tw, t)


def wet_bulb_from_t_td_c(temp_c: np.ndarray, dew_c: np.ndarray) -> np.ndarray:
    td = np.minimum(dew_c, temp_c)
    es_t = np.exp((17.625 * temp_c) / (243.04 + temp_c))
    es_d = np.exp((17.625 * td) / (243.04 + td))
    rh_pct = np.clip(100.0 * (es_d / np.maximum(es_t, 1e-9)), 1.0, 100.0)
    return wet_bulb_from_t_rh_c(temp_c, rh_pct)


EPS_WATER = 0.62198


def es_water_hpa(t_c: np.ndarray) -> np.ndarray:
    tc = np.clip(t_c, -90.0, 60.0)
    return 6.1094 * np.exp((17.625 * tc) / (243.04 + tc))


def es_ice_hpa(t_c: np.ndarray) -> np.ndarray:
    tc = np.clip(t_c, -90.0, 60.0)
    return 6.1121 * np.exp((22.587 * tc) / (273.86 + tc))


def q_to_rh_ice_and_water_pct(
    q_raw: np.ndarray, t_c: np.ndarray, p_hpa: float, units: str
) -> Tuple[np.ndarray, np.ndarray]:
    u = units.strip().lower()
    q = q_raw / 1000.0 if ("g kg" in u and "kg kg" not in u) else q_raw
    q = np.clip(np.nan_to_num(q, nan=0.0), 0.0, 0.05)
    e_hpa = (q * p_hpa) / (EPS_WATER + (1.0 - EPS_WATER) * q)
    es_w = np.maximum(es_water_hpa(t_c), 1e-6)
    es_i = np.where(t_c < 0.0, np.maximum(es_ice_hpa(t_c), 1e-6), es_w)
    rh_w = np.clip(100.0 * (e_hpa / es_w), 0.0, 100.0)
    rh_i = np.clip(100.0 * (e_hpa / es_i), 0.0, 120.0)
    return rh_i, rh_w


def omega_to_pas(arr: np.ndarray, units: str) -> np.ndarray:
    u = units.strip().lower()
    clean = np.nan_to_num(arr, nan=0.0)
    if "hpa" in u or "mb" in u:
        return clean * 100.0
    return clean


def interp_profile_lnp(
    levels_dict: Dict[float, np.ndarray], target_p_hpa: np.ndarray
) -> np.ndarray:
    p_src = np.array(sorted(levels_dict.keys()), dtype=np.float64)
    ln_src = np.log(p_src)
    stack = np.stack([np.asarray(levels_dict[p], dtype=np.float64) for p in p_src], axis=0)
    ln_tgt = np.log(target_p_hpa)
    out = np.empty((len(target_p_hpa),) + stack.shape[1:], dtype=np.float64)
    for k, lp in enumerate(ln_tgt):
        if lp <= ln_src[0]:
            out[k] = stack[0]
        elif lp >= ln_src[-1]:
            out[k] = stack[-1]
        else:
            hi = int(np.searchsorted(ln_src, lp))
            lo = hi - 1
            w = (lp - ln_src[lo]) / (ln_src[hi] - ln_src[lo])
            out[k] = stack[lo] + w * (stack[hi] - stack[lo])
    return out


def compute_slr_dgz_profile(
    t2m_c: np.ndarray,
    d2m_c: Optional[np.ndarray],
    t_pl_c: Dict[float, np.ndarray],
    rhi_pl_pct: Dict[float, np.ndarray],
    w_pl_pas: Optional[Dict[float, np.ndarray]] = None,
) -> Tuple[np.ndarray, str]:
    """Compute continuous SLR (4:1 to 25:1) from DGZ (-17 to -13 C kernel),
    ice-relative humidity (80-95% from q), upward omega lift (w), and
    surface wet-bulb cap/compaction. Falls back to compute_slr when <3
    common pressure levels exist.
    """
    sfc_tw_c = wet_bulb_from_t_td_c(t2m_c, d2m_c) if d2m_c is not None else (t2m_c - 1.5)

    common_p = sorted(set(t_pl_c.keys()) & set(rhi_pl_pct.keys()))
    if len(common_p) < 3:
        return compute_slr(t2m_c), "t2m_fallback"

    dp = 25.0
    target_p = np.arange(412.5, 950.0, dp, dtype=np.float64)
    t_grid = interp_profile_lnp({p: t_pl_c[p] for p in common_p}, target_p)
    rhi_grid = interp_profile_lnp({p: rhi_pl_pct[p] for p in common_p}, target_p)

    # Smooth DGZ kernel: 1.0 in [-17, -13] C, tapering to 0 at -19 C and -11 C
    f_dgz = np.minimum(
        np.clip((t_grid + 19.0) / 2.0, 0.0, 1.0),
        np.clip((-11.0 - t_grid) / 2.0, 0.0, 1.0),
    )
    # Ice-relative saturation weight: 0 at <=80%, 1 at >=95%
    f_sat = np.clip((rhi_grid - 80.0) / 15.0, 0.0, 1.0)

    w_levels = sorted(set(common_p) & set(w_pl_pas.keys())) if w_pl_pas else []
    has_omega = len(w_levels) >= 3
    if has_omega:
        w_grid = interp_profile_lnp({p: w_pl_pas[p] for p in w_levels}, target_p)
        f_lift = np.clip(-w_grid / 0.15, 0.0, 1.0)
    else:
        f_lift = np.ones_like(f_sat)

    n_eff = np.clip(np.sum(f_dgz * f_sat * f_lift, axis=0) * (dp / 50.0), 0.0, 5.0)
    if not has_omega:
        n_eff = np.clip(n_eff * 0.7, 0.0, 4.0)

    col_w = f_sat * (0.2 + 0.8 * f_lift)
    col_w_sum = np.sum(col_w, axis=0)
    t_eff = np.where(
        col_w_sum > 0.25,
        np.sum(t_grid * col_w, axis=0) / np.maximum(col_w_sum, 1e-6),
        sfc_tw_c,
    )

    base_slr = np.interp(
        t_eff,
        [-28.0, -22.0, -18.0, -8.0, -3.0, 0.0, 2.0],
        [  8.5,   9.5,  10.0, 10.0,  8.5, 7.0, 5.0],
    )
    dgz_boost = 1.4 * n_eff + 0.32 * (n_eff ** 2)
    slr_raw = np.clip(base_slr + dgz_boost, 5.0, 25.0)

    # Smooth surface wet-bulb cap & low-level compaction (prevents mild-BL fluff artifact)
    slr_cap = np.interp(
        sfc_tw_c,
        [-3.0, -1.5, -0.5, 0.0, 0.8, 1.5, 3.0],
        [25.0, 18.0, 13.5, 10.0, 7.5, 5.5, 4.0],
    )
    compaction = np.interp(sfc_tw_c, [-1.5, 1.5], [1.0, 0.75])
    slr = np.clip(np.minimum(slr_raw * compaction, slr_cap), 4.0, 25.0)
    return slr, ("dgz_tw_omega" if has_omega else "dgz_tw_no_omega")


def classify_birk_bourgouin_6h(
    tp_6h_mm: np.ndarray,
    t2m_c: np.ndarray,
    d2m_c: Optional[np.ndarray],
    z1000_m: np.ndarray,
    z500_m: np.ndarray,
    t_levels_c: List[Tuple[float, np.ndarray]],
    z_levels_m: Dict[float, np.ndarray],
    rh_levels_pct: Dict[float, np.ndarray],
) -> Tuple[np.ndarray, np.ndarray, str, np.ndarray, np.ndarray]:
    """Classify 6-hour precip type (0..4) and transition flag (ptype_mix)
    using Birk et al. (2021)-style wet-bulb Bourgouin energy integration
    (ME_Tw / RE_Tw) across available lower/mid-tropospheric levels.
    """
    ptype = np.full(tp_6h_mm.shape, PTYPE_DRY, dtype=np.uint8)
    mix_flag = np.zeros(tp_6h_mm.shape, dtype=np.uint8)

    wet = tp_6h_mm >= WET_6H_THRESHOLD_MM
    if d2m_c is not None:
        sfc_tw_c = wet_bulb_from_t_td_c(t2m_c, d2m_c)
    else:
        sfc_tw_c = t2m_c - 1.5

    if not np.any(wet):
        levels_sorted = sorted(t_levels_c, key=lambda item: item[0], reverse=True)
        tw_aloft_list = []
        for p_hpa, t_arr in levels_sorted:
            if p_hpa in rh_levels_pct:
                tw_aloft_list.append(wet_bulb_from_t_rh_c(t_arr, rh_levels_pct[p_hpa]))
            else:
                tw_aloft_list.append(t_arr - 1.0)
        tw_aloft_max_c = np.max(np.stack(tw_aloft_list, axis=0), axis=0) if tw_aloft_list else (t2m_c - 1.5)
        return ptype, mix_flag, "birk_bourgouin_tw", sfc_tw_c, tw_aloft_max_c

    levels_sorted = sorted(t_levels_c, key=lambda item: item[0], reverse=True)
    thickness_total = np.maximum(z500_m - z1000_m, 4500.0)
    fallback_frac = {1000.0: 0.02, 925.0: 0.14, 850.0: 0.27, 700.0: 0.54, 500.0: 1.0}

    z_stack = [z1000_m]
    tw_stack = [sfc_tw_c]
    for p_hpa, t_arr in levels_sorted:
        if p_hpa in z_levels_m:
            z_arr = z_levels_m[p_hpa]
        else:
            frac = fallback_frac.get(p_hpa, max(0.0, min(1.0, (1000.0 - p_hpa) / 500.0)))
            z_arr = z1000_m + frac * thickness_total
        if p_hpa in rh_levels_pct:
            tw_arr = wet_bulb_from_t_rh_c(t_arr, rh_levels_pct[p_hpa])
        else:
            tw_arr = t_arr - 1.0
        z_stack.append(z_arr)
        tw_stack.append(tw_arr)

    z_arr_3d = np.stack(z_stack, axis=0).astype(np.float64, copy=False)
    tw_arr_3d = np.stack(tw_stack, axis=0).astype(np.float64, copy=False)

    # Top-down piecewise-linear trapezoidal integration splitting at Tw = 0 C.
    # Accumulate positive melting energy (me_aloft) across sfc->top and negative
    # refreezing energy (re_low) strictly below any positive melting layer.
    scale = GRAVITY / 273.15
    me_aloft = np.zeros(t2m_c.shape, dtype=np.float64)
    re_low = np.zeros(t2m_c.shape, dtype=np.float64)
    seen_warm = np.zeros(t2m_c.shape, dtype=bool)

    for i in range(z_arr_3d.shape[0] - 2, -1, -1):
        z_lo, z_hi = z_arr_3d[i], z_arr_3d[i + 1]
        tw_lo, tw_hi = tw_arr_3d[i], tw_arr_3d[i + 1]
        dz = np.maximum(z_hi - z_lo, 0.0)

        both_warm = (tw_hi >= 0.0) & (tw_lo >= 0.0)
        both_cold = (tw_hi <= 0.0) & (tw_lo <= 0.0)
        enter_warm = (tw_hi <= 0.0) & (tw_lo > 0.0)  # cold above, warm below
        exit_warm = (tw_hi > 0.0) & (tw_lo <= 0.0)   # warm above, cold below

        pos = np.where(both_warm, 0.5 * (tw_hi + tw_lo) * dz * scale, 0.0)
        neg_full = np.where(both_cold, 0.5 * (-tw_hi - tw_lo) * dz * scale, 0.0)

        denom_ew = np.maximum(tw_lo - tw_hi, 1e-9)
        f_warm_ew = np.where(enter_warm, tw_lo / denom_ew, 0.0)
        pos = np.where(enter_warm, 0.5 * tw_lo * (f_warm_ew * dz) * scale, pos)

        denom_xw = np.maximum(tw_hi - tw_lo, 1e-9)
        f_warm_xw = np.where(exit_warm, tw_hi / denom_xw, 0.0)
        f_cold_xw = 1.0 - f_warm_xw
        pos = np.where(exit_warm, 0.5 * tw_hi * (f_warm_xw * dz) * scale, pos)
        neg_below = np.where(exit_warm, 0.5 * (-tw_lo) * (f_cold_xw * dz) * scale, 0.0)

        me_aloft += pos
        re_low += np.where(seen_warm, neg_full, 0.0) + neg_below
        seen_warm |= (both_warm | enter_warm | exit_warm)

    mode = "birk_bourgouin_tw_full" if (d2m_c is not None and len(z_levels_m) >= 2) else "birk_bourgouin_tw_proxy"

    ptype[wet] = PTYPE_RAIN

    no_melt = me_aloft < ME_MELT_THRESHOLD_JKG
    cold_sfc = sfc_tw_c <= SFC_TW_FREEZING_MAX_C

    ptype[wet & no_melt & (t2m_c <= 1.8)] = PTYPE_SNOW

    has_melt = ~no_melt
    sleet_threshold = BOURGOUIN_SLEET_INTERCEPT_JKG + BOURGOUIN_SLEET_SLOPE * me_aloft
    is_sleet = wet & has_melt & cold_sfc & (re_low >= sleet_threshold)
    is_frzr = wet & has_melt & cold_sfc & (~is_sleet)

    ptype[is_sleet] = PTYPE_SLEET
    ptype[is_frzr] = PTYPE_FRZR

    near_mix = wet & (
        ((me_aloft >= ME_MELT_THRESHOLD_JKG) & (me_aloft <= BOURGOUIN_MELT_FULL_JKG))
        | (np.abs(me_aloft - ME_MELT_THRESHOLD_JKG) < 4.0)
        | (has_melt & cold_sfc & (np.abs(re_low - sleet_threshold) <= MIX_BORDER_BAND_JKG))
        | ((t2m_c > 0.5) & (t2m_c <= 2.2) & (ptype == PTYPE_SNOW))
    )
    mix_flag[near_mix] = 1
    tw_aloft_max_c = np.max(tw_arr_3d[1:], axis=0) if tw_arr_3d.shape[0] > 1 else sfc_tw_c
    return ptype, mix_flag, mode, sfc_tw_c, tw_aloft_max_c


def write_step_bin_zip(zip_path: Path, header: dict, arrays: Dict[str, np.ndarray]) -> int:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = zip_path.with_suffix(".zip.tmp")
    with zipfile.ZipFile(
        tmp_path, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as zf:
        zf.writestr("header.json", json.dumps(header, separators=(",", ":")))
        for name, arr in arrays.items():
            if arr.dtype == np.uint8:
                zf.writestr(f"{name}.bin", arr.tobytes(order="C"))
            else:
                zf.writestr(f"{name}.bin", np.asarray(arr, dtype="<f4").tobytes(order="C"))
    tmp_path.replace(zip_path)
    return zip_path.stat().st_size


def load_manifest(manifest_path: Path) -> dict:
    if manifest_path.exists():
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    return {"updated_utc": None, "cycles": []}


def save_manifest(manifest_path: Path, manifest: dict) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = manifest_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(manifest_path)


def prune_old_cycles(manifest: dict, data_dir: Path, keep_per_cycle: int = 1) -> dict:
    grouped: Dict[str, List[dict]] = {"00Z": [], "12Z": []}
    others: List[dict] = []
    for c in manifest.get("cycles", []):
        key = c.get("cycle", "")
        if key in grouped:
            grouped[key].append(c)
        else:
            others.append(c)

    kept: List[dict] = []
    removed: List[dict] = []
    for key, items in grouped.items():
        items.sort(key=lambda x: x["init_time_utc"], reverse=True)
        kept.extend(items[:keep_per_cycle])
        removed.extend(items[keep_per_cycle:])
    removed.extend(others)

    for c in removed:
        cdir = data_dir / c["id"]
        if cdir.exists():
            log.info("Pruning old cycle directory: %s", cdir)
            shutil.rmtree(cdir)

    kept.sort(key=lambda x: x["init_time_utc"], reverse=True)
    manifest["cycles"] = kept
    return manifest


def run_pipeline(args: argparse.Namespace) -> None:
    if args.date and args.cycle == "auto":
        raise SystemExit("Error: --date requires --cycle 00 or --cycle 12.")

    docs_dir = Path(args.docs_dir)
    data_dir = docs_dir / "data"
    manifest_path = data_dir / "manifest.json"
    manifest = load_manifest(manifest_path)

    client = RateLimitedSession(min_interval_s=args.min_interval, max_retries=args.max_retries)
    now_utc = dt.datetime.now(dt.timezone.utc)
    forced_cycle = None if args.cycle == "auto" else int(args.cycle)

    run_dt, channel, base_url = discover_latest_available_run(
        client, now_utc=now_utc, forced_cycle=forced_cycle, forced_date=args.date, final_step=max(STEPS)
    )

    cycle_label = f"{run_dt.strftime('%H')}Z"
    cycle_id = f"{run_dt.strftime('%Y%m%d_%H')}z"

    existing_ids = {c["id"] for c in manifest.get("cycles", [])}
    if cycle_id in existing_ids and not args.force:
        log.info("Cycle %s is already present in manifest.json; exiting cleanly.", cycle_id)
        return

    if args.dry_run:
        log.info("[dry-run] Would fetch %s (steps %d..%d) from %s", cycle_id, STEPS[0], STEPS[-1], channel)
        return

    cycle_dir = data_dir / cycle_id
    prev_tp_cum_mm: Optional[np.ndarray] = None
    prev_sf_cum_mm: Optional[np.ndarray] = None
    prev_ptype: Optional[np.ndarray] = None

    lons_out: Optional[np.ndarray] = None
    lats_out: Optional[np.ndarray] = None
    dx_out = 0.25
    dy_out = 0.25
    has_msl = False
    has_native_sf = False
    has_d2m = False
    has_t925 = False
    has_t700 = False
    has_q_aloft = False
    has_w_aloft = False
    ptype_mode_last = "birk_bourgouin_tw"
    snow_method_last = "aifs_sf_dgz_tw_omega"
    step_files: Dict[str, str] = {}
    total_zip_bytes = 0

    for step_h in STEPS:
        idx_url, grib_url = build_step_urls(base_url, run_dt, step_h)
        log.info("[%s] Step F+%03dh: fetching .index", cycle_id, step_h)
        idx_resp = client.get(idx_url)
        if idx_resp is None:
            raise RuntimeError(f"Missing index file for step F+{step_h:03d}h: {idx_url}")
        records = parse_index_jsonl(idx_resp.text)

        step_fields: Dict[str, Tuple[np.ndarray, dict]] = {}

        for spec in REQUIRED_SPECS:
            rec = find_index_record(records, spec)
            if rec is None:
                raise RuntimeError(f"Required parameter {spec} not found in index for step F+{step_h:03d}h")
            raw_msg = fetch_byte_range(client, grib_url, int(rec["_offset"]), int(rec["_length"]))
            arr, lons_sub, lats_sub, meta = decode_grib2_message(raw_msg, DOMAIN)
            step_fields[spec["key"]] = (arr, meta)
            if lons_out is None:
                lons_out = lons_sub
                lats_out = lats_sub
                dx_out = meta["dx"]
                dy_out = meta["dy"]

        for spec in OPTIONAL_SPECS:
            rec = find_index_record(records, spec)
            if rec is not None:
                raw_msg = fetch_byte_range(client, grib_url, int(rec["_offset"]), int(rec["_length"]))
                arr, _, _, meta = decode_grib2_message(raw_msg, DOMAIN)
                step_fields[spec["key"]] = (arr, meta)
                key = spec["key"]
                if key == "msl":
                    has_msl = True
                elif key == "sf":
                    has_native_sf = True
                elif key == "d2m":
                    has_d2m = True
                elif key == "t925":
                    has_t925 = True
                elif key == "t700":
                    has_t700 = True

        tp_raw, tp_meta = step_fields["tp"]
        tp_mm = precip_to_mm(tp_raw, tp_meta["units"])
        if tp_meta["start_step"] == 0 and step_h > 6 and prev_tp_cum_mm is not None:
            tp_6h_mm = np.clip(tp_mm - prev_tp_cum_mm, 0.0, None)
            prev_tp_cum_mm = tp_mm
        else:
            tp_6h_mm = np.clip(tp_mm, 0.0, None)
            prev_tp_cum_mm = tp_mm if tp_meta["start_step"] == 0 else (
                tp_6h_mm if prev_tp_cum_mm is None else prev_tp_cum_mm + tp_6h_mm
            )

        t2m_c = temp_to_c(step_fields["t2m"][0], step_fields["t2m"][1]["units"])
        d2m_c = temp_to_c(step_fields["d2m"][0], step_fields["d2m"][1]["units"]) if "d2m" in step_fields else None
        z1000_m = step_fields["z1000"][0] / GRAVITY
        z500_m = step_fields["z500"][0] / GRAVITY

        t_pl_c: Dict[float, np.ndarray] = {
            850.0: temp_to_c(step_fields["t850"][0], step_fields["t850"][1]["units"])
        }
        for p_val, key in [
            (1000.0, "t1000"),
            (925.0, "t925"),
            (700.0, "t700"),
            (600.0, "t600"),
            (500.0, "t500"),
            (400.0, "t400"),
        ]:
            if key in step_fields:
                t_pl_c[p_val] = temp_to_c(step_fields[key][0], step_fields[key][1]["units"])

        # Keep Bourgouin strictly on (925, 850, 700) where exact z levels are fetched
        t_levels_c: List[Tuple[float, np.ndarray]] = [
            (p_val, t_pl_c[p_val]) for p_val in (925.0, 850.0, 700.0) if p_val in t_pl_c
        ]

        z_levels_m: Dict[float, np.ndarray] = {1000.0: z1000_m, 500.0: z500_m}
        for p_val, key in [(925.0, "z925"), (850.0, "z850"), (700.0, "z700")]:
            if key in step_fields:
                z_levels_m[p_val] = step_fields[key][0] / GRAVITY

        rh_levels_pct: Dict[float, np.ndarray] = {}  # RH_w for Bourgouin wet-bulb aloft
        rhi_pl_pct: Dict[float, np.ndarray] = {}     # RH_i for DGZ SLR profile
        for p_val in (1000.0, 925.0, 850.0, 700.0, 600.0, 500.0, 400.0):
            qk = f"q{int(p_val)}"
            if qk in step_fields and p_val in t_pl_c:
                q_arr, q_meta = step_fields[qk]
                rhi, rhw = q_to_rh_ice_and_water_pct(q_arr, t_pl_c[p_val], p_val, q_meta["units"])
                rhi_pl_pct[p_val] = rhi
                if p_val in (925.0, 850.0, 700.0):
                    rh_levels_pct[p_val] = rhw
        if len(rhi_pl_pct) >= 3:
            has_q_aloft = True

        w_pl_pas: Dict[float, np.ndarray] = {}
        for p_val in (925.0, 850.0, 700.0, 600.0, 500.0, 400.0):
            wk = f"w{int(p_val)}"
            if wk in step_fields:
                w_pl_pas[p_val] = omega_to_pas(step_fields[wk][0], step_fields[wk][1]["units"])
        if len(w_pl_pas) >= 3:
            has_w_aloft = True

        ptype, ptype_mix, ptype_mode_last, tw2m_c, tw_aloft_max_c = classify_birk_bourgouin_6h(
            tp_6h_mm=tp_6h_mm,
            t2m_c=t2m_c,
            d2m_c=d2m_c,
            z1000_m=z1000_m,
            z500_m=z500_m,
            t_levels_c=t_levels_c,
            z_levels_m=z_levels_m,
            rh_levels_pct=rh_levels_pct,
        )

        slr, slr_mode = compute_slr_dgz_profile(
            t2m_c=t2m_c,
            d2m_c=d2m_c,
            t_pl_c=t_pl_c,
            rhi_pl_pct=rhi_pl_pct,
            w_pl_pas=w_pl_pas,
        )

        end_snow = ptype == PTYPE_SNOW
        end_rain = ptype == PTYPE_RAIN
        end_sleet = ptype == PTYPE_SLEET
        end_mix = end_sleet | (ptype == PTYPE_FRZR)

        if prev_ptype is not None:
            start_snow = prev_ptype == PTYPE_SNOW
            start_rain = prev_ptype == PTYPE_RAIN
            start_sleet = prev_ptype == PTYPE_SLEET
            start_mix = start_sleet | (prev_ptype == PTYPE_FRZR)
            start_dry = prev_ptype == PTYPE_DRY
        else:
            start_snow = end_snow
            start_rain = end_rain
            start_sleet = end_sleet
            start_mix = end_mix
            start_dry = ptype == PTYPE_DRY
        prev_ptype = ptype.copy()

        if "sf" in step_fields:
            sf_raw, sf_meta = step_fields["sf"]
            sf_mm = precip_to_mm(sf_raw, sf_meta["units"])
            if sf_meta["start_step"] == 0 and step_h > 6 and prev_sf_cum_mm is not None:
                sf_6h_mm = np.clip(sf_mm - prev_sf_cum_mm, 0.0, None)
                prev_sf_cum_mm = sf_mm
            else:
                sf_6h_mm = np.clip(sf_mm, 0.0, None)
                prev_sf_cum_mm = sf_mm if sf_meta["start_step"] == 0 else (
                    sf_6h_mm if prev_sf_cum_mm is None else prev_sf_cum_mm + sf_6h_mm
                )
            # Gentle sleet-only damping on native sf (rain/FRZR already excluded by sf)
            sf_mix_mult = np.where(
                start_sleet & end_sleet,
                0.5,
                np.where(start_sleet | end_sleet, 0.85, 1.0),
            )
            snow_6h_in = sf_6h_mm * slr * sf_mix_mult * MM_TO_IN
            snow_method = f"aifs_sf_{slr_mode}"
        else:
            # Full endpoint phase weighting on tp fallback (keeps pure RAIN at 0.0)
            tp_frac = np.where(
                start_mix & end_mix,
                0.1,
                np.where(
                    (end_snow & start_mix) | (start_snow & end_mix)
                    | (end_snow & start_rain) | (start_snow & end_rain),
                    0.5,
                    np.where(end_snow, 1.0, np.where(start_dry & end_mix, 0.1, 0.0)),
                ),
            )
            snow_6h_in = tp_6h_mm * slr * tp_frac * MM_TO_IN
            snow_method = f"thermal_ptype_{slr_mode}"

        snow_method_last = snow_method

        precip_6h_in = tp_6h_mm * MM_TO_IN

        thickness_dam = (z500_m - z1000_m) / 10.0

        arrays_to_pack: Dict[str, np.ndarray] = {
            "precip_6h_in": np.round(precip_6h_in, 3).astype("<f4"),
            "snow_6h_in": np.round(snow_6h_in, 2).astype("<f4"),
            "t2m_c": np.round(t2m_c, 1).astype("<f4"),
            "tw2m_c": np.round(tw2m_c, 1).astype("<f4"),
            "tw_aloft_max_c": np.round(tw_aloft_max_c, 1).astype("<f4"),
            "thickness_dam": np.round(thickness_dam, 1).astype("<f4"),
            "ptype": ptype.astype(np.uint8),
            "ptype_mix": ptype_mix.astype(np.uint8),
        }

        if "msl" in step_fields:
            msl_hpa = pressure_to_hpa(step_fields["msl"][0], step_fields["msl"][1]["units"])
            arrays_to_pack["msl_hpa"] = np.round(msl_hpa, 1).astype("<f4")

        valid_dt = run_dt + dt.timedelta(hours=step_h)
        ny, nx = arrays_to_pack["t2m_c"].shape
        header = {
            "cycle_id": cycle_id,
            "init_time_utc": run_dt.isoformat(),
            "step_h": step_h,
            "valid_time_utc": valid_dt.isoformat(),
            "nx": int(nx),
            "ny": int(ny),
            "lats_desc": True,
            "snow_method": snow_method,
            "ptype_method": ptype_mode_last,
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
                        "flag" if k == "ptype_mix"
                        else ("code" if k == "ptype"
                              else ("dam" if k == "thickness_dam"
                                    else ("degC" if k in ("t2m_c", "tw2m_c", "tw_aloft_max_c")
                                          else ("hPa" if k == "msl_hpa" else "in"))))
                    ),
                }
                for k, v in arrays_to_pack.items()
            },
        }

        zip_name = f"f{step_h:03d}.bin.zip"
        zip_bytes = write_step_bin_zip(cycle_dir / zip_name, header, arrays_to_pack)
        total_zip_bytes += zip_bytes
        step_files[str(step_h)] = f"data/{cycle_id}/{zip_name}"

    assert lons_out is not None and lats_out is not None
    new_entry = {
        "id": cycle_id,
        "cycle": cycle_label,
        "init_time_utc": run_dt.isoformat(),
        "model": "aifs-single",
        "resolution": "0.25deg",
        "source_channel": channel,
        "schema_version": 6,
        "has_thickness_dam": True,
        "has_tw_contours": True,
        "has_msl": bool(has_msl),
        "has_native_sf": bool(has_native_sf),
        "has_d2m": bool(has_d2m),
        "has_t925": bool(has_t925),
        "has_t700": bool(has_t700),
        "has_q_aloft": bool(has_q_aloft),
        "has_w_aloft": bool(has_w_aloft),
        "ptype_method": ptype_mode_last,
        "snow_method": snow_method_last,
        "grid": {
            "nx": int(len(lons_out)),
            "ny": int(len(lats_out)),
            "lon_min": float(lons_out.min()),
            "lon_max": float(lons_out.max()),
            "lat_min": float(lats_out.min()),
            "lat_max": float(lats_out.max()),
            "dx": float(dx_out),
            "dy": float(dy_out),
            "lats_desc": True,
        },
        "steps": STEPS,
        "bytes_downloaded": int(client.total_bytes),
        "http_requests": int(client.total_requests),
        "zip_bundle_bytes": int(total_zip_bytes),
        "files": step_files,
    }

    manifest["cycles"] = [c for c in manifest.get("cycles", []) if c["id"] != cycle_id]
    manifest["cycles"].append(new_entry)
    manifest["updated_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    manifest = prune_old_cycles(manifest, data_dir, keep_per_cycle=args.keep_per_cycle)
    save_manifest(manifest_path, manifest)

    log.info(
        "Done! Cycle %s written (%d steps, ptype=%s, snow=%s, msl=%s, d2m=%s, sf=%s, q_aloft=%s, w_aloft=%s, %.2f MB zipped .bin).",
        cycle_id,
        len(STEPS),
        ptype_mode_last,
        snow_method_last,
        has_msl,
        has_d2m,
        has_native_sf,
        has_q_aloft,
        has_w_aloft,
        total_zip_bytes / (1024 * 1024),
    )


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fetch AIFS 00Z/12Z winter weather grids (schema v5: Birk-Bourgouin, DGZ/omega/Tw SLR, 1000-500 dam thickness).")
    p.add_argument("--docs-dir", default="docs", help="GitHub Pages docs directory.")
    p.add_argument("--cycle", choices=["auto", "00", "12"], default="auto", help="Run cycle.")
    p.add_argument("--date", default=None, help="Force UTC date YYYY-MM-DD (requires --cycle 00|12).")
    p.add_argument("--min-interval", type=float, default=0.35, help="Minimum seconds between HTTP requests.")
    p.add_argument("--max-retries", type=int, default=5, help="Max retries on 429/503/5xx.")
    p.add_argument("--keep-per-cycle", type=int, default=1, help="Keep newest N runs for each of 00Z and 12Z.")
    p.add_argument("--force", action="store_true", help="Re-fetch even if cycle_id is already in manifest.json.")
    p.add_argument("--dry-run", action="store_true", help="Probe availability without downloading GRIB messages.")
    return p.parse_args()


if __name__ == "__main__":
    run_pipeline(parse_args())
