#!/usr/bin/env python3
"""Fetch ECMWF AIFS Single and publish terrain-aware six-hour winter grids.

Polite sequential HTTP range reads (one mirror per step, coalesced messages),
modified-Bourgouin precipitation type, native-snowfall x DGZ-SLR snowfall,
and synoptic overlays. Published fields are in display units (in, deg F, ft,
mb, dam) so the viewer never converts units. Only the newest complete 00Z/12Z
cycle is kept; a viewer-only deployment never regenerates a forecast.
"""
from __future__ import annotations
import argparse
import datetime as dt
import hashlib
import json
import logging
import random
import re
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import numpy as np
try:
    import requests
    from requests.adapters import HTTPAdapter
except ImportError:
    requests = None
from winter_physics import (G, WET_MM, M_TO_FT, MM_TO_IN, c_to_f, profile_diagnostics,
                           bourgouin_probabilities, classify, snow_fraction, slr, melt_efficiency)

DOMAIN = {"lon_min": -127., "lon_max": -64., "lat_min": 23., "lat_max": 53.}
STEPS = list(range(6, 246, 6))
LEVELS = (1000,925,850,700,600,500,400,300,250,200)
OMEGA_LEVELS = (925,850,700,600,500,400)
SCHEMA_VERSION = 8
# Exact generation-source provenance. A cached cycle is reused only when it was
# built with the current SCHEMA_VERSION (physics/field changes bump it); an
# infrastructure-only edit that changes this hash does not force a re-ingest.
ALGORITHM_VERSION = "birk2021-terrain-2+" + hashlib.sha256(
    Path(__file__).read_bytes() + Path(__file__).with_name("winter_physics.py").read_bytes()
).hexdigest()[:12]
# Field name -> (units, dtype, NaN allowed). Single source of truth for the
# writer, validator and README. Everything is in display (US) units.
FIELDS = {
    "precip_6h_in": ("in", "float32le", False),
    "swe_6h_in": ("in", "float32le", False),
    "snow_6h_in": ("in", "float32le", False),
    "slr": ("ratio", "float32le", False),
    "t2m_f": ("degF", "float32le", False),
    "tw2m_f": ("degF", "float32le", False),
    "tw_aloft_max_f": ("degF", "float32le", True),
    "wbz_ft_agl": ("ft", "float32le", True),
    "thickness_dam": ("dam", "float32le", False),
    "msl_mb": ("mb", "float32le", False),
    "ptype": ("code", "uint8", False),
    "ptype_mix": ("flag", "uint8", False),
    "ptype_rain_prob": ("percent", "uint8", False),
    "ptype_snow_prob": ("percent", "uint8", False),
    "ptype_sleet_prob": ("percent", "uint8", False),
    "ptype_frzr_prob": ("percent", "uint8", False),
}
OPTIONAL_FIELDS = {"msl_mb"}
PTYPE_METHOD = "birk2021_terrain_sfphase"
# Which model this run ingests (set by --model). Both write the same schema-8 frames to their own folder:
# AIFS -> docs/data, AIGFS -> docs/aigfs/data.
MODEL = "aifs"
MODEL_NAMES = {"aifs": "aifs-single", "aigfs": "aigfs"}
MIRRORS = [
    ("ecmwf", "https://data.ecmwf.int/forecasts"),
    ("aws", "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com"),
    ("gcs", "https://storage.googleapis.com/ecmwf-open-data"),
]
USER_AGENT = "aigfs-aifs-winterwx-viewer/3.0 (+https://aaronperry-dev.github.io/aigfs-aifs-winterwx-viewer/; polite sequential range client)"
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("aifs-pipeline")

def spec(key,param,level=None):
    return {"key":key,"levtype":"sfc" if level is None else "pl","param":param,
            "levelist":None if level is None else str(level)}

INSTANT_SPECS = [spec("t2m","2t"),spec("d2m","2d"),spec("zs","z"),spec("sp","sp")]
for p in LEVELS:
    INSTANT_SPECS += [spec(f"t{p}","t",p),spec(f"z{p}","z",p),spec(f"q{p}","q",p)]
OPTIONAL_SPECS=[spec("msl","msl")] + [spec(f"w{p}","w",p) for p in OMEGA_LEVELS]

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
            from email.utils import parsedate_to_datetime
            try:
                return max(0., (parsedate_to_datetime(header_val) - dt.datetime.now(dt.timezone.utc)).total_seconds())
            except (ValueError, TypeError):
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


