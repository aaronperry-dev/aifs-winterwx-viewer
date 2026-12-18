# Third-party sources and licenses

- Leaflet 1.9.4 (BSD-2-Clause): https://github.com/Leaflet/Leaflet/tree/v1.9.4
  - https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js
  - https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.css
  - images from the same distribution
- fflate 0.8.2 (MIT): https://github.com/101arrowz/fflate/tree/0.8.2
  - https://cdn.jsdelivr.net/npm/fflate@0.8.2/umd/index.js
- topojson-client 3.1.0 (ISC, asset preparation only): https://github.com/topojson/topojson-client
  - https://cdn.jsdelivr.net/npm/topojson-client@3.1.0/dist/topojson-client.min.js
- World Atlas 2.0.2 (ISC distribution; Natural Earth public-domain geographic data):
  - https://cdn.jsdelivr.net/npm/world-atlas@2.0.2/countries-10m.json (save as countries.json)
- US Atlas 3.0.1 (ISC distribution; US Census Bureau public geographic data):
  - https://cdn.jsdelivr.net/npm/us-atlas@3.0.1/states-10m.json (save as states.json)
  - https://cdn.jsdelivr.net/npm/us-atlas@3.0.1/counties-10m.json (save as counties.json)
- Natural Earth 1:10m (public domain, https://www.naturalearthdata.com/about/terms-of-use/):
  - https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_lakes.geojson (lakes.json)
  - https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_coastline.geojson (coast.json)
  - https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_1_states_provinces_lines.geojson (admin1.json)

Basemap artifacts downloaded December 18, 2026 and clipped/simplified for a North American domain. They are committed static assets, independent of the weather pipeline.
Forecast data source: ECMWF AIFS Single open data, CC-BY-4.0 (https://creativecommons.org/licenses/by/4.0/); the legacy seed and test fixture are processed subsets, not original raw GRIB2. Attribution is retained on the viewer.
