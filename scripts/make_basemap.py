"""Build basemap.json: the vector basemap the viewer draws itself (no map tiles, so nothing can start asking for an API key).

Sources: Natural Earth 1:10m, public domain (land, lakes, rivers, coastline, state/province lines, national boundary lines, populated places, admin-1 and
admin-2 polygons; the US county lines in it come from the Census Bureau), GeoNames (CC BY 4.0, geonames.org) for the smaller towns, from its list of
places with 1,000 or more people, and the Census Bureau's places and New England towns (public domain, via github.com/bdurand/us_geo) for the smallest.  Run:  python basemap.py   (needs network, numpy);  python basemap.py basemap.json --places-only  redoes only the place names;  --stations-only  redoes only the weather stations (OurAirports, public domain).

The file is committed to the repo and only rebuilt when you change the area.  Layout of basemap.json (all coordinates [lon, lat], rounded to 3 decimals):
  land      list of rings (filled, draws under everything)
  lakes     [[zmin, ring], ...]      zmin = lowest map zoom at which the lake is drawn
  rivers    [[zmin, weight, line], ...]
  coast     lines
  states    state and province lines;  border  national boundary lines;  counties  county rings (US only)
  stations  [[id, lat, lon, rank], ...]          METAR airports for the Station values option; rank 0 airline, 1 other large/medium, 2 small
  places    [[name, lat, lon, zmin, rank], ...]  rank 0 = state/provincial capital, 1 = other; ordered by zmin, then by size, so the big ones are placed first
  regions   [[name, lat, lon, kind], ...]        state and province names, kind 'S' or 'P'
"""
from __future__ import annotations

import json
import os
import re
import sys

import numpy as np
import requests

def _clip_line(coords, box):
    """Keep runs of a line that fall inside the box (no interpolation: the box has a margin so cut ends are off screen)."""
    lon0, lon1, lat0, lat1 = box
    runs, cur = [], []
    for x, y in coords:
        if lon0 <= x <= lon1 and lat0 <= y <= lat1:
            cur.append([round(x, 3), round(y, 3)])
        else:
            if len(cur) > 1:
                runs.append(cur)
            cur = []
    if len(cur) > 1:
        runs.append(cur)
    return runs


def _simplify(line, tol=0.002):
    """Douglas-Peucker (iterative; safe for closed and degenerate lines)."""
    if len(line) < 3:
        return [list(p) for p in line]
    a = np.asarray(line, float)
    keep = np.zeros(len(a), bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(a) - 1)]
    while stack:
        i, j = stack.pop()
        if j - i < 2:
            continue
        seg, d = a[i + 1:j] - a[i], a[j] - a[i]
        length = np.hypot(*d)
        dist = np.hypot(*seg.T) if length < 1e-12 else np.abs(d[0] * seg[:, 1] - d[1] * seg[:, 0]) / length
        k = int(dist.argmax())
        if dist[k] > tol:
            keep[i + 1 + k] = True
            stack += [(i, i + 1 + k), (i + 1 + k, j)]
    return [list(p) for p in a[keep].tolist()]

BOX = (-138.0, -52.0, 16.0, 58.0)        # lon0, lon1, lat0, lat1: must stay wider than the viewer's pan limits (app.js setMaxBounds: 36 to 50.5 N, 83 to 60 W), or clipped polygon edges show up as false shoreline
NE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/"
GEONAMES = "https://raw.githubusercontent.com/nabilashraf/cities1000/master/cities1000.txt"          # GeoNames cities1000 (CC BY 4.0), tab separated, one place a line
US_GEO = "https://raw.githubusercontent.com/bdurand/us_geo/main/data/2020_dist/"                 # the 2020 Census places and county subdivisions (public domain), plus GNIS populated places with no count
CENSUS_PLACES = US_GEO + "places.csv"
CENSUS_TOWNS = US_GEO + "county_subdivisions.csv"
TOWN_STATES = {"23": "ME", "33": "NH", "50": "VT", "25": "MA", "09": "CT", "44": "RI"}     # New England: the town, not a village inside it, is the unit people name
OURAIRPORTS = "https://raw.githubusercontent.com/davidmegginson/ourairports-data/main/"        # OurAirports (public domain): airports.csv and airport-frequencies.csv
STATION_BOX = (-83.0, -60.0, 36.0, 50.5)                         # lon0, lon1, lat0, lat1: the map's pan limits (app.js setMaxBounds); a station outside has no model cell
OUT = "basemap.json"          # derived from the blender's basemap.py: CONUS extent, coarser lines, fewer place sources