def candidate_runs(now_utc: dt.datetime, lookback_runs: int = 6) -> List[dt.datetime]:
    """00Z/12Z candidates, newest first. No historical-cycle override."""
    latest = now_utc.astimezone(dt.timezone.utc)
    latest = latest.replace(hour=12 if latest.hour >= 12 else 0, minute=0, second=0, microsecond=0)
    return [latest - dt.timedelta(hours=12*i) for i in range(lookback_runs)]


def discover_latest_available_run(
    client: RateLimitedSession,
    now_utc: dt.datetime,
    newer_than: Optional[dt.datetime] = None,
    final_step: int = 240,
) -> Optional[Tuple[dt.datetime, str, str]]:
    """Probe only candidates newer than the last validated cache, if any.

    No GRIB downloads for discovery. None means no newer cycle is available;
    with no usable cache a complete forecast must be discovered or we fail.
    """
    runs = [run for run in candidate_runs(now_utc) if newer_than is None or run > newer_than]
    if not runs:
        return None
    if MODEL == "aigfs":
        import aigfs_source as A
        for run_dt in runs:
            for kind in ("sfc", "pres"):
                resp = client.get(A.urls(run_dt, final_step, kind)[0], allow_404=True)
                if resp is None or resp.status_code != 200 or not resp.text.strip():
                    break
            else:
                log.info("Found newest complete AIGFS run %s", run_dt.strftime("%Y-%m-%d %HZ"))
                return run_dt, A.CHANNEL, A.BASE
        if newer_than is not None:
            return None
        raise RuntimeError("No complete AIGFS cycle (through F+240h) on NOMADS.")
    received_response = False
    for run_dt in runs:
        for channel, base_url in MIRRORS:
            idx_url, _ = build_step_urls(base_url, run_dt, final_step)
            log.info("Probing cycle %s step +%dh on %s...", run_dt.strftime("%Y-%m-%d %HZ"), final_step, channel)
            try:
                resp = client.get(idx_url, allow_404=True)
            except RuntimeError as exc:
                log.warning("Mirror %s error while probing: %s", channel, exc)
                continue
            received_response = True  # includes a definitive 404
            if resp is not None and resp.status_code == 200 and resp.text.strip():
                log.info("Found newest available run %s on %s", run_dt.strftime("%Y-%m-%d %HZ"), channel)
                return run_dt, channel, base_url
    if newer_than is not None and received_response:
        return None
    raise RuntimeError("No complete newer AIFS Single cycle (through F+240h) reachable on any mirror.")


def fetch_byte_range(
    client: RateLimitedSession,
    grib_url: str,
    offset: int,
    length: int,
) -> bytes:
    if offset < 0 or length <= 0:
        raise ValueError(f"Invalid byte range offset={offset}, length={length} for {grib_url}")
    end_byte = offset + length - 1
    resp = client.get(grib_url, headers={"Range": f"bytes={offset}-{end_byte}", "Accept-Encoding": "identity"})
    if (resp is None or resp.status_code != 206 or len(resp.content) != length
            or not resp.headers.get("Content-Range", "").startswith(f"bytes {offset}-{end_byte}/")):
        raise RuntimeError(f"Range read failed for {grib_url} ({offset}-{end_byte})")
    return resp.content



def coalesce_records(selected, max_gap=640*1024, max_range=12*1024*1024):
    """Yield (offset,length, [(spec,record),...]); no multipart requests."""
    groups=[]
    for sp, rec in sorted(selected,key=lambda pair:int(pair[1]["_offset"])):
        off,n=int(rec["_offset"]),int(rec["_length"])
        if off<0 or n<=0: raise ValueError("Invalid message range")
        end=off+n
        if groups:
            start,stop,items=groups[-1]
            if off<stop: raise ValueError("Overlapping message indexes")
            if off-stop<=max_gap and end-start<=max_range:
                groups[-1]=(start,end,items+[(sp,rec)])
                continue
        groups.append((off,end,[(sp,rec)]))
    return [(start,stop-start,items) for start,stop,items in groups]


