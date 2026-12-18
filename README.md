# AIFS Winter Weather Viewer

Interactive GitHub Pages viewer and polite sequential byte-range Python pipeline for **ECMWF AIFS Single (0.25 deg)** 00Z and 12Z operational runs out to **F+240h** (6-hour steps: `F+006` to `F+240`).

Live viewer: `https://aaronperry-dev.github.io/aifs-winterwx-viewer/`

## Products and Windows

- **6-Hour Averaged Precip Type & Rate (`in/hr`)**: Rain, Snow, Sleet, and Freezing Rain rates converted from 0.1-40 mm/hr to imperial `in/hr`, with independent inline pills and `Layers` toggles for:
  - **MSLP Isobars**: 4 hPa intervals from smoothed 0.25 deg mean sea-level pressure.
  - **High / Low Pressure Centers**: Automated `H` and `L` markers.
  - **1000-500 hPa Thickness**: 6 dam (60 m) intervals (`468-600 dam`). The `540 dam` reference contour renders solid bold purple (`#5b21b6` light / `#c084fc` dark), `< 540 dam` renders dashed blue, and `> 540 dam` renders dashed red. Major labels appear on `540` and `12 dam` multiples.
- **Total Accumulated Snowfall (`in`, 0.1-36+ ramp)**: Available in `6-hour`, `12-hour`, `24-hour`, and `Cumulative (run total)` windows (`F+006` through the selected step) with zoom-tiered **Station Values** (`>= 0.1 in`, 0.1 in precision).
- **Total Accumulated Precipitation (`in`, 0.01-50 ramp)**: Liquid-equivalent `tp` totals across `6-hour`, `12-hour`, `24-hour`, and `Cumulative (run total)` windows with zoom-tiered **Station Values** (`>= 0.05 in`, 0.01 in precision).

## Meteorology and Algorithms (Schema v5)

### Precipitation Type (Birk et al., 2021-style Wet-Bulb Bourgouin)

`scripts/fetch_aifs_pipeline_2.py` performs top-down piecewise-linear trapezoidal integration (splitting at `Tw = 0 C` zero crossings) for melting energy (`ME_Tw`) and below-warm-layer refreezing energy (`RE_Tw`) across the surface-to-mid-tropospheric profile (`sfc` at `z1000`, `925`, `850`, and `700 hPa`, with thickness fallback anchored by `z1000` and `z500`). Because ECMWF AIFS publishes specific humidity (`q`) instead of relative humidity (`r`), aloft `RH_w` and wet-bulb temperature (`Tw`) are derived from `q` (falling back to `T - 1.0 C` if `q` is absent). Surface wet-bulb comes from `2t`/`2d` (fallback `2t - 1.5 C`).

- Wet precipitation mask: `tp_6h >= 0.6 mm` (`0 = None/Dry/Trace`, `1 = Rain`, `2 = Snow`, `3 = Sleet`, `4 = Freezing Rain`).
- Melting trigger: `ME_aloft >= 5.6 J/kg` (melting transition band: `5.6-13.2 J/kg`).
- Surface freezing cap: `Tw_sfc <= 0.0 C`.
- Sleet vs. freezing rain (Bourgouin 2000 midpoint curve): `RE_low >= 56.0 + 0.66 * ME_aloft` -> Sleet, else Freezing Rain.
- Snow upper temperature cap: `T2m <= 1.8 C` when `ME_aloft < 5.6 J/kg`.
- Transition flag (`ptype_mix = 1`): Set across `5.6 <= ME_aloft <= 13.2 J/kg`, within `4.0 J/kg` of the `5.6 J/kg` melt trigger, within `10.0 J/kg` of the sleet/freezing-rain curve (`46-66 + 0.66 * ME_aloft`), or for snow when `0.5 C < T2m <= 2.2 C`.
- Reported `ptype_method`: `birk_bourgouin_tw_full` (2m dewpoint + `>= 2` exact aloft `z` levels), `birk_bourgouin_tw_proxy` (fallback thickness fractions or dewpoint proxy), or `birk_bourgouin_tw` (no wet points in step).

### Snowfall and Continuous DGZ / Ice-RH / Omega / Wet-Bulb SLR

When ECMWF AIFS publishes native snowfall water equivalent (`sf`), the pipeline uses `sf` directly; otherwise it falls back to `tp`. `snow_6h_in` applies a variable Snow-to-Liquid Ratio (`4:1` to `25:1`) from `compute_slr_dgz_profile`:

1. Interpolates `T`, ice-relative humidity (`RH_i`, using saturation vapor pressure over ice for `T < 0 C`), and vertical velocity omega (`w`, `925-400 hPa`) in `ln(p)` across 22 levels from `412.5` to `937.5 hPa` (`25 hPa` spacing).
2. DGZ thermal kernel (`f_dgz`): `1.0` across `-17 C` to `-13 C`, linearly tapering to `0.0` at `-19 C` and `-11 C`.
3. Ice-relative saturation weight (`f_sat`): `0.0` at `<= 80% RH_i` to `1.0` at `>= 95% RH_i`.
4. Lift weight (`f_lift`): `clip(-w / 0.15, 0, 1)` when `>= 3` omega levels are present; otherwise `1.0` with `n_eff` scaled by `0.7` and capped at `4.0`.
5. Base SLR from column-weighted effective temperature (`t_eff`): `8.5:1` at `-28 C`, `10.0:1` from `-18 C` to `-8 C`, down to `5.0:1` at `+2 C`, plus a quadratic DGZ boost `1.4 * n_eff + 0.32 * n_eff^2` (clamped `5:1` to `25:1`).
6. Low-level compaction (`1.0` at `Tw_sfc <= -1.5 C` to `0.75` at `>= +1.5 C`) and smooth surface wet-bulb cap (`25:1` at `Tw_sfc <= -3.0 C` down to `4:1` at `>= +3.0 C`), final clamp `4:1` to `25:1`.
7. Endpoint phase weighting (`prev_ptype` -> `ptype`):
   - Native `sf`: sleet-only damping (`0.5` if sleet at both endpoints, `0.85` if sleet at one endpoint, `1.0` otherwise).
   - `tp` fallback: `0.1` for mix/mix or dry-to-mix, `0.5` for snow/mix or snow/rain, `1.0` for pure snow, `0.0` for pure rain.
