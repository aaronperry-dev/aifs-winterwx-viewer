#!/usr/bin/env python3
"""
ECMWF AIFS Single 0.25-deg Winter Weather Pipeline
--------------------------------------------------
- Fetches 00Z and 12Z operational runs out to F+240h (6-hour steps: 6..240).
- Pulls ONLY required GRIB2 messages via HTTP Range requests using each step's
  JSON-lines .index sidecar file (1 range request per message; no multipart).
- Respects server rate limits: single keep-alive HTTP connection, strictly
  sequential requests, configurable inter-request delay, Retry-After support,
  exponential backoff with jitter, and mirror fallback (ECMWF -> AWS -> GCS).
- Dynamically inspects GRIB2 grid origin/scanning/units via ecCodes (handles
  180-deg dateline-first raw grids, m vs kg m-2 precip, Pa vs hPa MSLP, K vs C).
- Classifies 6-hour averaged precipitation type into 4 winter classes:
    0 = None / Dry / Trace
    1 = Rain
    2 = Snow
    3 = Sleet (Ice Pellets)
    4 = Freezing Rain
  using 2m temp, 850 hPa temp, 1000-500 hPa thickness, and (when published in
  the .index file) 925 hPa & 700 hPa temperatures for warm-nose detection.
- Stores ultra-compact 6-hourly little-endian binary grids inside fNNN.bin.zip:
    precip_6h_in (float32le, inches)
    snow_6h_in   (float32le, inches; AIFS native sf * SLR when available, else p-type * SLR)
    t2m_c        (float32le, deg C)
    msl_hpa      (float32le, hPa; optional if missing from index)
    ptype        (uint8, 0..4)
  The browser viewer computes 6-hour averaged rate (in/hr), 6/12/24-hour
  rolling totals, smoothed 4 hPa MSLP isobars, and H/L pressure centers on the fly.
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

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
DOMAIN = {
    "lon_min": -127.0,
    "lon_max": -64.0,
    "lat_min": 23.0,
    "lat_max": 53.0,
}  # CONUS + Southern Canada (~121 x 253 grid at 0.25 deg)

STEPS = list(range(6, 246, 6))  # 6, 12, ..., 240 (40 six-hourly intervals)

MIRRORS: List[Tuple[str, str]] = [
    ("ecmwf", "https://data.ecmwf.int/forecasts"),
    ("aws", "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com"),
    ("gcs", "https://storage.googleapis.com/ecmwf-open-data"),
]

# Required GRIB2 parameters per 0.25-deg step file
REQUIRED_SPECS = [
    {"key": "tp",    "levtype": "sfc", "param": "tp", "levelist": None},
    {"key": "t2m",   "levtype": "sfc", "param": "2t", "levelist": None},
    {"key": "t850",  "levtype": "pl",  "param": "t",  "levelist": "850"},
    {"key": "z1000", "levtype": "pl",  "param": "z",  "levelist": "1000"},
    {"key": "z500",  "levtype": "pl",  "param": "z",  "levelist": "500"},
]

# Optional parameters probed from .index (zero crash if unavailable)
OPTIONAL_SPECS = [
    {"key": "msl",  "levtype": "sfc", "param": "msl", "levelist": None},
    {"key": "t925", "levtype": "pl",  "param": "t",   "levelist": "925"},
    {"key": "t700", "levtype": "pl",  "param": "t",   "levelist": "700"},
    {"key": "sf",   "levtype": "sfc", "param": "sf",  "levelist": None},
]

# Snow-equivalent fraction for sleet when falling back to thermal p-type totals
SLEET_SNOW_FRACTION = 0.25
GRAVITY = 9.80665
MM_TO_IN = 0.03937007874015748

# Precip type code table (shared contract with docs/index.html)
# 0 = Dry/Trace, 1 = Rain, 2 = Snow, 3 = Sleet (Ice Pellets), 4 = Freezing Rain
PTYPE_DRY = 0
PTYPE_RAIN = 1
PTYPE_SNOW = 2
PTYPE_SLEET = 3
PTYPE_FRZR = 4

# Minimum 6-hour liquid accumulation (mm) to classify precip type (~0.004 in/hr * 6h)
WET_6H_THRESHOLD_MM = 0.6  # 0.1 mm/hr = 0.0039 in/hr -> 0.6 mm/6h (keeps light snow visible)

USER_AGENT = (
    "aifs-winterwx-viewer/2.0 "
    "(+https://aaronperry-dev.github.io/aifs-winterwx-viewer/; polite sequential byte-range client)"
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S UTC",
)
log = logging.getLogger("aifs-pipeline")


# ---------------------------------------------------------------------------
# Rate-Limited HTTP Client
# ---------------------------------------------------------------------------
class RateLimitedSession:
    """Single-connection sequential HTTP client with backoff & Retry-After."""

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


# ---------------------------------------------------------------------------
# ECMWF Open Data Path & Index Helpers
# ---------------------------------------------------------------------------
def build_step_urls(base_url: str, run_dt: dt.datetime, step_h: int) -> Tuple[str, str]:
    ymd = run_dt.strftime("%Y%m%d")
    hh = run_dt.strftime("%H")
    prefix = f"{base_url}/{ymd}/{hh}z/aifs-single/0p25/oper"
    stem = f"{ymd}{hh}0000-{step_h}h-oper-fc"
    return f"{prefix}/{stem}.index", f"{prefix}/{stem}.grib2"


def parse_index_jsonl(text: str) -> List[dict]:
    records = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        records.append(json.loads(line))
    return records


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
    """Generate candidate 00Z/12Z run datetimes from newest to oldest."""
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
    """Probe the final forecast step's .index file to confirm a full cycle is ready."""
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
            if resp is not None and resp.status_code == 200 and len(resp.text.strip()) > 0:
                log.info("Found complete run %s on %s", run_dt.strftime("%Y-%m-%d %HZ"), channel)
                return run_dt, channel, base_url
    raise RuntimeError("No complete AIFS Single 00Z/12Z cycle (through F+240h) found on any mirror.")