def decode_grib2_message(raw_bytes,domain):
    import eccodes
    gid=eccodes.codes_new_from_message(raw_bytes)
    try:
        def get(k): return eccodes.codes_get(gid,k)
        if get("gridType")!="regular_ll":
            raise ValueError(f"Unsupported grid: {get('gridType')}")
        ni,nj=int(get("Ni")),int(get("Nj"))
        if int(get("jPointsAreConsecutive")) or int(get("alternativeRowScanning")):
            raise ValueError("Unsupported GRIB scanning order; refusing to misalign fields")
        lons=(float(get("longitudeOfFirstGridPointInDegrees"))+
              (-1 if int(get("iScansNegatively")) else 1)*float(get("iDirectionIncrementInDegrees"))*np.arange(ni))
        lats=(float(get("latitudeOfFirstGridPointInDegrees"))+
              (1 if int(get("jScansPositively")) else -1)*float(get("jDirectionIncrementInDegrees"))*np.arange(nj))
        values=np.asarray(eccodes.codes_get_values(gid),dtype=float).reshape(nj,ni)
        if int(get("bitmapPresent")): values=np.where(values==float(get("missingValue")),np.nan,values)
        units=str(get("units"))
        meta={"units":units,"short_name":str(get("shortName")),"step_type":str(get("stepType")),
              "start_step":int(get("startStep")),"end_step":int(get("endStep")),
              "date":int(get("dataDate")),"time":int(get("dataTime")),
              "dx":abs(float(get("iDirectionIncrementInDegrees"))),
              "dy":abs(float(get("jDirectionIncrementInDegrees")))}
    finally:
        eccodes.codes_release(gid)
    lons=(lons+180)%360-180
    xi=np.argsort(lons); yi=np.argsort(lats)[::-1]
    xi=xi[(lons[xi]>=domain["lon_min"])&(lons[xi]<=domain["lon_max"])]
    yi=yi[(lats[yi]>=domain["lat_min"])&(lats[yi]<=domain["lat_max"])]
    out=values[np.ix_(yi,xi)]
    if not out.size or not np.isfinite(out).all():
        raise ValueError("Missing/nonfinite GRIB values; refusing to publish as dry/cold")
    return out,lons[xi],lats[yi],meta


def read_step(client,run_dt,step,preferred,grid=None):
    """Fail over whole step (index and byte ranges always from same mirror)."""
    import eccodes
    required=[s for s in INSTANT_SPECS if step==0 or s["key"]!="zs"]+([spec("tp","tp")] if step else [])
    opts=OPTIONAL_SPECS+([spec("sf","sf")] if step else [])
    errors=[]
    for channel,base in sorted(MIRRORS,key=lambda m:m[0]!=preferred):
        try:
            idx_url,url=build_step_urls(base,run_dt,step)
            response=client.get(idx_url,allow_404=True)
            if response is None: raise RuntimeError("Index unavailable")
            records=parse_index_jsonl(response.text)
            selected=[]
            for sp in required+opts:
                rec=find_index_record(records,sp)
                if rec is None:
                    if sp in required: raise ValueError(f"Missing required {sp['key']}")
                    continue
                selected.append((sp,rec))
            fields={}; local_grid=grid
            for off,length,items in coalesce_records(selected):
                block=fetch_byte_range(client,url,off,length)
                for sp,rec in items:
                    a=int(rec["_offset"])-off
                    raw=block[a:a+int(rec["_length"])]
                    if raw[:4]!=b"GRIB" or raw[-4:]!=b"7777":
                        raise ValueError("Range does not contain complete GRIB message")
                    arr,lon,lat,meta=decode_grib2_message(raw,DOMAIN)
                    if (meta["end_step"]!=step or meta["date"]!=int(run_dt.strftime("%Y%m%d"))
                            or meta["time"]!=int(run_dt.strftime("%H%M"))):
                        raise ValueError(f"Unexpected GRIB reference/valid time for {sp['key']}")
                    if sp["key"] not in ("tp","sf") and meta["step_type"]!="instant":
                        raise ValueError(f"Not instantaneous: {sp['key']}")
                    if local_grid is None: local_grid=(lon,lat,meta["dx"],meta["dy"])
                    if not (np.array_equal(lon,local_grid[0]) and np.array_equal(lat,local_grid[1])
                            and meta["dx"]==local_grid[2] and meta["dy"]==local_grid[3]):
                        raise ValueError("Grid coordinates differ from run's common grid")
                    fields[sp["key"]]=(arr,meta)
            return fields,local_grid,channel
        except (RuntimeError,ValueError,KeyError,OSError,eccodes.CodesInternalError) as exc:
            errors.append(f"{channel}: {exc}")
            log.warning("F+%03d %s failed, trying another mirror: %s",step,channel,exc)
    raise RuntimeError(f"F+{step:03d} failed on all mirrors: {'; '.join(errors)}")


