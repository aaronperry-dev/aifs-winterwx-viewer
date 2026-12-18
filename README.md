# AIFS Winter Weather Viewer — Birk et al. (2021) Update

Extract at your repository root:

- `scripts/fetch_aifs_pipeline_2.py` — Updated AIFS byte-range pipeline using Birk et al. (2021)-style wet-bulb energy integration (`ME_Tw` / `RE_Tw`) and `ptype_mix` flags.
- `.github/workflows/update_aifs_2.yml` — Workflow updated to invoke `scripts/fetch_aifs_pipeline_2.py` and watch `.github/workflows/update_aifs_2.yml`.