8. Fallback `t2m_fallback` (`< 3` common `T`/`q` pressure levels): linear 2m-temperature SLR ramp (`6:1` at `+2 C`, `9:1` at `-1 C`, `12:1` at `-6 C`, `16:1` at `-12 C`, `20:1` at `-18 C`).

`snow_method` tags written to `header.json` and `manifest.json`:

- `aifs_sf_dgz_tw_omega` / `aifs_sf_dgz_tw_no_omega` / `aifs_sf_t2m_fallback`
- `thermal_ptype_dgz_tw_omega` / `thermal_ptype_dgz_tw_no_omega` / `thermal_ptype_t2m_fallback`

## Binary Grid Format (`fNNN.bin.zip`, Schema v5)

Each 6-hour step archive under `docs/data/<cycle_id>/` contains `header.json` plus raw little-endian C-order arrays:

- `precip_6h_in.bin` (`float32le`, inches)
- `snow_6h_in.bin` (`float32le`, inches)
- `t2m_c.bin` (`float32le`, deg C)
- `thickness_dam.bin` (`float32le`, dam; 1000-500 hPa)
- `msl_hpa.bin` (`float32le`, hPa; optional)
- `ptype.bin` (`uint8`, `0..4`)
- `ptype_mix.bin` (`uint8`, `0=pure`, `1=transition/mixed`)

`manifest.json` records `schema_version: 5`, `has_thickness_dam`, `has_msl`, `has_native_sf`, `has_d2m`, `has_t925`, `has_t700`, `has_q_aloft`, `has_w_aloft`, `ptype_method`, and `snow_method`.

## Basemap, Controls, and Shortcuts

- **Boundaries**: `world-atlas` `countries-10m`, `us-atlas` `states-10m` and `counties-10m` (counties visible at zoom `>= 5`), and Natural Earth `ne_10m_lakes`, `ne_10m_coastline`, and `ne_10m_admin_1_states_provinces_lines` with automatic `50m` fallbacks where applicable.
- **Display Options**: Overlay opacity (`25%-100%`), `Smooth (Bilinear)` vs. `Grid Cells (Nearest)` rendering, `Eastern (EST / EDT)` vs. `UTC` timestamps, Dark/Light theme, pure-canvas `PNG` export (zero CORS taint), hover inspector readout, and `US` / `NE` region presets.
- **Keyboard Shortcuts**: `Space` (play/pause), `Left` / `Right` arrows (step 6h), `Esc` (close Help/Info modal).

## Repository Layout

- `scripts/fetch_aifs_pipeline_2.py`: Active byte-range ECMWF AIFS pipeline (schema v5).
- `scripts/generate_demo_data.py`: Local synthetic data generator (legacy schema v2 preview).
- `docs/index.html`: Self-contained Leaflet + canvas viewer (inline `ThicknessCanvasLayer`, Help/Info modals, legends, PNG exporter).
- `docs/js/thickness_contours.js`: Standalone ES module marching-squares 1000-500 hPa thickness renderer matching `docs/index.html`.
- `docs/js/thickness-integration.js`: Standalone ES module toggle helper for `#pill-thickness` and `#toggle-thickness-dam`.
- `docs/synoptic-thickness-toggle.snippet.html`: Reference markup for the `1000-500 hPa Thickness` checkbox (already embedded in `docs/index.html`).
- `.github/workflows/update_aifs_2.yml`: Scheduled (`15 7,8,19,20 * * *` UTC) fetch, commit, and GitHub Pages deploy workflow.

## CLI Usage

```bash
pip install -r requirements.txt
python scripts/fetch_aifs_pipeline_2.py --cycle auto --min-interval 0.35 --keep-per-cycle 1
```

Key flags:

- `--docs-dir`: Output GitHub Pages directory (default: `docs`).
- `--cycle {auto,00,12}`: Target model cycle.
- `--date YYYY-MM-DD`: Optional UTC date override (requires `--cycle 00` or `12`).
- `--min-interval`: Minimum delay in seconds between sequential HTTP range requests (default: `0.35`).
- `--max-retries`: Max retries on `429`/`503`/`5xx` responses (default: `5`).
- `--keep-per-cycle`: Number of newest runs retained per `00Z`/`12Z` cycle (default: `1`).
- `--force`: Re-fetch even when `cycle_id` already exists in `manifest.json`.
- `--dry-run`: Probe step/message availability without downloading GRIB payloads.

## Data Sources and Attribution

- Forecast grids: ECMWF Open Data (`aifs-single`, 0.25 deg, CC-BY-4.0) via ECMWF, AWS, and GCS mirrors.
- Cartographic vectors: Natural Earth (`10m` with `50m` fallback) and US Census Bureau (`us-atlas` / `world-atlas`).