# water body names Natural Earth does not label at this scale: name, lat, lon, lowest zoom, size (0 large .. 2 small)
WATER = [("Atlantic Ocean", 33.0, -68.0, 4, 0), ("Pacific Ocean", 34.0, -129.0, 4, 0), ("Gulf of Mexico", 25.5, -90.0, 4, 0), ("Gulf of Maine", 43.0, -68.3, 6, 1),
         ("Lake Superior", 47.6, -87.5, 6, 1), ("Lake Michigan", 43.6, -87.0, 6, 1), ("Lake Huron", 44.8, -82.3, 6, 1), ("Lake Erie", 42.2, -81.2, 6, 1),
         ("Lake Ontario", 43.65, -77.7, 6, 1), ("Lake Champlain", 44.55, -73.33, 8, 2), ("Gulf of California", 27.0, -111.0, 6, 1), ("Hudson Bay", 56.5, -84.0, 5, 1)]
COUNTRIES = [("CANADA", 53.0, -101.0), ("UNITED STATES", 39.5, -99.0), ("MEXICO", 23.5, -102.5)]

KEEP_ADM0 = {"US", "CA", "MX"}


def get(url):
    r = requests.get(url, timeout=180)
    r.raise_for_status()
    return r.json()


def clip_ring(ring, box=BOX):
    """Sutherland-Hodgman clip of a polygon ring to the box."""
    x0, x1, y0, y1 = box
    out = [tuple(p) for p in ring]
    if len(out) > 1 and out[0] == out[-1]:
        out = out[:-1]
    for edge in range(4):
        if not out:
            break
        inp, out = out, []
        def inside(p):
            return (p[0] >= x0, p[0] <= x1, p[1] >= y0, p[1] <= y1)[edge]
        def cut(a, b):
            if edge < 2:
                x = x0 if edge == 0 else x1
                t = (x - a[0]) / (b[0] - a[0])
                return (x, a[1] + t * (b[1] - a[1]))
            y = y0 if edge == 2 else y1
            t = (y - a[1]) / (b[1] - a[1])
            return (a[0] + t * (b[0] - a[0]), y)
        prev = inp[-1]
        for cur in inp:
            if inside(cur):
                if not inside(prev):
                    out.append(cut(prev, cur))
                out.append(cur)
            elif inside(prev):
                out.append(cut(prev, cur))
            prev = cur
    return [list(p) for p in out]


def ring_area(r):
    a = np.array(r)
    return 0.5 * abs(np.dot(a[:, 0], np.roll(a[:, 1], -1)) - np.dot(a[:, 1], np.roll(a[:, 0], -1)))


def rings_of(geom):
    if geom is None:
        return []
    polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"] if geom["type"] == "MultiPolygon" else []
    return [poly[0] for poly in polys]          # outer rings only


def tidy(ring, tol):
    ring = _simplify([[x, y] for x, y in ring] + [ring[0]], tol)
    return [[round(x, 3), round(y, 3)] for x, y in ring]


def lines_of(geom):
    if geom is None:
        return []
    if geom["type"] == "LineString":
        return [geom["coordinates"]]
    if geom["type"] == "MultiLineString":
        return geom["coordinates"]
    return []


def in_box(lon, lat):
    return BOX[0] <= lon <= BOX[1] and BOX[2] <= lat <= BOX[3]