def read_step_aigfs(client,run_dt,step,preferred=None,grid=None):
    """One AIGFS step from NOMADS: both .idx files, coalesced byte ranges, same checks as AIFS."""
    import aigfs_source as A
    fields={}; local_grid=grid
    by_kind={}
    for key,kind,var,level,fcst in A.wanted(step,LEVELS,OMEGA_LEVELS):
        by_kind.setdefault(kind,[]).append((key,var,level,fcst))
    for kind,items in by_kind.items():
        idx_url,url=A.urls(run_dt,step,kind)
        resp=client.get(idx_url,allow_404=True)
        if resp is None or resp.status_code!=200: raise RuntimeError(f"AIGFS index unavailable: {idx_url}")
        rows=A.parse_idx(resp.text); selected=[]
        for key,var,level,fcst in items:
            rec=next((r for r in rows if r["var"]==var and r["level"]==level and (fcst is None or r["fcst"]==fcst)),None)
            if rec is None:
                if key.startswith("w") or key=="msl": continue
                raise ValueError(f"AIGFS F+{step:03d} missing {key}")
            if rec["_length"] is None: rec["_length"]=A.file_size(client,url)-rec["_offset"]
            selected.append(({"key":key},rec))
        for off,length,group in coalesce_records(selected):
            block=fetch_byte_range(client,url,off,length)
            for sp,rec in group:
                a=rec["_offset"]-off; raw=block[a:a+rec["_length"]]
                if raw[:4]!=b"GRIB" or raw[-4:]!=b"7777": raise ValueError("Range does not contain complete GRIB message")
                arr,lon,lat,meta=decode_grib2_message(raw,DOMAIN)
                if (meta["end_step"]!=step or meta["date"]!=int(run_dt.strftime("%Y%m%d"))
                        or meta["time"]!=int(run_dt.strftime("%H%M"))):
                    raise ValueError(f"Unexpected GRIB reference/valid time for {sp['key']}")
                if local_grid is None: local_grid=(lon,lat,meta["dx"],meta["dy"])
                if not (np.array_equal(lon,local_grid[0]) and np.array_equal(lat,local_grid[1])):
                    raise ValueError("Grid coordinates differ from run's common grid")
                fields[sp["key"]]=(arr,meta)
    fields["zs"]=A.terrain(fields["t2m"][0].shape)
    return fields,local_grid,A.CHANNEL


def convert(field,kind):
    a,m=field
    u=m["units"].lower().strip()
    if not np.isfinite(a).all(): raise ValueError(f"Nonfinite {kind}")
    if kind=="precip":
        if u in ("kg m**-2","kg m-2","kg/m^2","mm"): return a
        if u in ("m","m of water equivalent"): return a*1000
    if kind=="temp":
        if u in ("k","kelvin"): return a-273.15
        if u in ("degc","c","celsius"): return a
    if kind=="pressure":
        if u=="pa": return a/100
        if u in ("hpa","mb"): return a
    if kind=="geopotential":
        if u in ("m**2 s**-2","m2 s-2","m^2 s^-2"): return a/G
        if u in ("m","gpm"): return a
    if kind=="humidity":
        if u in ("kg kg**-1","kg kg-1","kg/kg","1"):
            if np.min(a)<-1e-5 or np.max(a)>.1: raise ValueError("Invalid specific humidity")
            return np.maximum(a,0)
        if u in ("g kg**-1","g/kg"): return np.maximum(a,0)/1000
    if kind=="omega":
        if u in ("pa s**-1","pa s-1","pa/s"): return a
        if u in ("hpa s**-1","hpa/s"): return a*100
    raise ValueError(f"Unsupported units {m['units']!r} for {kind}")


class Accumulation:
    """Validate consecutive six-hour inputs, supporting cumulative or interval GRIB."""
    def __init__(self,name):
        self.name=name
        self.prev=None; self.total=None; self.step=0
    def increment(self,field,step):
        a=convert(field,"precip"); m=field[1]
        if step!=self.step+6 or m["end_step"]!=step or m["step_type"]!="accum":
            raise ValueError(f"{self.name}: invalid interval at F+{step}")
        start=m["start_step"]
        if start==0:
            out=a if self.total is None else a-self.total
            cumulative=a
        elif start==step-6:
            out=a
            cumulative=a if self.total is None else self.total+a
        else:
            raise ValueError(f"{self.name}: unsupported accumulation F+{start}–{step}")
        # Permit tiny GRIB packing noise but reject significant resets.
        if np.min(out)<-0.25:
            raise ValueError(f"{self.name}: accumulation decreased by {np.min(out):.3f} mm")
        if np.any(out<0): log.warning("%s F+%d: %d tiny negative increments clipped",self.name,step,np.count_nonzero(out<0))
        self.total=cumulative; self.step=step
        return np.maximum(out,0)


