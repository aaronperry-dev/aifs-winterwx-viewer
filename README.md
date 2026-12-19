# AIFS + AIGFS Winter Weather Viewer

GitHub Pages viewer and GitHub Actions pipeline for the latest complete **ECMWF AIFS Single (0.25°)** 00Z or 12Z run, F+006 to F+240 in 6-hour steps.

Live viewer: `https://aaronperry-dev.github.io/aigfs-aifs-winterwx-viewer/`

All values are in US units (inches, in/hr, °F, feet) except pressure, which is in mb, and thickness, in dam.

The page uses the same map and layout as the Live Radar + Precipitation Type and RRFS+HRRR Winter Weather Blender pages: the self-drawn Natural Earth vector basemap (`basemap.js` / `basemap.json`, no tiles) with state, county and coast lines and place names drawn above the forecast colors, a compact header with drop-downs and a Layers menu, a floating legend (click to minimize), the value next to the cursor, a miles scale bar, dark theme, and the credit line *Data compiled and map created by Aaron Perry (aaronperry-dev.github.io)* on the map and in every PNG.

## Models

| Model | Source | Native fields used | Derived here |
|---|---|---|---|
| **ECMWF AIFS Single** (default) | ECMWF open data (AWS/GCS mirrors) | 2-m T/Td, surface pressure, orography, MSLP, tp, sf, T/Z/q/ω on pressure levels | — |
| **NOAA AIGFS** (operational AI GFS) | NOMADS `aigfs/prod` (`sfc` and `pres` files) | 2-m T, PRMSL, APCP (6-h interval), TMP/HGT/SPFH/VVEL on pressure levels | terrain (static ECMWF 0.25° orography, `scripts/terrain_0p25.bin`, same grid), surface pressure (hypsometric from MSLP), 2-m dewpoint (from q at the surface), snowfall |

Pick the model in the header; the page keeps the same hour, product and view. Both use the same 00Z/12Z cycles, F006–F240, the same physics and the same schema-8 frames: AIFS in `docs/data/`, AIGFS in `docs/aigfs/data/`. One workflow run fetches each model's newest cycle (`--model aifs|aigfs`), validates both and keeps each in its own artifact (`forecast-state`, `forecast-state-aigfs`).

AIGFS differences: with no native snowfall, snow water equivalent = total precipitation × the Bourgouin snow share (snow score ÷ all scores, averaged over the interval). With no native phase, a column with no melting layer (ME < 0.5 J/kg) over a sub-freezing surface is treated as ice-initiated, so ice-free-cloud freezing drizzle is not diagnosed (in the 19 Dec 12Z run this removed 2,742 all-subfreezing "freezing rain" cells; every remaining one has a warm layer).

## Products

| Product | What is mapped | Windows |
|---|---|---|
| **6-Hour Precip Rate & Ending Type** | 6-hour liquid equivalent ÷ 6 (in/hr), colored by type at the end of the interval (rain, snow, sleet, freezing rain, mix) | single 6-hour interval |
| **Snowfall** | inches of snow (0.1–36+ ramp); hover shows SWE and the effective SLR | 6, 12, 24 h or run total |
| **Total Precipitation** | liquid equivalent of all types (0.01–30+ ramp, hundredths) | 6, 12, 24 h or run total |

Overlays (any product, on by default for precip type):