ZOOMS = (4, 5, 6, 7, 8, 9, 10)                                      # the viewer's zoom range (app.js: minZoom 5, maxZoom 10)
# Names are spaced by map distance so every part of the map gets labels at every zoom, not just where the big cities are: a place is given the lowest zoom at which no bigger
# place that is already showing is closer than SEP pixels (the viewer's map is 256 * 2^zoom pixels around), and a place is never shown before its size allows (POP_FLOOR).
SEP = {4: 34, 5: 38, 6: 42, 7: 46, 8: 46, 9: 42, 10: 18}
POP_FLOOR = ((1500000, 4), (700000, 5), (100000, 6), (25000, 7), (2500, 8), (1000, 9))      # (at least this many people, lowest zoom); smaller places, and ones with no count, start at 10
ISOLATED_POP = 100                                               # a place this size or bigger, with nothing showing within ISOLATED_SEP x SEP at zoom 8, shows from zoom 8: the north woods get names
ISOLATED_SEP = 2.0
CAPITAL_FLOOR = 6                                                # a state or provincial capital shows from here whatever its size
QUOTA = ((3, 6), (6, 7), (12, 8), (24, 9))                       # (a state's or province's nth biggest place or fewer, lowest zoom): sparse states still get names, not only crowded ones
CAPITAL_BONUS = 200000                                           # and ranks as if it had this many more people, so it keeps its spot over a similar-sized neighbor
GN_CODES = {"PPL", "PPLA", "PPLA2", "PPLA3", "PPLA4", "PPLC", "PPLG"}         # GeoNames: populated places, not the sections of one (PPLX) or localities (PPLL)


def zoom_for_pop(pop):
    for lim, z in POP_FLOOR:
        if pop >= lim:
            return z
    return 10


def _norm(name):
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _px(lon, lat, z):
    """World pixel position of points at map zoom z (Web Mercator, 256 px tiles), as numpy arrays."""
    k = 256.0 * 2.0 ** z
    lat = np.clip(np.asarray(lat, dtype=float), -85.0, 85.0)
    return (np.asarray(lon, dtype=float) + 180.0) / 360.0 * k, (0.5 - np.log(np.tan(np.pi / 4 + np.radians(lat) / 2)) / (2 * np.pi)) * k


_TOWN_PREFIX = ("town of ", "plantation of ", "city of ", "village of ", "borough of ")
_TOWN_SKIP = ("township", "unorganized", " gore", " grant", " purchase", " surplus", " location", " academy", " wels", " twp", "island")
_HAMLET_SKIP = ("mobile home", "trailer", "estates", "subdivision", "condominium", "apartments", "acres")


def census_places(text):
    """US places inside BOX from the Census places file: [{name, lat, lon, pop, reg}].  pop is 0 for the GNIS populated places that have no count."""
    import csv
    out = []
    for r in csv.DictReader(text.splitlines()):
        try:
            lat, lon = float(r["Latitude"]), float(r["Longitude"])
        except ValueError:
            continue
        if not in_box(lon, lat):
            continue
        pop = int(r["Population"]) if r["Population"].isdigit() else 0
        name = (r["Short Name"] or r["Name"]).strip()
        if not name or (pop == 0 and any(w in name.lower() for w in _HAMLET_SKIP)):
            continue
        out.append({"name": name, "lat": lat, "lon": lon, "pop": pop, "reg": "US" + r["State"]})
    return out


def census_towns(text):
    """New England towns and plantations from the county subdivision file: [{name, lat, lon, pop, reg}]."""
    import csv
    out = []
    for r in csv.DictReader(text.splitlines()):
        st = TOWN_STATES.get(r["County GEOID"][:2])
        if not st or r["FIPS Class"] != "T1":
            continue
        name = r["Name"].strip()
        for pre in _TOWN_PREFIX:
            if name.lower().startswith(pre):
                name = name[len(pre):]
                break
        if not name or any(w in name.lower() for w in _TOWN_SKIP) or name[0].isdigit():
            continue
        lat, lon = float(r["Latitude"]), float(r["Longitude"])
        if in_box(lon, lat):
            out.append({"name": name, "lat": lat, "lon": lon, "pop": int(r["Population"] or 0), "reg": "US" + st})
    return out


def lift_pops(places, towns):
    """Where a town has the name of a place within 0.3 degrees (its village), the place takes the town's larger count; returns the towns that matched nothing."""
    if not places:
        return list(towns)
    plat = np.array([b["lat"] for b in places]); plon = np.array([b["lon"] for b in places]); pn = [_norm(b["name"]) for b in places]
    rest = []
    for t in towns:
        d = np.hypot(plat - t["lat"], (plon - t["lon"]) * np.cos(np.radians(t["lat"])))
        tn = _norm(t["name"])
        hit = [i for i in np.flatnonzero(d < 0.3) if pn[i] == tn]
        if not hit:
            rest.append(t)
            continue
        for i in hit:
            places[i]["pop"] = max(places[i]["pop"], t["pop"])
    return rest