def derived_surface(t2,zs,msl,q):
    """Surface pressure from MSLP (hypsometric, mean-layer T with a 6.5 K/km lapse rate) and 2-m dewpoint from
    the specific humidity at that pressure (ln-p interpolation between the bracketing levels), capped at 2-m T.
    Used for models without 2-m dewpoint / surface pressure (AIGFS)."""
    tm=t2+T0K+0.0065*zs/2
    sp=msl*np.exp(-G*zs/(287.05*tm))
    levels=sorted(q)
    qs=np.array(q[levels[-1]],dtype=float)
    for a,b in zip(levels,levels[1:]):
        inside=(sp>=a)&(sp<=b)
        w=(np.log(np.clip(sp,a,b))-np.log(a))/(np.log(b)-np.log(a))
        qs=np.where(inside,q[a]+w*(q[b]-q[a]),qs)
    e=np.maximum(qs*sp/(0.62198+0.37802*qs),1e-3)
    ln=np.log(e/6.1094)
    td=243.04*ln/(17.625-ln)
    return sp,np.minimum(td,t2)


T0K=273.15


def diagnose(fields):
    t2=convert(fields["t2m"],"temp"); zs=convert(fields["zs"],"geopotential")
    t={p:convert(fields[f"t{p}"],"temp") for p in LEVELS}
    z={p:convert(fields[f"z{p}"],"geopotential") for p in LEVELS}
    q={p:convert(fields[f"q{p}"],"humidity") for p in LEVELS}
    if "sp" in fields and "d2m" in fields:
        sp=convert(fields["sp"],"pressure"); td=convert(fields["d2m"],"temp")
    else:
        sp,td=derived_surface(t2,zs,convert(fields["msl"],"pressure"),q)
    if np.any((sp<300)|(sp>1100)): raise ValueError("Unphysical surface pressure")
    w={p:convert(fields[f"w{p}"],"omega") for p in OMEGA_LEVELS if f"w{p}" in fields}
    me,re,eme,ice,tw,peak,wbz=profile_diagnostics(t2,td,zs,sp,t,z,q)
    ratio,method=slr(t2,tw,sp,t,q,w)
    out={"me":me,"re":re,"eme":eme,"ice":ice,"t2m":t2,"tw":tw,"peak":peak,"wbz":wbz,
         "thickness":(z[500]-z[1000])/10,"slr":ratio,"method":method,"has_omega":len(w)>=3}
    if "msl" in fields: out["msl"]=convert(fields["msl"],"pressure")
    return out


def endpoint_probs(d,liquid_share=None):
    return bourgouin_probabilities(d["me"],d["re"],d["eme"],d["ice"],d["tw"],
                                   liquid_share=liquid_share,return_raw=True)


def interval_products(prev,d,prev_probs,tp,sf):
    """All published arrays for one 6-hour interval ending at d.

    tp, sf: interval liquid equivalent (mm); sf None if not published.
    Returns (arrays, method, probs-at-end).
    """
    native=sf is not None
    share=None
    if native:
        # Native AIFS snow share of the interval; dry cells leave the
        # supercooled-liquid branch unweighted.
        frac=np.divide(sf,tp,out=np.full_like(tp,np.nan),where=tp>=WET_MM)
        share=1-np.clip(frac,0,1)
    else:
        # No native phase (AIGFS). The coarse-level cloud-ice check misses most ice clouds (AIFS's own snow share
        # showed ~2/3 of no-melt "freezing drizzle" was snow), so with no melting layer at all (ME < 0.5 J/kg)
        # over a sub-freezing surface the column is treated as ice-initiated; warm-nose freezing rain is unaffected.
        share=np.where((d["me"]<0.5)&(d["tw"]<=0),0.,1.)
    probs,raw=endpoint_probs(d,share)
    ambiguous=(np.maximum(prev["me"],d["me"])>2)|(np.maximum(prev["tw"],d["tw"])>-1)
    ptype,mix=classify(probs,tp,prev_probs,sf,raw=raw,profile_ambiguous=ambiguous)
    ratio=(prev["slr"]+d["slr"])/2.
    eff=(melt_efficiency(prev["tw"])+melt_efficiency(d["tw"]))/2.
    effective=ratio*eff
    swe=sf if native else tp*(snow_fraction(prev_probs)+snow_fraction(probs))/2.
    snow=swe*effective
    modes={prev["method"],d["method"]}
    method=("aifs_sf_" if native else "thermal_ptype_")+("_".join(sorted(modes)) if len(modes)>1 else d["method"])
    f32=lambda a:np.asarray(a,dtype="<f4")
    r1=lambda a:np.round(f32(a),1)
    arrays={"precip_6h_in":f32(tp*MM_TO_IN),"swe_6h_in":f32(swe*MM_TO_IN),"snow_6h_in":f32(snow*MM_TO_IN),
            "slr":r1(effective),"t2m_f":r1(c_to_f(d["t2m"])),"tw2m_f":r1(c_to_f(d["tw"])),
            "tw_aloft_max_f":r1(c_to_f(d["peak"])),
            "wbz_ft_agl":f32(np.round(d["wbz"]*M_TO_FT/10)*10),
            "thickness_dam":r1(d["thickness"]),"ptype":ptype,"ptype_mix":mix}
    for name,a in zip(("rain","snow","sleet","frzr"),probs):
        arrays[f"ptype_{name}_prob"]=np.rint(a).astype(np.uint8)
    if "msl" in d: arrays["msl_mb"]=r1(d["msl"])
    return arrays,method,probs


