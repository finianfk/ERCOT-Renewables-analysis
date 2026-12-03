"""
NOAA hourly weather for ERCOT -- Stage 3.

Downloads hourly station observations from NOAA's Global Historical
Climatology Network - hourly (GHCNh) for two airport stations in each of
ERCOT's 8 weather zones (three in Far West), cleans them, and builds an hourly weather table
keyed on `hour_ending_utc` (the same key as the hourly panel).

Usage (from this folder):
    python weather_pipeline.py                  # 2018-2025
    python weather_pipeline.py --start 2019 --end 2024
    python weather_pipeline.py --force-download

Outputs:
    raw/noaa_ghcnh/                          one parquet per station-year, as downloaded
    processed/noaa_station_hourly.parquet    long: hour x station (temp, dew point, wind)
    processed/noaa_stations.parquet          station list: zone, ID, name, lat/lon, elevation
    processed/noaa_weather_hourly.parquet    wide: one row per hour, zone + ERCOT-wide columns
    final/weather_quality_report.txt         coverage, gaps and sanity checks

Method:
    1. Keep observations that passed NOAA's quality checks and are physically
       plausible.
    2. Average all observations within each hour into "hour ending" UTC slots:
       a reading at 13:53 UTC belongs to the hour ending 14:00 UTC. Airports
       report at :53 past each hour (METAR) and some at :00 (synoptic).
    3. Fill gaps of up to 3 hours per station by linear interpolation; longer
       gaps stay missing.
    4. Zone value = mean of that zone's stations available that hour.
    5. ERCOT-wide value = average of zones weighted by each zone's share of ERCOT
       load in that year (so Houston and Dallas count more than the Panhandle).
       Weights are renormalized over zones with data in that hour.
"""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from ercot_pipeline import download

ROOT = Path(__file__).resolve().parent          # pipelines/
DATA = ROOT.parent / "data"                  # data/raw, data/processed, data/final
RAW = DATA / "raw" / "noaa_ghcnh"
PROCESSED = DATA / "processed"
FINAL = DATA / "final"

GHCNH_URL = ("https://www.ncei.noaa.gov/oa/global-historical-climatology-network/"
             "hourly/access/by-year/{year}/parquet/GHCNh_{station}_{year}.parquet")

# Two major-airport stations per ERCOT weather zone (zone names match the
# load_<zone>_mw columns in the hourly panel).
STATIONS = {
    "coast":         {"USW00012960": "Houston Intercontinental", "USW00012918": "Houston Hobby"},
    "east":          {"USW00013972": "Tyler Pounds Field", "USW00093987": "Lufkin Angelina Co"},
    # Far West has a third station: Wink's coverage drops to ~38% in 2025.
    "far_west":      {"USW00023023": "Midland International", "USW00023040": "Wink",
                      "USW00003031": "Odessa Schlemeyer Field"},
    "north":         {"USW00013966": "Wichita Falls", "USW00093955": "Paris"},
    "north_central": {"USW00003927": "Dallas/Fort Worth International", "USW00013959": "Waco Regional"},
    "south":         {"USW00012924": "Corpus Christi International", "USW00012919": "Brownsville"},
    "south_central": {"USW00013904": "Austin Bergstrom", "USW00012921": "San Antonio International"},
    "west":          {"USW00013962": "Abilene Regional", "USW00023034": "San Angelo"},
}

# NOAA quality codes that mean the value passed checks (ISD-style source codes,
# plus "A" = flagged as suspect but accepted). Anything else is dropped.
GOOD_QC = {"0", "1", "4", "5", "9", "A"}
VARIABLES = {"temperature": "temp_c", "dew_point_temperature": "dewpoint_c",
             "wind_speed": "wind_ms"}
PLAUSIBLE = {"temp_c": (-30, 50), "dewpoint_c": (-40, 35), "wind_ms": (0, 60)}
MAX_GAP_HOURS = 3


def c_to_f(c):
    return c * 9 / 5 + 32


# ---------------------------------------------------------------- download

def fetch_station_year(station, year, force):
    url = GHCNH_URL.format(station=station, year=year)
    dest = RAW / str(year) / Path(url).name
    try:
        return download(url, dest, force)
    except requests.HTTPError as e:
        print(f"  {station} {year}: not available ({e.response.status_code})")
        return None


