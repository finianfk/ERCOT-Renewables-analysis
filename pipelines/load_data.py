"""
Load the ERCOT hourly dataset as a pandas DataFrame.

In a script in this folder:

    from load_data import load_panel
    df = load_panel()                                    # everything, 2018-2025
    df = load_panel(start=2021, end=2024)                # a range of years
    df = load_panel(groups=["load", "generation"])       # only some columns
    df = load_panel(index="local")                       # indexed by Texas local time
    df = load_panel(capacity=False)                      # without installed capacity columns
    df = load_panel(weather=False)                       # without NOAA weather columns
    cap = load_capacity()                                # monthly installed capacity table

From a notebook in another folder, add this folder to the path first:

    import sys; sys.path.insert(0, "../pipelines")   # from notebooks/
    from load_data import load_panel

Run `python load_data.py` for a quick summary of what's in the data.

If data/final/hourly_panel.parquet doesn't exist yet, load_panel() runs
ercot_pipeline.py to build it (this downloads ~700 MB the first time).
Likewise, the capacity table is built by capacity_pipeline.py (~100 MB)
and the weather table by weather_pipeline.py (~160 MB).
"""

import subprocess
import sys
from pathlib import Path


import pandas as pd

ROOT = Path(__file__).resolve().parent          # pipelines/
DATA = ROOT.parent / "data"                  # data/raw, data/processed, data/final
PANEL = DATA / "final" / "hourly_panel.parquet"
PROCESSED = DATA / "processed"
CAPACITY = PROCESSED / "ercot_capacity_monthly.parquet"
WEATHER = PROCESSED / "noaa_weather_hourly.parquet"

TIME_COLS = ["hour_ending_utc", "hour_ending_local", "date_local", "hour_ending",
             "year", "month", "day_of_week"]

# Column groups, matched by name prefix (see README.md for each column).
GROUPS = {
    "load": lambda c: c.startswith("load_"),
    "generation": lambda c: c.startswith("gen_") or c in ("net_load_mw", "fuelmix_intervals"),
    "eia": lambda c: c.startswith("eia_"),
    "capacity": lambda c: c.startswith(("cap_", "cf_")),
    "weather": lambda c: c.startswith(("temp_", "dewpoint_", "wind_ercot", "cdh_", "hdh_"))
                         or c == "n_stations",
}

SOURCES = {
    "load": "ercot_load_hourly.parquet",
    "fuelmix": "ercot_fuelmix_hourly.parquet",
    "eia930": "eia930_ercot_hourly.parquet",
    "generators": "eia860m_ercot_generators.parquet",
    "generators_zoned": "ercot_generators_zoned.parquet",   # + weather zone (geo_pipeline.py)
    "county_zones": "ercot_county_zones.parquet",           # Texas county -> weather zone
    "weather": "noaa_weather_hourly.parquet",               # hourly zone + ERCOT-wide weather
    "weather_stations": "noaa_station_hourly.parquet",      # hour x station (weather_pipeline.py)
    "station_list": "noaa_stations.parquet",                # NOAA stations: zone, lat/lon, coverage
}
ZONES = PROCESSED / "ercot_weather_zones.parquet"


def build_if_missing():
    """Run the pipelines if their outputs haven't been built yet."""
    if not PANEL.exists():
        print("data/final/hourly_panel.parquet not found -- running ercot_pipeline.py ...")
        subprocess.run([sys.executable, str(ROOT / "ercot_pipeline.py")], check=True)
    if not CAPACITY.exists():
        print("capacity table not found -- running capacity_pipeline.py ...")
        subprocess.run([sys.executable, str(ROOT / "capacity_pipeline.py")], check=True)
    if not WEATHER.exists():
        print("weather table not found -- running weather_pipeline.py ...")
        subprocess.run([sys.executable, str(ROOT / "weather_pipeline.py")], check=True)


def load_capacity(long=False):
    """Return monthly installed capacity in ERCOT (EIA-860M), nameplate MW.

    long=False: one row per month with cap_<category>_mw columns.
    long=True:  one row per month x category, including net summer and
                net winter capacity and the number of generators.
    """
    build_if_missing()
    name = "ercot_capacity_monthly_long.parquet" if long else CAPACITY.name
    return pd.read_parquet(PROCESSED / name)


def add_capacity(df):
    """Attach each hour's monthly installed capacity and capacity factors.

    Capacity is matched on local year and month. Capacity factor (cf_) is
    generation / installed nameplate capacity, from 0 to about 1.
    """
    cap = load_capacity().drop(columns="month").rename(columns={"month_num": "month"})
    df = df.merge(cap, on=["year", "month"], how="left")
    for fuel in ["wind", "solar", "wind_solar", "nuclear", "coal", "gas_cc"]:
        if f"gen_{fuel}_mw" in df.columns:
            df[f"cf_{fuel}"] = df[f"gen_{fuel}_mw"] / df[f"cap_{fuel}_mw"]
    return df