def write_step(path,header,arrays):
    header["fields"]={}
    for k,v in arrays.items():
        v=np.asarray(v)
        if k not in FIELDS: raise ValueError(f"Undeclared field {k}")
        units,dtype,_=FIELDS[k]
        if (v.dtype==np.uint8)!=(dtype=="uint8") or v.dtype not in (np.uint8,np.float32):
            raise ValueError(f"Bad dtype {k}")
        header["fields"][k]={"file":f"{k}.bin","dtype":dtype,"units":units}
    with zipfile.ZipFile(path,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=5) as out:
        out.writestr("header.json",json.dumps(header,separators=(",",":")))
        for k,v in arrays.items():
            out.writestr(f"{k}.bin",v.astype("u1" if v.dtype==np.uint8 else "<f4",copy=False).tobytes(order="C"))
    return path.stat().st_size


def load_manifest(path):
    return json.loads(path.read_text()) if path.exists() else {"cycles":[],"updated_utc":None}


def atomic_json(path,payload):
    temp=path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload,indent=2)+"\n")
    temp.replace(path)


def cycle_init(entry):
    init=dt.datetime.fromisoformat(entry["init_time_utc"])
    if init.tzinfo is None:
        raise ValueError("Cycle init must have a timezone")
    init=init.astimezone(dt.timezone.utc)
    if (init.hour not in (0,12) or init.minute or init.second or init.microsecond
            or entry["id"]!=init.strftime("%Y%m%d_%H")+"z"
            or entry["cycle"]!=init.strftime("%H")+"Z"):
        raise ValueError("Invalid cycle identity")
    return init


def valid_cached_cycle(entry,docs):
    """Reuse a complete forecast built with the current schema.

    Older schemas (different physics or fields) are not reused, so the latest
    available cycle is re-ingested once; until that succeeds the viewer still
    renders the older published cycle. A corrupt/incomplete cache is not a hit.
    """
    try:
        cycle_init(entry)
        if (entry.get("schema_version")!=SCHEMA_VERSION
                or entry.get("steps")!=STEPS or entry.get("source_channel")=="synthetic-demo"):
            return False
        from validate_data import validate_cycle
        validate_cycle(entry,docs)
        return True
    except (OSError,ValueError,KeyError,TypeError,AttributeError,zipfile.BadZipFile) as exc:
        log.warning("Stored cycle %s is not reusable: %s",entry.get("id"),exc)
        return False


def latest_valid_cycle(manifest,docs):
    candidates=[]
    for entry in manifest["cycles"]:
        try:
            candidates.append((cycle_init(entry),entry))
        except (ValueError,TypeError,AttributeError,KeyError) as exc:
            log.warning("Ignoring malformed cached cycle: %s",exc)
    for _,entry in sorted(candidates,key=lambda item:item[0],reverse=True):
        if valid_cached_cycle(entry,docs):
            return entry
    return None


def latest_readable_cycle(manifest,docs):
    """Newest complete cycle of ANY supported schema (display fallback only)."""
    from validate_data import validate_cycle
    candidates=[]
    for entry in manifest["cycles"]:
        try:
            candidates.append((cycle_init(entry),entry))
        except (ValueError,TypeError,AttributeError,KeyError):
            pass
    for _,entry in sorted(candidates,key=lambda item:item[0],reverse=True):
        try:
            if entry.get("source_channel")!="synthetic-demo" and entry.get("schema_version",0)>=4:
                validate_cycle(entry,docs); return entry
        except (OSError,ValueError,KeyError,TypeError,AttributeError,zipfile.BadZipFile):
            continue
    return None