def geonames_places(text):
    """Places of the US and Canada inside BOX from the text of GeoNames cities1000: [{name, lat, lon, pop}, ...]."""
    out = []
    for line in text.splitlines():
        f = line.split("\t")
        if len(f) < 15 or f[8] not in KEEP_ADM0 or f[7] not in GN_CODES:
            continue
        lat, lon = float(f[4]), float(f[5])
        pop = int(f[14] or 0)
        if in_box(lon, lat) and pop >= 1000:
            out.append({"name": f[2] or f[1], "lat": lat, "lon": lon, "pop": pop, "reg": f[8] + f[10]})
    return out


def merge_places(base, extra):
    """The extra places that are not already in base: not within 0.06 degrees of one, and not the same name within 0.5 degrees of one."""
    if not base:
        return list(extra)
    blat = np.array([b["lat"] for b in base]); blon = np.array([b["lon"] for b in base]); bn = [_norm(b["name"]) for b in base]
    out = []
    for e in extra:
        d = np.hypot(blat - e["lat"], (blon - e["lon"]) * np.cos(np.radians(e["lat"])))
        if (d < 0.06).any():
            continue
        en = _norm(e["name"])
        if any(bn[i] == en or bn[i].startswith(en) or en.startswith(bn[i]) for i in np.flatnonzero(d < 0.5)):
            continue
        out.append(e)
    return out


def select_places(cands):
    """[[name, lat, lon, zoom, rank], ...] from candidates {name, lat, lon, pop, cap}.  By size (a capital counts as bigger by CAPITAL_BONUS); each takes the lowest zoom (not
    below its size's floor) at which it clears every already chosen place showing at that zoom by SEP[zoom] pixels.  One that clears none even at the highest zoom is left out."""
    order = sorted(cands, key=lambda c: (-(c["pop"] + (CAPITAL_BONUS if c.get("cap") else 0)), c["name"]))
    lon = np.array([c["lon"] for c in order]); lat = np.array([c["lat"] for c in order])
    xy = {z: _px(lon, lat, z) for z in ZOOMS}
    zs = np.full(len(order), 99)                                 # zoom each place was given; 99 = not chosen
    seen = {}                                                    # places of each state or province so far: the ones that come first are its biggest
    for i, c in enumerate(order):
        floor = min(CAPITAL_FLOOR, zoom_for_pop(c["pop"])) if c.get("cap") else zoom_for_pop(c["pop"])
        if floor > 8 and c["pop"] >= ISOLATED_POP:                 # nothing near it at zoom 8: it is the only name for miles
            shown = np.flatnonzero(zs[:i] <= 8)
            x, y = xy[8]
            if not len(shown) or (np.hypot(x[shown] - x[i], y[shown] - y[i]) >= ISOLATED_SEP * SEP[8]).all():
                floor = 8
        n = 0
        if c.get("reg"):
            n = seen[c["reg"]] = seen.get(c["reg"], 0) + 1
        for upto, qz in QUOTA:
            if n and n <= upto:
                floor = min(floor, qz)
                break
        for z in ZOOMS:
            if z < floor:
                continue
            shown = np.flatnonzero(zs[:i] <= z)
            x, y = xy[z]
            if not len(shown) or (np.hypot(x[shown] - x[i], y[shown] - y[i]) >= SEP[z]).all():
                zs[i] = z
                break
    kept = sorted((int(zs[i]), 0 if order[i].get("cap") else 1, i) for i in range(len(order)) if zs[i] < 99)    # by zoom, capitals first, then by size (order is by size)
    return [[order[i]["name"], round(order[i]["lat"], 3), round(order[i]["lon"], 3), z, rank] for z, rank, i in kept]