def fetch_byte_range(
    client: RateLimitedSession,
    grib_url: str,
    offset: int,
    length: int,
) -> bytes:
    """Issue a single HTTP Range request (multipart ranges avoided for mirror safety)."""
    if offset < 0 or length <= 0:
        raise ValueError(f"Invalid byte range offset={offset}, length={length} for {grib_url}")
    end_byte = offset + length - 1
    headers = {"Range": f"bytes={offset}-{end_byte}"}
    resp = client.get(grib_url, headers=headers)
    if resp is None:
        raise RuntimeError(f"Empty response for range {offset}-{end_byte} of {grib_url}")
    if resp.status_code != 206:
        raise RuntimeError(
            f"Server did not honor Range request (HTTP {resp.status_code}) for {grib_url}"
        )
    if len(resp.content) != length:
        raise RuntimeError(
            f"Short read on {grib_url}: expected {length} bytes, got {len(resp.content)}"
        )
    return resp.content


# ---------------------------------------------------------------------------
# GRIB2 Decoding & Unit Normalization (ecCodes in-memory)
# ---------------------------------------------------------------------------
_GRID_GEOM_CACHE: Dict[tuple, tuple] = {}


def decode_grib2_message(
    raw_bytes: bytes, domain: dict
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, dict]:
    """
    Decode one standalone GRIB2 message from bytes, normalize longitudes to
    [-180, 180) ascending and latitudes to descending (N -> S), then subset
    to `domain`. Returns (grid_2d, lons_1d, lats_1d, metadata).
    """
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

    geom_key = (
        ni, nj,
        round(lat0, 6), round(lon0, 6),
        round(di, 6), round(dj, 6),
        i_neg, j_pos,
        domain["lon_min"], domain["lon_max"],
        domain["lat_min"], domain["lat_max"],
    )
    geom = _GRID_GEOM_CACHE.get(geom_key)
    if geom is None:
        lons_raw = lon0 + (-di if i_neg else di) * np.arange(ni, dtype=np.float64)
        lons_norm = ((lons_raw + 180.0) % 360.0) - 180.0
        lon_order = np.argsort(lons_norm)
        lons_asc = lons_norm[lon_order]

        lats_raw = lat0 + (dj if j_pos else -dj) * np.arange(nj, dtype=np.float64)
        lats_desc = lats_raw[::-1] if j_pos else lats_raw

        lat_mask = (lats_desc <= domain["lat_max"]) & (lats_desc >= domain["lat_min"])
        lon_mask = (lons_asc >= domain["lon_min"]) & (lons_asc <= domain["lon_max"])

        sub_lats = lats_desc[lat_mask]
        sub_lons = lons_asc[lon_mask]
        geom = (lon_order, j_pos, lat_mask, lon_mask, sub_lons, sub_lats)
        _GRID_GEOM_CACHE[geom_key] = geom

    lon_order, j_pos_flag, lat_mask, lon_mask, sub_lons, sub_lats = geom
    grid = grid[:, lon_order]
    if j_pos_flag:
        grid = grid[::-1, :]
    sub_grid = grid[np.ix_(lat_mask, lon_mask)]

    meta = {
        "short_name": short_name,
        "units": units,
        "step_type": step_type,
        "start_step": start_step,
        "end_step": end_step,
        "dx": float(abs(di)),
        "dy": float(abs(dj)),
    }
    return sub_grid, sub_lons, sub_lats, meta