def publish_single_cycle(docs,manifest,entry):
    """Atomically point to one validated cycle, then prune unreferenced data.
    Do not change a stable manifest timestamp/hash on a no-op build.
    """
    data=docs/"data"
    if manifest.get("cycles")!=[entry] or not (data/"manifest.json").is_file():
        new={"cycles":[entry],"updated_utc":dt.datetime.now(dt.timezone.utc).isoformat()}
        atomic_json(data/"manifest.json",new)
        manifest.clear(); manifest.update(new)
    retained={Path(v).parts[1] for v in entry["files"].values()}
    for path in data.iterdir():
        if (path.is_dir() and not path.is_symlink()
                and re.fullmatch(r"\d{8}_\d{2}z(?:-v\d+-.+)?",path.name)
                and path.name not in retained):
            shutil.rmtree(path)


def generate_cycle(client,run_dt,channel,docs,manifest,steps=STEPS):
    data=docs/"data"; data.mkdir(parents=True,exist_ok=True)
    cid=run_dt.strftime("%Y%m%d_%H")+"z"
    # Normal operation enters here only for one newer, complete candidate.
    # Guard direct callers too: a validated same/newer cycle wins.
    cached=latest_valid_cycle(manifest,docs)
    if cached is not None and cycle_init(cached)>=run_dt:
        log.info("Skipping %s: validated cycle %s already cached",cid,cached["id"])
        publish_single_cycle(docs,manifest,cached)
        return False
    stage=Path(tempfile.mkdtemp(prefix=".stage-",dir=data))
    try:
        before_bytes,before_requests=client.total_bytes,client.total_requests
        reader=read_step_aigfs if MODEL=="aigfs" else read_step
        fields,grid,channel=reader(client,run_dt,0,channel)
        terrain=fields["zs"]  # AIFS surface geopotential is static and is published at F+000 only.
        previous=diagnose(fields)
        previous_probs,_=endpoint_probs(previous)
        tp_acc=Accumulation("tp"); sf_acc=Accumulation("sf")
        native_sf=None; files={}; total_bytes=0; methods=set(); channels={channel}
        msls=[]; om=[]
        # Versioned immutable forecast paths prevent stale same-cycle CDN/browser caches.
        rev=cid+f"-v{SCHEMA_VERSION}-"+dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        for step in steps:
            log.info("%s F+%03d",cid,step)
            fields,grid,channel=reader(client,run_dt,step,channel,grid)
            channels.add(channel)
            fields["zs"]=terrain
            tp=tp_acc.increment(fields["tp"],step)
            if native_sf is None: native_sf="sf" in fields
            if native_sf and "sf" not in fields:
                raise ValueError("Native snowfall missing mid-run; not interpreting later cumulative sf as a 6-hour amount")
            sf=sf_acc.increment(fields["sf"],step) if native_sf else None
            if sf is not None:
                # GRIB packing gives sf up to ~2% above tp; large violations are logged.
                excess=sf-tp
                if np.max(excess)>.5: log.warning("F+%d sf exceeds tp by up to %.2f mm; cap to tp",step,np.max(excess))
                sf=np.minimum(sf,tp)
            d=diagnose(fields)
            arrays,method,probs=interval_products(previous,d,previous_probs,tp,sf)
            ny,nx=tp.shape
            header={"cycle_id":cid,"schema_version":SCHEMA_VERSION,"algorithm_version":ALGORITHM_VERSION,
                    "init_time_utc":run_dt.isoformat(),"step_h":step,
                    "valid_time_utc":(run_dt+dt.timedelta(hours=step)).isoformat(),"nx":nx,"ny":ny,"lats_desc":True,
                    "snow_method":method,"ptype_method":PTYPE_METHOD,
                    "ptype_codes":{"0":"none","1":"rain","2":"snow","3":"sleet","4":"freezing_rain"},
                    "ptype_mix_definition":"secondary score >=25%, confident endpoint phase change, or native snow share 15-85% where the profile is not unambiguously snow",
                    "source_channel":channel,"model":MODEL_NAMES[MODEL]}
            name=f"f{step:03d}.bin.zip"
            total_bytes+=write_step(stage/name,header,arrays)
            files[str(step)]=f"data/{rev}/{name}"
            previous=d; previous_probs=probs
            msls.append("msl" in fields); om.append(d["has_omega"]); methods.add(method)
        lon,lat,dx,dy=grid
        entry={"id":cid,"cycle":run_dt.strftime("%H")+"Z","init_time_utc":run_dt.isoformat(),
               "model":MODEL_NAMES[MODEL],"resolution":"0.25deg","source_channel":",".join(sorted(channels)),
               "schema_version":SCHEMA_VERSION,"algorithm_version":ALGORITHM_VERSION,"revision":rev,
               "has_thickness_dam":True,"has_tw_contours":True,"has_msl":all(msls),
               "has_native_sf":bool(native_sf),"has_d2m":MODEL!="aigfs","has_t925":True,"has_t700":True,
               "has_q_aloft":True,"has_w_aloft":all(om),"ptype_method":PTYPE_METHOD,
               "units":{k:v[0] for k,v in FIELDS.items()},
               "snow_method":",".join(sorted(methods)),
               "grid":{"nx":len(lon),"ny":len(lat),"lon_min":float(lon.min()),"lon_max":float(lon.max()),
                       "lat_min":float(lat.min()),"lat_max":float(lat.max()),"dx":dx,"dy":dy,"lats_desc":True},
               "steps":list(steps),"files":files,"bytes_downloaded":client.total_bytes-before_bytes,
               "http_requests":client.total_requests-before_requests,"zip_bundle_bytes":total_bytes}
        # Import validator only after files generated; validate every archive
        # before publishing manifest. Previous revision remains available on failure.
        from validate_data import validate_cycle
        validate_cycle(entry,docs,override_dir=stage,expected_steps=list(steps))
        stage.rename(data/rev)
        publish_single_cycle(docs,manifest,entry)
        log.info("Published %s (%d archives, %.1f MB, %d requests)",cid,len(steps),total_bytes/1e6,entry["http_requests"])
        return True
    finally:
        if stage.exists(): shutil.rmtree(stage)