# ------------------------------------------------------------------ parse

def parse_station_year(path):
    """Raw GHCNh observations -> quality-filtered readings at UTC timestamps."""
    cols = ["DATE"] + [c for v in VARIABLES for c in (v, f"{v}_Quality_Code")]
    raw = pd.read_parquet(path)
    raw = raw[[c for c in cols if c in raw.columns]]
    out = pd.DataFrame({"time_utc": pd.to_datetime(raw["DATE"], utc=True)})
    for src, dst in VARIABLES.items():
        if src not in raw.columns:
            out[dst] = np.nan
            continue
        value = pd.to_numeric(raw[src], errors="coerce")
        qc = raw[f"{src}_Quality_Code"].astype(str).str.strip()
        ok = qc.isin(GOOD_QC) | raw[f"{src}_Quality_Code"].isna()
        lo, hi = PLAUSIBLE[dst]
        out[dst] = value.where(ok & value.between(lo, hi))
    return out


def to_hourly(obs, start, end):
    """Readings -> one row per hour ending (UTC), short gaps interpolated."""
    obs = obs.assign(hour_ending_utc=obs["time_utc"].dt.ceil("h"))
    hourly = obs.groupby("hour_ending_utc")[list(VARIABLES.values())].mean()
    full = pd.date_range(start, end, freq="h", tz="UTC", name="hour_ending_utc")
    hourly = hourly.reindex(full)
    n_observed = hourly["temp_c"].notna()
    hourly = hourly.interpolate(method="time", limit=MAX_GAP_HOURS, limit_area="inside")
    hourly["temp_interpolated"] = hourly["temp_c"].notna() & ~n_observed
    return hourly


# ---------------------------------------------------------------- combine

def load_weights(years):
    """Each zone's share of ERCOT load by year, from the processed load table."""
    path = PROCESSED / "ercot_load_hourly.parquet"
    if not path.exists():
        raise FileNotFoundError("run ercot_pipeline.py first (needs processed/ercot_load_hourly.parquet)")
    load = pd.read_parquet(path)
    load["year"] = (load["hour_ending_utc"] - pd.Timedelta(hours=1)).dt.tz_convert("America/Chicago").dt.year
    zones = [f"load_{z}_mw" for z in STATIONS]
    totals = load.groupby("year")[zones].sum()
    shares = totals.div(totals.sum(axis=1), axis=0)
    shares.columns = list(STATIONS)
    return shares.reindex(years).ffill().bfill()


def build_wide(station_hourly, weights):
    """Station rows -> zone averages and the load-weighted ERCOT average."""
    zone = (station_hourly.groupby(["hour_ending_utc", "zone"])[["temp_c", "dewpoint_c", "wind_ms"]]
            .mean().unstack("zone"))
    wide = pd.DataFrame(index=zone.index)
    for z in STATIONS:
        wide[f"temp_{z}_f"] = c_to_f(zone[("temp_c", z)])
        wide[f"dewpoint_{z}_f"] = c_to_f(zone[("dewpoint_c", z)])

    # Year of the hour's start in local time, the same convention as the panel.
    year = (wide.index - pd.Timedelta(hours=1)).tz_convert("America/Chicago").year
    w = weights.loc[year].set_axis(wide.index)
    for var in ("temp", "dewpoint"):
        vals = wide[[f"{var}_{z}_f" for z in STATIONS]].set_axis(list(STATIONS), axis=1)
        wt = w.where(vals.notna())
        wide[f"{var}_ercot_f"] = (vals * wt).sum(axis=1, min_count=1) / wt.sum(axis=1)
    wide["wind_ercot_mph"] = (zone["wind_ms"].mean(axis=1) * 2.23694)

    # Degree-hours: how far above 65°F (cooling) or below it (heating). Standard
    # load-modeling transform of temperature, using the U-shaped load response.
    wide["cdh_ercot"] = (wide["temp_ercot_f"] - 65).clip(lower=0)
    wide["hdh_ercot"] = (65 - wide["temp_ercot_f"]).clip(lower=0)
    wide["n_stations"] = station_hourly.groupby("hour_ending_utc")["temp_c"].count()
    return wide.reset_index()


# ------------------------------------------------------------ validation