def pick_stations(airports_csv, freqs_csv):
    """Surface weather stations for the map's Station values option: the airports that report METARs, as [id, lat, lon, rank].

    A station is a US (K...) or Canadian (C...) four-letter airport that is large or medium, or small with an AWOS, ASOS or ATIS frequency on file (the small fields that really have
    a weather station).  id drops the first letter (PWM, BGR, YUL).  rank 0 = scheduled airline service, 1 = other large/medium, 2 = small; the page shows lower ranks first."""
    import csv
    wx = set()
    for r in csv.DictReader(freqs_csv.splitlines()):
        d = (r["description"] or "").upper()
        if r["type"] in ("AWOS", "ASOS", "ATIS") or "AWOS" in d or "ASOS" in d or "ATIS" in d:
            wx.add(r["airport_ident"])
    out, seen = [], set()
    for r in csv.DictReader(airports_csv.splitlines()):
        if r["type"] not in ("large_airport", "medium_airport", "small_airport"):
            continue
        code = next((c for c in (r["icao_code"], r["ident"], r["gps_code"]) if re.fullmatch(r"[KC][A-Z]{3}", c or "")), None)
        if not code or code in seen:
            continue
        try:
            lat, lon = float(r["latitude_deg"]), float(r["longitude_deg"])
        except ValueError:
            continue
        if not (STATION_BOX[0] <= lon <= STATION_BOX[1] and STATION_BOX[2] <= lat <= STATION_BOX[3]):
            continue
        if r["type"] == "small_airport" and r["ident"] not in wx and code not in wx:
            continue
        seen.add(code)
        out.append([code[1:], round(lat, 3), round(lon, 3), 0 if r["scheduled_service"] == "yes" else 2 if r["type"] == "small_airport" else 1])
    out.sort(key=lambda s: (s[3], s[0]))
    return out


def build_stations():
    print("stations ...", flush=True)
    a = requests.get(OURAIRPORTS + "airports.csv", timeout=300)
    a.raise_for_status()
    f = requests.get(OURAIRPORTS + "airport-frequencies.csv", timeout=300)
    f.raise_for_status()
    st = pick_stations(a.content.decode("utf8"), f.content.decode("utf8"))
    print(f"  {len(st)} stations", flush=True)
    return st


def build_places():
    print("places ...", flush=True)
    ne = []
    for f in get(NE + "ne_10m_populated_places_simple.geojson")["features"]:
        p = f["properties"]
        lon, lat = p["longitude"], p["latitude"]
        if not in_box(lon, lat) or p.get("iso_a2") not in KEEP_ADM0:
            continue
        pop = p.get("pop_max") or 0
        cap = str(p.get("adm0cap")) in ("1", "1.0") or "capital" in str(p.get("featurecla", "")).lower()
        if pop < 3000 and not cap:
            continue
        ne.append({"name": p["nameascii"] or p["name"], "lat": lat, "lon": lon, "pop": pop, "cap": cap})
    r = requests.get(GEONAMES, timeout=300)
    r.raise_for_status()
    allgn = geonames_places(r.content.decode("utf8"))
    glat = np.array([g["lat"] for g in allgn]); glon = np.array([g["lon"] for g in allgn])
    for e in ne:                                                 # Natural Earth's places take the state or province of the nearest GeoNames place
        d = np.hypot(glat - e["lat"], (glon - e["lon"]) * np.cos(np.radians(e["lat"])))
        j = int(d.argmin())
        e["reg"] = allgn[j]["reg"] if d[j] < 0.6 else None
    gn = merge_places(ne, allgn)
    allp = ne + gn
    print(f"  Natural Earth {len(ne)}, GeoNames added {len(gn)}", flush=True)
    return select_places(allp)


