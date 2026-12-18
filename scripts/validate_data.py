"""Validate all published frame headers, grid lengths, numeric ranges and schema."""
import argparse
import datetime as dt
import json
import zipfile
from pathlib import Path
import numpy as np

BASE={"precip_6h_in","snow_6h_in","t2m_c","ptype"}
V7={"tw2m_c","tw_aloft_max_c","tw_zero_agl_m","thickness_dam","ptype_mix",
    "ptype_rain_prob","ptype_snow_prob","ptype_sleet_prob","ptype_frzr_prob"}
ALLOW_NAN={"tw_zero_agl_m","tw_aloft_max_c"}

def validate_cycle(c,docs,override_dir=None,expected_steps=None):
    g=c["grid"]; nx,ny=int(g["nx"]),int(g["ny"]); n=nx*ny
    if nx<2 or ny<2 or not g.get("lats_desc",True): raise ValueError("Invalid grid")
    for dim in ("x","y"):
        if not np.isfinite(g["d"+dim]) or g["d"+dim]<=0: raise ValueError("Invalid grid spacing")
    if c["steps"] != (expected_steps if expected_steps is not None else list(range(6,246,6))):
        raise ValueError(f"{c['id']}: incomplete forecast sequence")
    schema=c.get("schema_version",0)
    for step in c["steps"]:
        rel=Path(c["files"][str(step)])
        if rel.is_absolute() or ".." in rel.parts or rel.parts[0]!="data":
            raise ValueError("Invalid forecast path")
        path=override_dir/rel.name if override_dir else docs/rel
        with zipfile.ZipFile(path) as z:
            if z.testzip(): raise ValueError(f"CRC error {path}")
            h=json.loads(z.read("header.json"))
            if (h["cycle_id"]!=c["id"] or h["step_h"]!=step or h["nx"]!=nx or h["ny"]!=ny
                    or h["init_time_utc"]!=c["init_time_utc"]):
                raise ValueError(f"Header mismatch {path}")
            if dt.datetime.fromisoformat(h["valid_time_utc"])!=dt.datetime.fromisoformat(c["init_time_utc"])+dt.timedelta(hours=step):
                raise ValueError(f"Invalid forecast timestamp {path}")
            need=BASE | (V7 if schema>=7 else set())
            if not need<=h["fields"].keys(): raise ValueError(f"Missing mandatory fields {path}: {need-h['fields'].keys()}")
            if schema>=7 and (h.get("schema_version")!=schema or h.get("algorithm_version")!=c.get("algorithm_version")):
                raise ValueError("Schema/algorithm mismatch")
            arrays={}
            for k,m in h["fields"].items():
                dtype={"uint8":"u1","float32le":"<f4"}.get(m["dtype"])
                if dtype is None or m["file"] != k+".bin": raise ValueError(f"Unsupported field {k}")
                raw=z.read(m["file"]); a=np.frombuffer(raw,dtype)
                if a.size!=n: raise ValueError(f"Array size mismatch {path}: {k}")
                if np.isinf(a).any() or (k not in ALLOW_NAN and not np.isfinite(a).all()):
                    raise ValueError(f"Invalid numeric data {path}: {k}")
                if k=="ptype" and np.max(a)>4: raise ValueError("Invalid ptype")
                if k=="ptype_mix" and np.max(a)>1: raise ValueError("Invalid mix flag")
                if k.endswith("_prob") and np.max(a)>100: raise ValueError("Invalid occurrence probability")
                if k in ("precip_6h_in","snow_6h_in") and np.min(a)<0: raise ValueError("Negative accumulation")
                arrays[k]=a
            if schema>=7:
                wet=arrays["precip_6h_in"]>=.6/25.4-1e-8
                if np.any((~wet)&(arrays["ptype_mix"]>0)) or np.any((arrays["ptype"]==0)&(arrays["ptype_mix"]>0)):
                    raise ValueError("Mixed flag on dry grid")
                if np.any(arrays["snow_6h_in"]>25*arrays["precip_6h_in"]+1e-4):
                    raise ValueError("Snow depth violates max ratio bound")
    return len(c["steps"])

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--docs-dir",default="docs");ap.add_argument("--allow-legacy",action="store_true")
    ap.add_argument("--latest-only",action="store_true",help="Require exactly one published cycle")
    args=ap.parse_args();docs=Path(args.docs_dir)
    m=json.loads((docs/"data/manifest.json").read_text())
    assert m["cycles"],"No forecast cycles"
    if args.latest_only and len(m["cycles"])!=1: raise ValueError("Expected exactly one latest forecast cycle")
    ids=set(); count=0
    for c in m["cycles"]:
        if c["id"] in ids: raise ValueError("Duplicate cycle")
        ids.add(c["id"])
        if c.get("schema_version",0)<7 and not args.allow_legacy: raise ValueError("Legacy cycle")
        count+=validate_cycle(c,docs)
        print(f"Validated {c['id']} schema {c.get('schema_version')}: {len(c['steps'])} frames")
    print(f"Validated {count} forecast archives")
if __name__=="__main__": main()
