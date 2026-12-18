# AIFS Winter Weather Viewer (`aifs-winterwx-viewer`)

Live site: **https://aaronperry-dev.github.io/aifs-winterwx-viewer/**

Automated Python + GitHub Actions pipeline and single-file interactive viewer (`docs/index.html`) for **ECMWF AIFS Single (0.25°)** operational **00Z** and **12Z** cycles out to **F+240h** (schema v2).

## Repository Structure

```text
aifs-winterwx-viewer/
├── .github/workflows/update_aifs.yml   # Fetch 00Z/12Z data, commit docs/data/, deploy Pages
├── docs/
│   ├── .nojekyll                       # Skip Jekyll build on GitHub Pages
│   ├── index.html                      # Single self-contained Leaflet + fflate viewer
│   └── data/manifest.json              # Cycle & step index (updated by Actions)
├── scripts/
│   ├── fetch_aifs_pipeline.py          # Rate-limited HTTP byte-range fetcher + ecCodes + .bin.zip writer
│   └── generate_demo_data.py           # Optional offline synthetic generator (schema v2) for local testing
├── .gitignore
├── requirements.txt
└── README.md
```

## Schema v2 Products & Pipeline

* **Required GRIB2 fields:** `tp`, `2t`, `850 t`, `1000 z`, and `500 z` (fetched sequentially via HTTP byte-range requests with ECMWF → AWS → GCS mirror fallback).
* **Optional GRIB2 fields (probed from `.index`):** `msl` (4 hPa MSLP isobars and H/L centers), `925 t` and `700 t` (elevated warm-nose detection), and native `sf`.
* **Per-step `.bin.zip` arrays:** `precip_6h_in`, `snow_6h_in`, `t2m_c`, `ptype` (`0=none`, `1=rain`, `2=snow`, `3=sleet`, `4=freezing_rain`), and optional `msl_hpa`.
* **Viewer controls:** 6-hour averaged precipitation type (with MSLP contours and H/L centers on by default), rolling **6h / 12h / 24h** snowfall and total precipitation accumulations, per-product MSLP and H/L toggles, and dark mode.

## GitHub Setup Checklist

1. Create repository **`aifs-winterwx-viewer`** under `aaronperry-dev` and push these files to `main`.
2. **Settings → Pages → Build and deployment → Source:** select **GitHub Actions** *(recommended—the workflow deploys `docs/` directly via `actions/deploy-pages` right after committing new data, avoiding cases where `GITHUB_TOKEN` pushes don't trigger a branch-based rebuild).*
3. **Settings → Actions → General → Workflow permissions:** enable **Read and write permissions** so the `fetch-and-commit` job can push updated `docs/data/` files back to `main` (which keeps the other 00Z/12Z cycle persisted between runs).
4. Open the **Actions** tab, select **Update & Deploy AIFS WinterWx Viewer**, and click **Run workflow** (`cycle: auto`) for the initial fetch and deploy.

After setup, the workflow:
* Runs on schedule at **07:15, 08:15, 19:15, and 20:15 UTC** (skipping already-fetched cycles via `manifest.json`, and skipping Pages redeployment when no new cycle is committed).
* Redeploys Pages immediately (without re-fetching ECMWF data) whenever you push edits to `docs/index.html`, `docs/.nojekyll`, or `.github/workflows/update_aifs.yml`.
* Supports manual **Run workflow** overrides (`cycle`: `auto`/`00`/`12`, optional `date`: `YYYY-MM-DD`, `force`: re-download). Note that `--date` requires selecting `00` or `12`.

## Storage & Git History Note

Only the newest `00Z` and newest `12Z` cycles are kept on disk in `docs/data/` (`--keep-per-cycle 1`; ~3.25 MB total for the two synthetic demo cycles, real AIFS sizes vary with storm coverage), keeping the live GitHub Pages site well under GitHub's 1 GB limit. Because `git` stores historical versions of committed `.bin.zip` files, the repo's `.git` history grows gradually over time; if desired later, you can periodically squash/re-init history or swap branch commits for Actions cache/artifact storage.

## Local Preview (Optional Offline Demo)

```bash
pip install numpy
python scripts/generate_demo_data.py
python -m http.server -d docs 8000
```

Open `http://localhost:8000` in your browser (`Space` to play/pause, Left/Right arrows to step through `F+006`–`F+240`).