def main(path=OUT):
    out = {}
    print("land ...", flush=True)
    land = []
    for f in get(NE + "ne_10m_land.geojson")["features"]:
        for ring in rings_of(f["geometry"]):
            r = clip_ring(ring)
            if len(r) >= 4 and ring_area(r) > 1e-5:
                land.append(tidy(r, 0.006))
    out["land"] = land

    print("lakes ...", flush=True)
    lakes = []
    for name in ("ne_10m_lakes", "ne_10m_lakes_north_america"):
        for f in get(NE + name + ".geojson")["features"]:
            for ring in rings_of(f["geometry"]):
                r = clip_ring(ring)
                if len(r) < 4:
                    continue
                a = ring_area(r)
                if a < 2e-3:
                    continue
                z = 5 if a > 0.8 else 6 if a > 0.15 else 7 if a > 0.03 else 8 if a > 0.008 else 9 if a > 0.002 else 10
                lakes.append([z, tidy(r, 0.006)])
    # the same lake can appear in both files: keep the first of any pair with nearly the same first vertex
    seen, uniq = set(), []
    for z, r in lakes:
        k = (round(r[0][0], 2), round(r[0][1], 2), len(r) // 10)
        if k in seen:
            continue
        seen.add(k)
        uniq.append([z, r])
    out["lakes"] = uniq

    print("rivers ...", flush=True)
    rivers = []
    for name in ("ne_10m_rivers_lake_centerlines", "ne_10m_rivers_north_america"):
        for f in get(NE + name + ".geojson")["features"]:
            p = f["properties"]
            if name.endswith("centerlines") and p.get("featurecla") not in (None, "River", "Lake Centerline"):
                continue
            mz = p.get("min_zoom") or 6
            z = int(min(10, max(6, round(mz))))
            if z > 8:
                continue
            w = 2 if p.get("strokeweig", 0) and p["strokeweig"] >= 1 else 1
            for ln in lines_of(f["geometry"]):
                for run in _clip_line(ln, BOX):
                    run = _simplify(run, 0.006)
                    if len(run) > 1:
                        rivers.append([z, w, run])
    out["rivers"] = rivers

    print("coastline, boundaries ...", flush=True)
    coast = []
    for f in get(NE + "ne_10m_coastline.geojson")["features"]:
        for ln in lines_of(f["geometry"]):
            for run in _clip_line(ln, BOX):
                coast.append(_simplify(run, 0.005))
    out["coast"] = coast
    states, border = [], []
    for f in get(NE + "ne_10m_admin_1_states_provinces_lines.geojson")["features"]:
        for ln in lines_of(f["geometry"]):
            for run in _clip_line(ln, BOX):
                states.append(_simplify(run, 0.005))
    for f in get(NE + "ne_10m_admin_0_boundary_lines_land.geojson")["features"]:
        for ln in lines_of(f["geometry"]):
            for run in _clip_line(ln, BOX):
                border.append(_simplify(run, 0.005))
    out["states"], out["border"] = states, border

    print("counties ...", flush=True)
    counties = []
    for f in get(NE + "ne_10m_admin_2_counties.geojson")["features"]:
        for ring in rings_of(f["geometry"]):
            xs = [c[0] for c in ring]
            ys = [c[1] for c in ring]
            if max(xs) < BOX[0] or min(xs) > BOX[1] or max(ys) < BOX[2] or min(ys) > BOX[3]:
                continue
            counties.append(tidy(ring, 0.008))
    out["counties"] = counties

    print("places, regions ...", flush=True)
    out["places"] = build_places()
    regions = []
    for f in get(NE + "ne_10m_admin_1_states_provinces.geojson")["features"]:
        p = f["properties"]
        if p.get("iso_a2") not in KEEP_ADM0:
            continue
        lon, lat = p["longitude"], p["latitude"]
        if p["name"] and in_box(lon, lat):
            regions.append([p["name"], round(lat, 3), round(lon, 3), "S" if p["iso_a2"] == "US" else "P"])
    out["regions"] = regions
    out["water"] = WATER
    out["countries"] = COUNTRIES

    with open(path, "w") as fh:
        json.dump(out, fh, separators=(",", ":"))
    for k, v in out.items():
        print(f"  {k}: {len(v)}")
    print(f"wrote {path}: {os.path.getsize(path) / 1e3:.0f} kB")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--places-only" in sys.argv:
        fn = args[0] if args else OUT
        with open(fn) as fh:
            data = json.load(fh)
        data["places"] = build_places()
        with open(fn, "w") as fh:
            json.dump(data, fh, separators=(",", ":"))
        print(f"wrote {fn}: {len(data['places'])} places, {os.path.getsize(fn) / 1e3:.0f} kB")
    elif "--stations-only" in sys.argv:
        fn = args[0] if args else OUT
        with open(fn) as fh:
            data = json.load(fh)
        data["stations"] = build_stations()
        with open(fn, "w") as fh:
            json.dump(data, fh, separators=(",", ":"))
        print(f"wrote {fn}: {len(data['stations'])} stations, {os.path.getsize(fn) / 1e3:.0f} kB")
    else:
        main(*args[:1])
