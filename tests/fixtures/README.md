# Browser and regression data

`data/` contains one real ECMWF AIFS schema-v7 F+006 sample from 2026-12-18 12Z.
`legacy/data/` contains F+006 and F+012 for each of the original 2026-12-18
00Z (v4) and 12Z (v5) seed forecasts, with manifests restricted to those steps.
All are test subsets, not full forecast runs or publishable forecasts. The
underlying ECMWF AIFS data is licensed CC-BY-4.0. The regression checks frame
integrity, mixed phase, compatibility, product/window changes and PNG export.