- **Sea-level pressure**: isobars every 4 mb from 2-pass smoothed MSLP, tagged `1012 mb`; H/L centers with their central pressure in mb.
- **1000–500 mb thickness**: every 6 dam from 468 to 600; 540 dam bold purple, blue dashed below, red dashed above; tags read `534 dam`.
- **Surface wet-bulb** (solid): 32°F red and 28°F blue, on model terrain (the radar page's wet-bulb colors).
- **Wet-bulb aloft** (dashed): 32°F red and 28°F blue for the warmest wet-bulb in the 925–700 mb layer, levels above ground only. A dashed red line on the warm side of a cold surface marks a warm nose (sleet / freezing rain).
- **Station values**: on the totals, a colored chip with the amount beside each place name the base map shows.

Lines and station values are remembered per product: precip type starts with pressure, H/L and thickness (wet-bulb lines off; turn them on under Layers), the totals with only station values. Lines are thin and lightly cased, with one label per line in view.

Hover shows `Type - value`. Click a point for every field there: rate or totals, SWE and snow ratio, type and the four scores, 2-m temperature, surface wet-bulb, max Tw 925–700 mb, wet-bulb zero height (ft AGL), sea-level pressure (mb) and thickness (dam). Product, window, hour and view are kept in the page address, so links can be shared.

Color ramps are the ones used across the other projects: NWS Boston/Taunton total snow and total precipitation legends; for precip type, the radar page's rain rate colors and the Winter Weather Blender's snow, sleet and freezing rain colors, stepped at Tr, .01, .02, .04, .06, .10, .15, .25, .50 and 1+ in/hr.

## Meteorology

### Precipitation type

Birk et al. (2021, *Wea. Forecasting* 36, 425–438) modified Bourgouin probabilities from wet-bulb melting energy (ME) and refreezing energy (RE), `E = g ∫ (Tw − 273.15)/273.15 dz`, integrated from model terrain + 2 m up through 200 mb over every AIFS pressure level above ground (1000, 925, 850, 700, 600, 500, 400, 300, 250, 200 mb). Wet-bulb comes from T and q with a pressure-dependent psychrometric equation; the surface uses 2-m T/Td and surface pressure.

- ProbSN = ProbIce/100 × 1540·e^(−0.29 ME)
- ProbPL = ProbIce/100 × (2.3 RE − 42 ln(ME_elevated + 1) + 3), only with an elevated warm layer
- ProbFZRA/RA = (100 − ProbIce) + ProbIce/100 × (−2.1 RE + 0.2 ME + 458) × min(ME/5, 1); rain where surface Tw > 0 °C
- ProbIce from the cloud-top temperature of moist layers (RH_ice > 75%, > 1 km deep), ignoring sources above a > 1.5 km dry gap

The type is the highest score at the end of the interval; cells with < 0.6 mm (0.024") in 6 h get no type.

Viewer adaptations (not in the paper):

1. **Ties at 100%** (common for sleet vs freezing rain at large RE) are broken with the unclipped score.
2. **Native phase evidence.** With few levels the cloud-ice check misses shallow ice clouds, which made fully sub-freezing columns read as freezing drizzle. The AIFS native snow share of the interval (sf/tp) is used as ice-initiation evidence: `ProbIce_eff = ProbIce + (100 − ProbIce) × sf/tp`. Where AIFS says liquid, supercooled-drizzle diagnoses are unchanged.
3. **Mix** marks a possible transition within the 6 hours: a second score ≥ 25%, a confident type change since the previous step (both ≥ 50%), or a native snow share of 15–85% where the profile is not clearly all snow (ME > 2 J/kg or surface Tw > −1 °C at either end).

### Snowfall

`snow = sf × SLR × melt efficiency`, per 6-hour interval:

- **sf**: AIFS native snowfall water equivalent (de-accumulated, capped at tp). AIFS sf is ~100% of tp below 0 °C 2-m temperature and tapers through +4 °C, so it already carries the model's rain/snow partition.
- **SLR** (4:1–25:1), mean of the two interval ends: 22 ln(p) levels from 412.5 to 937.5 mb; base ratio from the saturated-layer temperature (10:1 between −8 and −18 °C), plus `1.4 n + 0.32 n²` where n counts saturated (RH_ice 80–95%), rising (ω < 0, full at −0.15 Pa/s) layers in the −11 to −19 °C dendritic growth zone; compacted and capped by the surface wet-bulb.
- **Melt efficiency**: 1 at surface Tw ≤ 1.5 °C (34.7°F), 0 at ≥ 3 °C (37.4°F), mean of the two ends.

Without native sf the pipeline falls back to tp × (thermal snow score share).

### Total precipitation

AIFS `tp` (kg m⁻², accumulated from F+000) is differenced into 6-hour amounts. Tiny negative increments from GRIB packing are clipped; a decrease of more than 0.25 mm stops the run. Window totals are sums of those increments.

## Data format (schema 8)

`docs/data/manifest.json` lists exactly one cycle. Each step is `docs/data/<cycle>-v8-<build time>/fNNN.bin.zip`: `header.json` plus raw little-endian C-order arrays on the 253 × 121 grid (−127 to −64°, 23 to 53°, latitudes descending).

| Field | Units | Notes |
|---|---|---|
| `precip_6h_in` | in | total precipitation, liquid equivalent |
| `swe_6h_in` | in | snowfall water equivalent |
| `snow_6h_in` | in | snowfall |
| `slr` | ratio | effective snow:liquid (SLR × melt efficiency) |
| `t2m_f`, `tw2m_f` | °F | 2-m temperature and wet-bulb at the interval end |
| `tw_aloft_max_f` | °F | max wet-bulb 925–700 mb above ground (NaN if none) |
| `wbz_ft_agl` | ft | highest Tw = 32°F level above ground; 0 when the whole column is ≤ 32°F |
| `thickness_dam` | dam | 1000–500 mb thickness |
| `msl_mb` | mb | mean sea-level pressure (optional) |
| `ptype` | code | 0 none, 1 rain, 2 snow, 3 sleet, 4 freezing rain |
| `ptype_mix` | flag | 1 = possible transition |
| `ptype_{rain,snow,sleet,frzr}_prob` | % | Birk scores (conditional, not exclusive) |

`FIELDS` in `scripts/fetch_aifs_pipeline_2.py` is the single source of truth for names, units and dtypes; `scripts/validate_data.py` enforces it. Older cycles (schema 4–7, SI fields) still render: `docs/frame-codec.js` converts them on load.

## Pipeline behavior

- Polite sequential HTTP range reads from ECMWF open data (AWS and GCS mirrors as fallback), one mirror per step, nearby messages coalesced into single requests (~830 requests, ~8 minutes per cycle).
- Only a cycle newer than the cached one is fetched. A cached cycle is reused only if it was built with the current `SCHEMA_VERSION`; after a physics change the latest cycle is rebuilt once, and the older cycle stays online until the rebuild validates.
- Every archive is validated before the manifest is switched; old data is pruned only after that.
- Forecast state lives in a workflow artifact (`forecast-state`), not in Git history.
- Schedule: 06:20–08:20 and 18:20–20:20 UTC, hourly (AIFS is complete about 5.5 h after init). Pushes to `docs/`, `scripts/` or `tests/` also rebuild and deploy.

## Layout

- `scripts/fetch_aifs_pipeline_2.py` — fetch, diagnose, write, validate, publish
- `scripts/winter_physics.py` — wet-bulb, Bourgouin energies and probabilities, SLR
- `scripts/validate_data.py` — archive validator (`--allow-legacy` accepts schema 4–7)
- `scripts/verify_source.py` — upload-completeness preflight used by CI
- `scripts/generate_demo_data.py` — synthetic schema-8 demo into a separate folder
- `scripts/make_basemap.py` — builds `docs/basemap.json` (same builder and file as the radar page)
- `docs/index.html`, `docs/style.css`, `docs/app.js` — viewer (one flat folder, easy to upload from a phone)
- `docs/basemap.js`, `docs/basemap.json` — the shared vector basemap
- `docs/frame-codec.js`, `docs/frame-worker.js` — archive decode (worker) and legacy normalization
- `docs/map-annotations.js` — number formatting and label placement
- `docs/leaflet.js`, `docs/leaflet.css`, `docs/fflate.js`, `docs/THIRD_PARTY_NOTICES.md` — libraries and licenses
- `tests/` — physics, ingestion, viewer (node) and browser (Playwright) tests with real AIFS fixtures

## Local use

```bash
pip install -r requirements.txt
python scripts/fetch_aifs_pipeline_2.py --docs-dir docs      # newest uncached cycle
python scripts/validate_data.py --latest-only
python -m http.server -d docs 8000
python -m unittest discover -s tests && node --test tests/viewer.test.cjs
```

## Attribution

Forecast data: ECMWF Open Data, AIFS Single 0.25° (CC-BY-4.0). Basemap: Natural Earth (public domain), GeoNames (CC BY 4.0), US Census Bureau.