def precip_to_mm(arr: np.ndarray, units: str) -> np.ndarray:
    """Convert water equivalent units safely to millimeters (kg m-2)."""
    u = units.strip().lower()
    clean = np.nan_to_num(arr, nan=0.0)
    if "kg" in u:
        return clean
    if u in ("m", "m of water equivalent") or (u.startswith("m") and "mm" not in u):
        return clean * 1000.0
    return clean


def temp_to_c(arr: np.ndarray, units: str) -> np.ndarray:
    """Convert temperature safely to degrees Celsius."""
    u = units.strip().lower()
    if u in ("k", "kelvin") or (u == "" and float(np.nanmean(arr)) > 100.0):
        return arr - 273.15
    return arr


def pressure_to_hpa(arr: np.ndarray, units: str) -> np.ndarray:
    """Convert MSL pressure safely to hectopascals (hPa / mb)."""
    u = units.strip().lower()
    if u in ("pa", "pascal") or (u not in ("hpa", "mb") and float(np.nanmean(arr)) > 2000.0):
        return arr / 100.0
    return arr


# ---------------------------------------------------------------------------
# Meteorological Computations (4-Class Winter P-Type & Variable SLR)
# ---------------------------------------------------------------------------
def compute_slr(t2m_c: np.ndarray) -> np.ndarray:
    """Smooth piecewise-linear Snow-to-Liquid Ratio ramp based on 2m temp (C)."""
    xp = np.array([-18.0, -12.0, -6.0, -1.0, 2.0], dtype=np.float64)
    fp = np.array([20.0,  16.0,  12.0,  9.0, 6.0], dtype=np.float64)
    return np.interp(t2m_c, xp, fp)