def quality_report(station_hourly, wide, weights):
    lines = ["NOAA GHCNh weather for ERCOT -- data quality report", "=" * 52, ""]
    lines.append("Stations (zone, ID, name) and share of hours with a temperature value:")
    cov = station_hourly.groupby(["zone", "station", "name"]).agg(
        coverage=("temp_c", lambda s: s.notna().mean()),
        interpolated=("temp_interpolated", "mean"))
    lines.append(cov.round(3).to_string())

    lines.append("\nZone load weights by year (share of ERCOT load):")
    lines.append(weights.round(3).to_string())

    lines.append(f"\nHours: {len(wide):,}. Hours missing ERCOT-wide temperature: "
                 f"{wide['temp_ercot_f'].isna().sum()}")
    zone_missing = wide[[f"temp_{z}_f" for z in STATIONS]].isna().sum()
    lines.append("Hours missing each zone's temperature:\n" + zone_missing.to_string())

    local = wide.assign(t=wide["hour_ending_utc"].dt.tz_convert("America/Chicago"))
    checks = [
        ("Coldest hour, DFW zone (Uri, Feb 2021 expected)", "temp_north_central_f", "min"),
        ("Hottest hour, DFW zone", "temp_north_central_f", "max"),
        ("Coldest hour, ERCOT-wide", "temp_ercot_f", "min"),
        ("Hottest hour, ERCOT-wide", "temp_ercot_f", "max"),
    ]
    lines.append("\nSanity checks:")
    for label, col, how in checks:
        i = local[col].idxmin() if how == "min" else local[col].idxmax()
        lines.append(f"  {label:<48} {local.loc[i, col]:6.1f} °F at {local.loc[i, 't']}")
    lines.append("\nSummary (°F):")
    lines.append(wide.filter(regex="^temp_").describe().T[["mean", "min", "max"]].round(1).to_string())
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", type=int, default=2018)
    ap.add_argument("--end", type=int, default=2025)
    ap.add_argument("--force-download", action="store_true")
    args = ap.parse_args()
    years = list(range(args.start, args.end + 1))
    for d in (RAW, PROCESSED, FINAL):
        d.mkdir(parents=True, exist_ok=True)

    # Cover the panel's local-time range: Jan 1 01:00 CST = 07:00 UTC.
    start = pd.Timestamp(f"{args.start}-01-01 07:00", tz="UTC")
    end = pd.Timestamp(f"{args.end + 1}-01-01 06:00", tz="UTC")

    frames, meta = [], []
    for zone, stations in STATIONS.items():
        for station, name in stations.items():
            print(f"{zone:<14} {station} {name}")
            # Include the neighboring years so edge hours have data in UTC.
            paths = [p for y in range(args.start - 1, args.end + 2)
                     if y <= pd.Timestamp.now().year
                     and (p := fetch_station_year(station, y, args.force_download))]
            if not paths:
                continue
            hourly = to_hourly(pd.concat(parse_station_year(p) for p in paths), start, end)
            frames.append(hourly.assign(zone=zone, station=station, name=name).reset_index())
            loc = pd.read_parquet(paths[-1], columns=["LATITUDE", "LONGITUDE", "ELEVATION"]).iloc[0]
            meta.append({"zone": zone, "station": station, "name": name,
                         "latitude": float(loc["LATITUDE"]), "longitude": float(loc["LONGITUDE"]),
                         "elevation_m": float(loc["ELEVATION"]),
                         "temp_coverage": hourly["temp_c"].notna().mean()})
    station_hourly = pd.concat(frames, ignore_index=True)
    station_hourly.to_parquet(PROCESSED / "noaa_station_hourly.parquet", index=False)
    pd.DataFrame(meta).to_parquet(PROCESSED / "noaa_stations.parquet", index=False)

    weights = load_weights(years)
    wide = build_wide(station_hourly, weights)
    wide.to_parquet(PROCESSED / "noaa_weather_hourly.parquet", index=False)

    report = quality_report(station_hourly, wide, weights)
    (FINAL / "weather_quality_report.txt").write_text(report)
    print("\n" + report)
    print(f"\nDone. Weather table: {PROCESSED / 'noaa_weather_hourly.parquet'}")


if __name__ == "__main__":
    main()