def load_panel(start=None, end=None, groups=None, columns=None, index=None,
               capacity=True, weather=True):
    """Return the merged hourly panel.

    start, end : int, optional
        First and last year to keep (inclusive, local time).
    groups : list of str, optional
        Column groups to keep: "load", "generation", "eia", "capacity", "weather".
        Time columns are always included. Default: all columns.
    columns : list of str, optional
        Extra individual columns to keep (combined with `groups`).
    index : {None, "utc", "local"}
        None keeps a plain 0..n index. "utc" or "local" sets the
        hour-ending timestamp as the index, which is handy for
        resampling (e.g. df.resample("D").max()).
    capacity : bool
        Add monthly installed capacity (cap_*) and capacity factor (cf_*)
        columns from EIA-860M. Default True.
    weather : bool
        Add NOAA hourly weather (temp_*_f, dewpoint_*_f, wind_ercot_mph,
        cdh_ercot, hdh_ercot, n_stations), joined on hour_ending_utc. Default True.
    """
    build_if_missing()
    df = pd.read_parquet(PANEL)
    if capacity:
        df = add_capacity(df)
    if weather:
        df = df.merge(pd.read_parquet(WEATHER), on="hour_ending_utc", how="left")

    if start is not None:
        df = df[df["year"] >= start]
    if end is not None:
        df = df[df["year"] <= end]

    if groups is not None or columns is not None:
        unknown = set(groups or []) - set(GROUPS)
        if unknown:
            raise ValueError(f"unknown group(s) {sorted(unknown)}; choose from {list(GROUPS)}")
        keep = [c for c in df.columns if c in TIME_COLS
                or any(GROUPS[g](c) for g in groups or [])
                or c in (columns or [])]
        df = df[keep]

    df = df.assign(date_local=pd.to_datetime(df["date_local"]))
    if index == "utc":
        df = df.set_index("hour_ending_utc")
    elif index == "local":
        df = df.set_index("hour_ending_local")
    elif index is not None:
        raise ValueError('index must be None, "utc" or "local"')
    else:
        df = df.reset_index(drop=True)
    return df


def load_source(name):
    """Return one cleaned source table before merging: "load", "fuelmix",
    "eia930", "generators" (one row per ERCOT generator), "generators_zoned",
    "county_zones", "weather" (hourly), "weather_stations" (hour x station)
    or "station_list" (one row per NOAA station)."""
    if name not in SOURCES:
        raise ValueError(f"choose from {list(SOURCES)}")
    build_if_missing()
    if name in ("generators_zoned", "county_zones"):
        build_geo_if_missing()
    return pd.read_parquet(PROCESSED / SOURCES[name])


def build_geo_if_missing():
    if not ZONES.exists():
        print("weather zone shapes not found -- running geo_pipeline.py ...")
        subprocess.run([sys.executable, str(ROOT / "geo_pipeline.py")], check=True)


def load_zones(outline=False):
    """Return ERCOT's 8 weather zones as a GeoDataFrame (needs geopandas).

    Columns: zone (matches load_<zone>_mw), zone_name, load_column,
    area_km2, n_counties, geometry. Projection: EPSG:3083 (Texas Albers).
    outline=True returns (zones, texas) so non-ERCOT parts of Texas can be
    drawn underneath in grey.
    """
    import geopandas as gpd
    build_if_missing()
    build_geo_if_missing()
    zones = gpd.read_parquet(ZONES)
    if outline:
        return zones, gpd.read_parquet(PROCESSED / "texas_outline.parquet")
    return zones


def load_counties():
    """Return Texas's 254 counties with population as a GeoDataFrame (needs geopandas).

    Columns: county_fips, county, zone / zone_name (None = outside ERCOT),
    pop_2020 ... pop_2025 (Census July 1 estimates), land_km2, density_2025
    (people per km2), geometry. Projection: EPSG:3083, same as load_zones().
    Built by population_pipeline.py.
    """
    import geopandas as gpd
    path = PROCESSED / "tx_county_population.parquet"
    if not path.exists():
        build_geo_if_missing()
        print("county population not found -- running population_pipeline.py ...")
        subprocess.run([sys.executable, str(ROOT / "population_pipeline.py")], check=True)
    return gpd.read_parquet(path)


def describe_panel(df):
    """Print a short overview of the panel."""
    print(f"{len(df):,} hours x {df.shape[1]} columns  "
          f"({df['hour_ending_local'].min()} to {df['hour_ending_local'].max()})\n")
    for name, test in GROUPS.items():
        cols = [c for c in df.columns if test(c)]
        print(f"{name:<11} {len(cols):>2} columns: {', '.join(cols)}")
    print("\nYearly peak load and average wind + solar (MW):")
    print(df.groupby("year").agg(peak_load_mw=("load_ercot_mw", "max"),
                                 avg_wind_solar_mw=("gen_wind_solar_mw", "mean")).round(0).to_string())
    df.head(5)


if __name__ == "__main__":
    describe_panel(load_panel())