def classify_ptype_4class(
    tp_6h_mm: np.ndarray,
    t2m_c: np.ndarray,
    t850_c: np.ndarray,
    thickness_m: np.ndarray,
    t925_c: Optional[np.ndarray] = None,
    t700_c: Optional[np.ndarray] = None,
) -> np.ndarray:
    """
    Classify 6-hour averaged precipitation type into 4 winter classes:
      0 = None / Dry / Trace (< WET_6H_THRESHOLD_MM)
      1 = Rain
      2 = Snow
      3 = Sleet (Ice Pellets)
      4 = Freezing Rain

    Uses 2m temperature, 850 hPa temperature, 1000-500 hPa thickness, and
    optional 925 hPa / 700 hPa temperatures to identify elevated warm noses
    above a sub-freezing surface layer.
    """
    ptype = np.full(tp_6h_mm.shape, PTYPE_DRY, dtype=np.uint8)
    wet = tp_6h_mm >= WET_6H_THRESHOLD_MM
    if not np.any(wet):
        return ptype

    t925 = t925_c if t925_c is not None else 0.5 * (t2m_c + t850_c)
    t700 = t700_c if t700_c is not None else (t850_c - 6.0)
    warm_nose_c = np.maximum(np.maximum(t925, t850_c), t700)

    # Default wet classification is Rain (1)
    ptype[wet] = PTYPE_RAIN

    # Pure / wet Snow: sub-freezing aloft with cold or marginal surface layer
    is_snow = (
        (t2m_c <= 1.4)
        & (warm_nose_c <= 0.5)
        & (t850_c <= 0.0)
        & (thickness_m <= 5400.0)
    )

    # Elevated warm nose over a sub-freezing surface layer -> Sleet vs Freezing Rain
    has_warm_nose_over_cold_sfc = (t2m_c <= 0.2) & (warm_nose_c > 0.5)
    # Freezing rain favored when warm nose fully melts hydrometeors and surface cold layer is shallow
    is_frzr = has_warm_nose_over_cold_sfc & (
        ((t850_c >= 2.2) | (t700 >= 2.0) | (thickness_m >= 5460.0))
        & (t2m_c > -3.0)
        & (t925 > -1.2)
    )
    # Sleet favored when warm nose is weaker OR deep/cold low-level wedge refreezes droplets
    is_sleet = (has_warm_nose_over_cold_sfc & ~is_frzr) | (
        (t2m_c > 0.2)
        & (t2m_c <= 1.8)
        & (t850_c <= 0.0)
        & (thickness_m <= 5420.0)
        & ~is_snow
    )

    # Marginal cold-surface rain/snow boundary (t_sfc ~1.4..2.0 with cold column)
    is_sleet = is_sleet | (
        (t2m_c <= 0.5)
        & (thickness_m > 5400.0)
        & (thickness_m <= 5440.0)
        & ~is_frzr
        & ~is_snow
    )

    ptype[wet & is_snow] = PTYPE_SNOW
    ptype[wet & is_sleet] = PTYPE_SLEET
    ptype[wet & is_frzr] = PTYPE_FRZR
    return ptype


# ---------------------------------------------------------------------------
# Zipped Binary Grid Writer
# ---------------------------------------------------------------------------
def write_step_bin_zip(
    zip_path: Path,
    header: dict,
    arrays: Dict[str, np.ndarray],
) -> int:
    """Write float32le/uint8 .bin arrays + header.json into a .bin.zip atomically."""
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
                zf.writestr(
                    f"{name}.bin",
                    np.asarray(arr, dtype="<f4").tobytes(order="C"),
                )
    tmp_path.replace(zip_path)
    return zip_path.stat().st_size


# ---------------------------------------------------------------------------
# Manifest Management & Retention Pruning
# ---------------------------------------------------------------------------
def load_manifest(manifest_path: Path) -> dict:
    if manifest_path.exists():
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    return {"updated_utc": None, "cycles": []}


def save_manifest(manifest_path: Path, manifest: dict) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = manifest_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(manifest_path)


def prune_old_cycles(
    manifest: dict, data_dir: Path, keep_per_cycle: int = 1
) -> dict:
    """Retain only the newest `keep_per_cycle` runs for each of 00Z and 12Z."""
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


