import os
import datetime
import numpy as np
import xarray as xr
import matplotlib.pyplot as plt
import matplotlib.colors as mcolors
import cartopy.crs as ccrs
import cartopy.feature as cfeature
from cartopy.io import shapereader
from ecmwf.opendata import Client
from scipy.ndimage import gaussian_filter

# --- Configuration ---
DOMAIN = [-85.0, -64.0, 38.0, 50.0]  # [lon_min, lon_max, lat_min, lat_max] (US Northeast / Great Lakes)
STEPS = list(range(6, 78, 6))        # 6h to 72h forecast in 6-hour increments
OUTPUT_PATH = "docs/latest_snowfall.png"
TMP_SFC = "aifs_sfc.grib2"
TMP_PL = "aifs_pl.grib2"

os.makedirs("docs", exist_ok=True)


def fetch_aifs_data():
    """Download latest AIFS Open Data surface and pressure-level fields."""
    client = Client(source="ecmwf", model="aifs-single", resol="0p25")

    print("Fetching AIFS surface data (tp, 2t)...")
    res_sfc = client.retrieve(
        stream="oper",
        type="fc",
        step=STEPS,
        levtype="sfc",
        param=["tp", "2t"],
        target=TMP_SFC,
    )

    print("Fetching AIFS pressure-level data (t, z at 850 hPa, 1000 hPa, 500 hPa)...")
    client.retrieve(
        stream="oper",
        type="fc",
        step=STEPS,
        levtype="pl",
        levelist=[1000, 850, 500],
        param=["t", "z"],
        target=TMP_PL,
    )
    return res_sfc.datetime


def compute_snowfall(sfc_path, pl_path):
    """De-accumulate precipitation, classify p-type as snow, and apply variable SLR."""
    ds_sfc = xr.open_dataset(sfc_path, engine="cfgrib")
    ds_pl = xr.open_dataset(pl_path, engine="cfgrib")

    # Subset to domain (+ slight padding for smooth contouring)
    lon_min, lon_max, lat_min, lat_max = DOMAIN
    pad = 2.0
    # Note: ECMWF latitudes are typically descending (90 to -90)
    ds_sfc = ds_sfc.sel(
        latitude=slice(lat_max + pad, lat_min - pad),
        longitude=slice(lon_min - pad, lon_max + pad),
    )
    ds_pl = ds_pl.sel(
        latitude=slice(lat_max + pad, lat_min - pad),
        longitude=slice(lon_min - pad, lon_max + pad),
    )

    # Convert units
    tp_mm = ds_sfc["tp"] * 1000.0  # meters -> mm (kg/m^2)
    t2m_c = ds_sfc["t2m"] - 273.15
    t850_c = ds_pl["t"].sel(isobaricInhPa=850) - 273.15

    # Geopotential (m^2/s^2) -> Geopotential Height (m) for 1000-500 hPa thickness
    g = 9.80665
    z1000 = ds_pl["z"].sel(isobaricInhPa=1000) / g
    z500 = ds_pl["z"].sel(isobaricInhPa=500) / g
    thickness_1000_500 = z500 - z1000

    # De-accumulate 6-hourly precipitation
    tp_step = tp_mm.diff(dim="step", label="upper")
    # Prepend the very first step (0 -> 6h)
    first_step = tp_mm.isel(step=0).expand_dims("step")
    tp_6h = xr.concat([first_step, tp_step], dim="step").clip(min=0.0)

    # Align temperature/thickness to the same step coordinates
    t2m_c = t2m_c.sel(step=tp_6h.step)
    t850_c = t850_c.sel(step=tp_6h.step)
    thickness = thickness_1000_500.sel(step=tp_6h.step)

    # Precipitation type mask (snow vs. rain/mix)
    is_snow = (t2m_c <= 1.5) & (t850_c <= 0.0) & (thickness <= 5400.0)

    # Simple temperature-dependent Snow-to-Liquid Ratio (SLR)
    # 8:1 near freezing, ramping up to 15:1 in colder air
    slr = xr.where(
        t2m_c < -8.0, 15.0,
        xr.where(t2m_c < -2.0, 12.0, 8.0)
    )

    # 6-hour liquid equivalent -> snowfall in inches (1 mm = 0.0393701 in)
    snow_6h_in = xr.where(is_snow, tp_6h * slr * 0.0393701, 0.0)
    total_snow_in = snow_6h_in.sum(dim="step")

    # Gentle Gaussian smoothing to reduce 0.25° grid-boxiness without eroding peaks
    total_snow_smooth = gaussian_filter(total_snow_in.values, sigma=0.7)

    return ds_sfc["longitude"].values, ds_sfc["latitude"].values, total_snow_smooth


