# AIFS Winter Weather Viewer — v4 (1000-500 dam Toggle + Contours)

Extract at your repository root:

- scripts/fetch_aifs_pipeline_2.py — Packs thickness_dam.bin (schema_version 4).
- docs/js/thickness_contours.js — Marching-squares 1000-500 hPa thickness contour renderer.
- docs/js/thickness-integration.js — Adds the 1000-500 dam pill button and syncs it with #toggle-thickness-dam.
- docs/synoptic-thickness-toggle.snippet.html — Checkbox markup to place under SYNOPTIC OVERLAYS in docs/index.html.
- .github/workflows/update_aifs_2.yml — GitHub Actions workflow.