# ---------------------------------------------------------------------------
# Main Pipeline Execution
# ---------------------------------------------------------------------------
def run_pipeline(args: argparse.Namespace) -> None:
    if args.date and args.cycle == "auto":
        raise SystemExit("Error: --date requires --cycle 00 or --cycle 12.")

    docs_dir = Path(args.docs_dir)
    data_dir = docs_dir / "data"
    manifest_path = data_dir / "manifest.json"
    manifest = load_manifest(manifest_path)

    client = RateLimitedSession(
        min_interval_s=args.min_interval,
        max_retries=args.max_retries,
    )

    now_utc = dt.datetime.now(dt.timezone.utc)
    forced_cycle = None if args.cycle == "auto" else int(args.cycle)

    run_dt, channel, base_url = discover_latest_available_run(
        client,
        now_utc=now_utc,
        forced_cycle=forced_cycle,
        forced_date=args.date,
        final_step=max(STEPS),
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

    lons_out: Optional[np.ndarray] = None
    lats_out: Optional[np.ndarray] = None
    dx_out = 0.25
    dy_out = 0.25
    has_msl = False
    has_native_sf = False
    has_t925 = False
    has_t700 = False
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

        # Strictly required parameters
        for spec in REQUIRED_SPECS:
            rec = find_index_record(records, spec)
            if rec is None:
                raise RuntimeError(
                    f"Required parameter {spec} not found in index for step F+{step_h:03d}h"
                )
            raw_msg = fetch_byte_range(
                client, grib_url, int(rec["_offset"]), int(rec["_length"])
            )
            arr, lons_sub, lats_sub, meta = decode_grib2_message(raw_msg, DOMAIN)
            step_fields[spec["key"]] = (arr, meta)
            if lons_out is None:
                lons_out = lons_sub
                lats_out = lats_sub
                dx_out = meta["dx"]
                dy_out = meta["dy"]

        # Optional parameters (msl, t925, t700, sf)
        for spec in OPTIONAL_SPECS:
            rec = find_index_record(records, spec)
            if rec is not None:
                raw_msg = fetch_byte_range(
                    client, grib_url, int(rec["_offset"]), int(rec["_length"])
                )
                arr, _, _, meta = decode_grib2_message(raw_msg, DOMAIN)
                step_fields[spec["key"]] = (arr, meta)
                if spec["key"] == "msl":
                    has_msl = True
                elif spec["key"] == "sf":
                    has_native_sf = True
                elif spec["key"] == "t925":
                    has_t925 = True
                elif spec["key"] == "t700":
                    has_t700 = True

        # Total precipitation 6-hour increment (mm)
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
        t850_c = temp_to_c(step_fields["t850"][0], step_fields["t850"][1]["units"])
        t925_c = temp_to_c(step_fields["t925"][0], step_fields["t925"][1]["units"]) if "t925" in step_fields else None
        t700_c = temp_to_c(step_fields["t700"][0], step_fields["t700"][1]["units"]) if "t700" in step_fields else None
        z1000_m = step_fields["z1000"][0] / GRAVITY
        z500_m = step_fields["z500"][0] / GRAVITY
        thickness_m = z500_m - z1000_m

        slr = compute_slr(t2m_c)
        ptype = classify_ptype_4class(tp_6h_mm, t2m_c, t850_c, thickness_m, t925_c=t925_c, t700_c=t700_c)

        # Unified 6-hour snowfall (inches): native AIFS sf * SLR if available, else p-type SWE * SLR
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
            snow_6h_in = sf_6h_mm * slr * MM_TO_IN
            snow_method = "aifs_sf_slr"
        else:
            swe_6h_mm = np.where(
                ptype == PTYPE_SNOW,
                tp_6h_mm,
                np.where(ptype == PTYPE_SLEET, tp_6h_mm * SLEET_SNOW_FRACTION, 0.0),
            )
            snow_6h_in = swe_6h_mm * slr * MM_TO_IN
            snow_method = "thermal_ptype_slr"

        precip_6h_in = tp_6h_mm * MM_TO_IN

        arrays_to_pack: Dict[str, np.ndarray] = {
            "precip_6h_in": np.round(precip_6h_in, 3).astype("<f4"),
            "snow_6h_in": np.round(snow_6h_in, 2).astype("<f4"),
            "t2m_c": np.round(t2m_c, 1).astype("<f4"),
            "ptype": ptype.astype(np.uint8),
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
        "schema_version": 2,
        "has_msl": bool(has_msl),
        "has_native_sf": bool(has_native_sf),
        "has_t925": bool(has_t925),
        "has_t700": bool(has_t700),
        "snow_method": "aifs_sf_slr" if has_native_sf else "thermal_ptype_slr",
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
        "Done! Cycle %s written (%d steps, msl=%s, sf=%s, t925=%s, t700=%s, %.2f MB zipped .bin, %.2f MB downloaded across %d reqs).",
        cycle_id,
        len(STEPS),
        has_msl,
        has_native_sf,
        has_t925,
        has_t700,
        total_zip_bytes / (1024 * 1024),
        client.total_bytes / (1024 * 1024),
        client.total_requests,
    )


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fetch AIFS 00Z/12Z winter weather grids via byte-range.")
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