def update_latest(client,now,docs,manifest,dry_run=False):
    """Make at most one new cycle per invocation, never backfill older runs."""
    cached=latest_valid_cycle(manifest,docs)
    cutoff=cycle_init(cached) if cached is not None else None
    # Keep exactly one published cycle before ingesting: the current-schema
    # cache, else the newest readable older-schema cycle (shown until rebuilt).
    shown=cached if cached is not None else latest_readable_cycle(manifest,docs)
    if cached is not None:
        log.info("Reusing validated cached cycle %s (schema %s); no duplicate GRIB ingestion",cached["id"],cached["schema_version"])
    elif shown is not None:
        log.info("Cycle %s uses older schema %s; rebuilding the latest cycle with schema %s",shown["id"],shown.get("schema_version"),SCHEMA_VERSION)
    if shown is not None and not dry_run:
        publish_single_cycle(docs,manifest,shown)
    run=discover_latest_available_run(client,now,newer_than=cutoff)
    if run is None:
        log.info("No newer complete %s cycle available. No GRIB data downloaded.",MODEL.upper())
        return False
    run_dt,channel,_=run
    if dry_run:
        log.info("Dry run: would fetch %s on %s",run_dt,channel)
        return False
    return generate_cycle(client,run_dt,channel,docs,manifest)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--docs-dir",default=None,help="Default: docs (AIFS) or docs/aigfs (AIGFS)")
    p.add_argument("--model",choices=["aifs","aigfs"],default="aifs")
    p.add_argument("--cycle",choices=["auto"],default="auto",help="Latest available 00Z or 12Z only")
    p.add_argument("--min-interval",type=float,default=.35)
    p.add_argument("--max-retries",type=int,default=5)
    p.add_argument("--dry-run",action="store_true")
    p.add_argument("--cached-init",action="store_true",help="Print latest validated cached init (UTC) without any network use")
    args=p.parse_args()
    if args.min_interval<0: p.error("Invalid throttle")
    global MODEL
    MODEL=args.model
    docs=Path(args.docs_dir or ("docs/aigfs" if MODEL=="aigfs" else "docs"))
    if MODEL=="aigfs": args.min_interval=max(args.min_interval,.6)   # NOMADS: stay well under its hit limit
    if args.cached_init:
        try:
            cached=latest_valid_cycle(load_manifest(docs/"data"/"manifest.json"),docs)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            log.warning("Cannot inspect cached forecast: %s",exc)
            cached=None
        if cached is not None: print(cycle_init(cached).isoformat())
        return
    if requests is None: p.error("Install requirements.txt")
    manifest=load_manifest(docs/"data"/"manifest.json")
    client=RateLimitedSession(min_interval_s=args.min_interval,max_retries=args.max_retries)
    update_latest(client,dt.datetime.now(dt.timezone.utc),docs,manifest,args.dry_run)

if __name__=="__main__": main()