def plot_snow_map(lons, lats, snow_in, init_time):
    """Render cartographically styled snowfall map."""
    lon_min, lon_max, lat_min, lat_max = DOMAIN
    central_lon = (lon_min + lon_max) / 2.0
    central_lat = (lat_min + lat_max) / 2.0

    proj = ccrs.LambertConformal(
        central_longitude=central_lon,
        central_latitude=central_lat,
        standard_parallels=(lat_min + 2, lat_max - 2),
    )

    fig = plt.figure(figsize=(12, 8.5), dpi=180, facecolor="#FFFFFF")
    ax = fig.add_subplot(1, 1, 1, projection=proj)
    ax.set_extent(DOMAIN, crs=ccrs.PlateCarree())

    # 1. Subtle Basemap (Figure-Ground separation)
    ax.add_feature(cfeature.LAND.with_scale("50m"), facecolor="#F7F8FA", edgecolor="none", zorder=0)
    ax.add_feature(cfeature.OCEAN.with_scale("50m"), facecolor="#E3EDF2", edgecolor="none", zorder=0)
    ax.add_feature(cfeature.LAKES.with_scale("50m"), facecolor="#E3EDF2", edgecolor="#6C8EA4", linewidth=0.5, zorder=2)

    # 2. Snowfall Thematic Layer (Perceptual blue -> purple -> magenta palette)
    levels = [0.1, 1, 2, 4, 6, 8, 12, 18, 24, 36]
    colors = [
        "#E1F0FA",  # 0.1 - 1"
        "#B9DCF5",  # 1 - 2"
        "#7FB8E8",  # 2 - 4"
        "#3E8ED0",  # 4 - 6"
        "#1E5FA6",  # 6 - 8"
        "#143A78",  # 8 - 12"
        "#5E3C99",  # 12 - 18"
        "#9E2A8B",  # 18 - 24"
        "#D84B7E",  # 24 - 36"
    ]
    cmap = mcolors.ListedColormap(colors)
    cmap.set_over("#6B0F3B")
    norm = mcolors.BoundaryNorm(levels, ncolors=cmap.N, clip=False)

    cf = ax.contourf(
        lons, lats, snow_in,
        levels=levels,
        cmap=cmap,
        norm=norm,
        extend="max",
        transform=ccrs.PlateCarree(),
        alpha=0.88,
        zorder=3,
    )

    # 3. Administrative Boundaries Hierarchy (drawn ABOVE filled contours for crispness)
    # US Counties (lowest weight)
    counties_shp = shapereader.natural_earth(resolution="10m", category="cultural", name="admin_2_counties")
    counties_reader = shapereader.Reader(counties_shp)
    ax.add_geometries(
        counties_reader.geometries(),
        ccrs.PlateCarree(),
        facecolor="none",
        edgecolor="#9AA5B1",
        linewidth=0.3,
        linestyle="-",
        alpha=0.75,
        zorder=4,
    )

    # Coastlines (re-stroked lightly above contours)
    ax.add_feature(cfeature.COASTLINE.with_scale("50m"), edgecolor="#5D7D92", linewidth=0.55, zorder=5)

    # States / Provinces (medium weight)
    states = cfeature.NaturalEarthFeature(
        category="cultural",
        name="admin_1_states_provinces_lines",
        scale="50m",
        facecolor="none",
    )
    ax.add_feature(states, edgecolor="#4A5568", linewidth=0.75, zorder=6)

    # International Borders (highest weight)
    ax.add_feature(cfeature.BORDERS.with_scale("50m"), edgecolor="#1F2933", linewidth=1.2, zorder=7)

    # 4. Colorbar (horizontal below map)
    cbar = fig.colorbar(
        cf, ax=ax, orientation="horizontal",
        fraction=0.042, pad=0.04, aspect=38, ticks=levels,
    )
    cbar.set_label("Accumulated Snowfall (inches, variable SLR)", fontsize=10, color="#334E68", fontweight="semibold")
    cbar.ax.tick_params(labelsize=9, colors="#486581")
    cbar.outline.set_edgecolor("#CBD2D9")
    cbar.outline.set_linewidth(0.6)

    # 5. Frame & Typography
    for spine in ax.spines.values():
        spine.set_edgecolor("#9FB3C8")
        spine.set_linewidth(0.8)

    valid_end = init_time + datetime.timedelta(hours=max(STEPS))
    fig.text(
        0.06, 0.94,
        "ECMWF AIFS 72-Hour Accumulated Snowfall",
        fontsize=15, fontweight="bold", color="#102A43",
    )
    fig.text(
        0.06, 0.905,
        f"Init: {init_time.strftime('%Y-%m-%d %H:%M UTC')}  |  Valid through: {valid_end.strftime('%Y-%m-%d %H:%M UTC')}  |  P-type: 2m T <= 1.5 C, 850 hPa T <= 0 C, 1000-500 hPa <= 540 dam",
        fontsize=9.5, color="#486581",
    )
    fig.text(
        0.94, 0.015,
        "Data: ECMWF Open Data (AIFS Single, 0.25 deg, CC-BY-4.0)  |  Boundaries: Natural Earth",
        fontsize=7.5, color="#7B8794", ha="right",
    )

    plt.subplots_adjust(left=0.05, right=0.95, top=0.88, bottom=0.09)
    plt.savefig(OUTPUT_PATH, dpi=180)
    plt.close(fig)
    print(f"Saved map to {OUTPUT_PATH}")


if __name__ == "__main__":
    init_dt = fetch_aifs_data()
    lons, lats, snow_grid = compute_snowfall(TMP_SFC, TMP_PL)
    plot_snow_map(lons, lats, snow_grid, init_dt)
