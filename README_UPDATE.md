# AIFS Winter Weather Viewer — v5 Documentation & Update Pack

Extract at your repository root to update documentation, viewer metadata/modals, and pipeline docstrings to match schema v5.

## Included Files

- `README.md` — Full repository documentation updated for schema v5 (Birk et al. 2021 wet-bulb Bourgouin, DGZ/ice-RH/omega/Tw SLR, endpoint phase weighting, cumulative run-total windows, 1000-500 hPa thickness contours, station values, 10m/50m boundaries, and CLI flags).
- `README_UPDATE.md` — This v5 changelog and upgrade note.
- `scripts/fetch_aifs_pipeline_2.py` — Updated module and function docstrings reflecting `thickness_dam`, `q1000-q400`, `w925-w400`, `t1000/t600/t500/t400`, DGZ SLR, endpoint phase weighting, and `schema_version: 5` (no algorithm/runtime changes).
- `docs/index.html` — Updated `<meta>` / Open Graph descriptions, Help modal, Product Info modal, legend subtitles/method strings, and footnotes:
  - Fixed `total-Hour` / `NaN six-hourly steps` bug in the Snowfall and Precipitation Info modals when `Cumulative (run total)` is selected.
  - Added explicit legend labels for `aifs_sf_t2m_fallback` and `thermal_ptype_t2m_fallback` instead of falling through to the legacy `sleet 25%` label.
  - Added `birk_bourgouin_tw_full` / `birk_bourgouin_tw_proxy` / `birk_bourgouin_tw` details, `1000-500 hPa` thickness styling (`6 dam`, `540` solid bold purple, dashed blue/red), `22`-level `412.5-937.5 hPa` DGZ interpolation details, and `10m/50m` boundary attribution.
  - Reads `snow_method` and `ptype_method` from the active frame header first with cycle manifest fallback.
- `docs/js/thickness_contours.js` — Clarified header comment for exact contour styling (`solid bold purple 540 dam`, `dashed blue < 540`, `dashed red > 540`, `12 dam` labels) and parity with inline renderer.
- `docs/js/thickness-integration.js` — Clarified header comment noting ES module API and inline `ThicknessCanvasLayer` usage in `docs/index.html`.
- `docs/synoptic-thickness-toggle.snippet.html` — Clarified that the checkbox markup is already embedded in `docs/index.html` under `Synoptic Overlays`.

## Schema Changes (v4 -> v5)

- Added byte-range fetches for `t1000`, `t600`, `t500`, `t400`, `q1000-q400`, and `w925-w400`.
- Added `has_q_aloft`, `has_w_aloft`, and updated `snow_method` values in `manifest.json` and step `header.json`.
- Replaced legacy 25% sleet weighting with endpoint phase weighting (native `sf`: sleet-only `0.5`/`0.85` damping; `tp` fallback: full `1.0`/`0.5`/`0.1`/`0.0` weighting).
- `thickness_dam.bin` and `ptype_mix.bin` remain packed in every `fNNN.bin.zip` alongside `precip_6h_in.bin`, `snow_6h_in.bin`, `t2m_c.bin`, `ptype.bin`, and optional `msl_hpa.bin`.

## Post-Extract Note

If `docs/data/` still serves a pre-v5 run, dispatch `.github/workflows/update_aifs_2.yml` with `force: true` (or wait for the next scheduled `00Z`/`12Z` run) so `manifest.json` reports `schema_version: 5` and populates `q`/`w` fields. Note that `scripts/generate_demo_data.py` still produces legacy schema v2 synthetic files for offline UI testing.

## Bourgouin Energy-Area Patch (v5-bourgouin)

- `scripts/fetch_aifs_pipeline_2.py`: Replaced midpoint energy averaging and `re_low >= 0.85 * re_aloft` with top-down piecewise-linear `Tw = 0 C` zero-crossing trapezoidal integration across `sfc (z1000) / 925 / 850 / 700 hPa`, accumulating `re_low` strictly below positive melting layers. Applied the Bourgouin (2000) midpoint curve (`RE_low >= 56.0 + 0.66 * ME_aloft`) with `Tw_sfc <= 0.0 C`, `ME_aloft >= 5.6 J/kg` (`5.6-13.2 J/kg` melt band), and `+/-10.0 J/kg` sleet/freezing-rain transition band (`ptype_mix = 1`).
- `README.md` & `docs/index.html`: Updated precipitation type algorithm notes and modal thresholds to match.
