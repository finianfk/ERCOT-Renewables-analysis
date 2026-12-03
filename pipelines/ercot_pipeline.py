"""
ERCOT data pipeline -- Stage 1: load, generation by fuel, EIA-930.

Downloads public ERCOT and EIA files, parses them into tidy hourly tables,
and merges everything into one hourly panel keyed on the UTC hour.

Usage (from this folder):
    python ercot_pipeline.py                      # 2018-2025, all sources
    python ercot_pipeline.py --start 2019 --end 2024
    python ercot_pipeline.py --skip-eia           # ERCOT files only (faster)
    python ercot_pipeline.py --force-download     # re-download raw files

Outputs:
    raw/         original downloads (cached; never edited)
    processed/   one cleaned hourly table per source (.parquet)
    final/       hourly_panel.parquet, hourly_panel.csv, data_quality_report.txt

Time conventions (the part most likely to cause silent errors):
    * ERCOT reports in Central Prevailing Time using "hour ending" labels,
      with a skipped hour in March and a repeated hour in November
      (the repeated one is marked "DST").
    * Every timestamp is converted to UTC, which has no gaps or repeats,
      and the panel is joined on `hour_ending_utc`.
    * `hour_ending_local` is the same instant in America/Chicago time.
"""

import argparse
import io
import re
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent          # pipelines/
DATA = ROOT.parent / "data"                  # data/raw, data/processed, data/final
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
FINAL = DATA / "final"

TZ = "America/Chicago"
HEADERS = {"User-Agent": "Mozilla/5.0 (DSCI 311 student research project)"}

ERCOT_LOAD_PAGE = "https://www.ercot.com/gridinfo/load/load_hist"
ERCOT_GEN_PAGE = "https://www.ercot.com/gridinfo/generation"
EIA930_URL = ("https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/"
              "EIA930_BALANCE_{year}_{half}.csv")

LOAD_ZONES = {"COAST": "coast", "EAST": "east", "FWEST": "far_west",
              "NORTH": "north", "NCENT": "north_central", "SOUTH": "south",
              "SCENT": "south_central", "WEST": "west", "ERCOT": "ercot"}

# ERCOT fuel mix categories -> column names.
# "Gas" is steam/combustion turbines/recip engines; "Gas-CC" is combined cycle.
# "WSL" is Wholesale Storage Load: battery CHARGING, reported as negative MW.
# Battery DISCHARGE is not broken out in this report (it falls under "Other"),
# so use eia_battery_mw for storage output.
FUELS = {"Biomass": "biomass", "Coal": "coal", "Gas": "gas_steam_ct",
         "Gas-CC": "gas_cc", "Hydro": "hydro", "Nuclear": "nuclear",
         "Other": "other", "Solar": "solar", "Wind": "wind",
         "WSL": "storage_charging"}

# EIA-930 columns -> short names (matched on the start of the base column
# name; solar and wind sum "with" and "without integrated battery storage").
EIA_FIELDS = {
    "Demand (MW)": "demand",
    "Demand Forecast (MW)": "demand_forecast",
    "Net Generation (MW)": "net_generation",
    "Total Interchange (MW)": "interchange",
    "Net Generation (MW) from Coal": "coal",
    "Net Generation (MW) from Natural Gas": "gas",
    "Net Generation (MW) from Nuclear": "nuclear",
    "Net Generation (MW) from All Petroleum Products": "oil",
    "Net Generation (MW) from Hydropower": "hydro",
    "Net Generation (MW) from Solar": "solar",
    "Net Generation (MW) from Wind": "wind",
    "Net Generation (MW) from Battery Storage": "battery",
    "Net Generation (MW) from Other Fuel Sources": "other",
    "Net Generation (MW) from Unknown Fuel Sources": "unknown",
}

SETTLEMENT_PRIORITY = {"TRUEUP": 3, "TRUE-UP": 3, "FINAL": 2, "INITIAL": 1}


# ---------------------------------------------------------------- helpers

def download(url, dest, force=False):
    """Download url to dest unless it is already cached."""
    if dest.exists() and not force:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"  downloading {url}")
    with requests.get(url, headers=HEADERS, stream=True, timeout=120) as r:
        r.raise_for_status()
        tmp = dest.with_suffix(dest.suffix + ".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                f.write(chunk)
        tmp.rename(dest)
    return dest


def find_links(page_url, title_pattern):
    """Return {year: url} for links on an ERCOT page whose title matches."""
    html = requests.get(page_url, headers=HEADERS, timeout=60).text
    links = {}
    for href, title in re.findall(r'href="([^"]+)"\s+title="([^"]+)"', html):
        m = re.search(title_pattern, title)
        if m:
            links[m.group(0)] = href if href.startswith("http") else \
                "https://www.ercot.com" + href
    return links


def localize_starts(start_naive, is_repeat):
    """Interval start times (naive Central clock) -> UTC.

    Uses interval *starts* because ERCOT's "hour ending 02:00" on the
    spring-forward day starts at 01:00 CST, a valid time, while its end label
    is a clock time that never happened. In the fall, the first copy of a
    repeated hour is daylight time and the "DST"-flagged copy is standard.
    Times that do not exist (spring-forward gap) become NaT and are dropped.
    """
    local = pd.Series(start_naive).dt.tz_localize(
        TZ, ambiguous=~np.asarray(is_repeat, dtype=bool), nonexistent="NaT")
    return local.dt.tz_convert("UTC")


# ---------------------------------------------------------- ERCOT load

def load_ercot_load(years, force):
    links = find_links(ERCOT_LOAD_PAGE, r"^\d{4}(?= ERCOT Hourly Load Data)")
    frames = []
    for year in years:
        url = links.get(str(year))
        if url is None:
            print(f"  [load] no file listed for {year}; skipping")
            continue
        path = download(url, RAW / "ercot_load" / Path(url).name, force)
        if path.suffix == ".zip":
            with zipfile.ZipFile(path) as z:
                name = next(n for n in z.namelist() if n.lower().endswith((".xlsx", ".xls")))
                df = pd.read_excel(io.BytesIO(z.read(name)))
        else:
            df = pd.read_excel(path)  # pre-2016 .xls needs the xlrd package
        frames.append(parse_load(df))
        print(f"  [load] {year}: {len(frames[-1]):,} hours")
    out = pd.concat(frames).sort_values("hour_ending_utc")
    return out.drop_duplicates("hour_ending_utc", keep="last")


def parse_load(df):
    df = df.rename(columns=lambda c: str(c).strip())
    time_col = df.columns[0]  # "HourEnding" or "Hour Ending" depending on year
    # Mostly text like "03/10/2019 24:00", but Excel occasionally stores a
    # cell as a real datetime, so normalize those back to the text format.
    label = df[time_col].map(lambda v: v.strftime("%m/%d/%Y %H:%M")
                             if hasattr(v, "strftime") else str(v)).str.strip()
    is_repeat = label.str.contains("DST")
    parts = label.str.replace("DST", "").str.strip().str.extract(
        r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}):(\d{2})")
    date = pd.to_datetime(parts[0], format="%m/%d/%Y")
    hour_ending = parts[1].astype(int)  # 1..24
    start = date + pd.to_timedelta(hour_ending - 1, unit="h")

    out = pd.DataFrame({"hour_ending_utc": localize_starts(start, is_repeat)
                        + pd.Timedelta(hours=1)})
    for src, dst in LOAD_ZONES.items():
        if src in df.columns:
            out[f"load_{dst}_mw"] = pd.to_numeric(df[src], errors="coerce").values
    return out.dropna(subset=["hour_ending_utc"])


# ------------------------------------------------------ ERCOT fuel mix

def load_ercot_fuelmix(years, force):
    links = find_links(ERCOT_GEN_PAGE, r"(?<=Fuel Mix Report: )[\d -]+")
    workbooks = {}
    for key, url in links.items():
        if "-" in key:  # the multi-year archive zip (e.g. "2007 - 2024")
            path = download(url, RAW / "ercot_fuelmix" / Path(url).name, force)
            with zipfile.ZipFile(path) as z:
                for name in z.namelist():
                    m = re.search(r"(\d{4})\.xlsx?$", name)
                    if m and int(m.group(1)) in years:
                        workbooks.setdefault(int(m.group(1)), (path, name))
        elif int(key) in years:
            path = download(url, RAW / "ercot_fuelmix" / Path(url).name, force)
            workbooks[int(key)] = (path, None)  # yearly file wins over archive

    frames = []
    for year in years:
        if year not in workbooks:
            print(f"  [fuel mix] no file listed for {year}; skipping")
            continue
        path, member = workbooks[year]
        if member:
            with zipfile.ZipFile(path) as z:
                source = io.BytesIO(z.read(member))
        else:
            source = path
        sheets = pd.read_excel(source, sheet_name=None)
        months = [s for s in sheets if s[:3].title() in
                  ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
                   "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")]
        long = pd.concat([melt_fuel_sheet(sheets[s]) for s in months])
        frames.append(fuel_to_hourly(long))
        print(f"  [fuel mix] {year}: {len(frames[-1]):,} hours")
    out = pd.concat(frames).sort_values("hour_ending_utc")
    return out.drop_duplicates("hour_ending_utc", keep="last")


def melt_fuel_sheet(sheet):
    """One monthly sheet (rows = day x fuel, cols = 15-min intervals) -> long."""
    sheet = sheet.rename(columns=lambda c: str(c).strip())
    sheet = sheet.rename(columns={"Fuel Type": "Fuel"})
    if sheet.empty:
        return pd.DataFrame()
    interval_cols = [c for c in sheet.columns if re.match(r"^\d{1,2}:\d{2}", c)]
    long = sheet.melt(id_vars=["Date", "Fuel", "Settlement Type"],
                      value_vars=interval_cols, var_name="interval",
                      value_name="mwh").dropna(subset=["mwh"])
    long["is_repeat"] = long["interval"].str.contains("DST")
    hm = long["interval"].str.extract(r"(\d{1,2}):(\d{2})").astype(int)
    minutes = hm[0] * 60 + hm[1]
    minutes = minutes.where(minutes > 0, 24 * 60)  # "0:00" is end of day
    long["start_naive"] = (pd.to_datetime(long["Date"]).dt.normalize()
                           + pd.to_timedelta(minutes - 15, unit="min"))
    return long


def fuel_to_hourly(long):
    # Keep the most final settlement version for each day/fuel.
    long["Settlement Type"] = long["Settlement Type"].astype(str).str.strip().str.upper()
    long["rank"] = long["Settlement Type"].map(SETTLEMENT_PRIORITY).fillna(0)
    best = long.groupby(["Date", "Fuel"])["rank"].transform("max")
    long = long[long["rank"] == best]

    start_utc = localize_starts(long["start_naive"].values, long["is_repeat"].values)
    hour_ending = (start_utc.dt.floor("h") + pd.Timedelta(hours=1)).set_axis(long.index)
    long = long.assign(hour_ending_utc=hour_ending).dropna(subset=["hour_ending_utc"])
    long["Fuel"] = long["Fuel"].astype(str).str.strip()

    # Each value is MWh in a 15-min interval; the hourly sum of MWh equals
    # the hour's average MW.
    hourly = long.pivot_table(index="hour_ending_utc", columns="Fuel",
                              values="mwh", aggfunc="sum")
    counts = long.groupby("hour_ending_utc")["interval"].nunique()
    unknown = sorted(set(hourly.columns) - set(FUELS))
    if unknown:
        print(f"  [fuel mix] WARNING unmapped fuel categories: {unknown}")
    hourly = hourly.rename(columns=lambda f: f"gen_{FUELS.get(f, f.lower())}_mw")
    hourly["fuelmix_intervals"] = counts
    return hourly.reset_index()


# ----------------------------------------------------------- EIA-930

def load_eia930(years, force):
    frames = []
    for year in years:
        for half in ("Jan_Jun", "Jul_Dec"):
            url = EIA930_URL.format(year=year, half=half)
            try:
                path = download(url, RAW / "eia930" / Path(url).name, force)
            except requests.HTTPError as e:
                print(f"  [EIA-930] {year} {half}: not available ({e})")
                continue
            frames.append(parse_eia930(path))
            print(f"  [EIA-930] {year} {half}: {len(frames[-1]):,} hours")
    out = pd.concat(frames).sort_values("hour_ending_utc")
    return out.drop_duplicates("hour_ending_utc", keep="last")


def parse_eia930(path):
    df = pd.read_csv(path, dtype=str, low_memory=False)
    df = df[df["Balancing Authority"] == "ERCO"]

    def base(col):
        return re.sub(r"\s*\((Adjusted|Imputed)\)\s*$", "", col).strip()

    out = pd.DataFrame({"hour_ending_utc": pd.to_datetime(
        df["UTC Time at End of Hour"], format="%m/%d/%Y %I:%M:%S %p", utc=True)})
    for prefix, short in EIA_FIELDS.items():
        # Prefer EIA's cleaned "(Adjusted)" series; fall back to the raw one.
        matches = [c for c in df.columns if base(c) == prefix
                   or (base(c).startswith(prefix + " ") and short in
                       ("hydro", "solar", "wind"))]
        adjusted = [c for c in matches if c.endswith("(Adjusted)")]
        raw = [c for c in matches if not c.endswith(("(Adjusted)", "(Imputed)"))]
        cols = adjusted or raw
        if not cols:
            continue
        values = df[cols].apply(lambda s: pd.to_numeric(
            s.str.replace(",", ""), errors="coerce"))
        out[f"eia_{short}_mw"] = values.sum(axis=1, min_count=1).values
    return out


# ------------------------------------------------------------- panel

def build_panel(parts):
    panel = parts[0]
    for p in parts[1:]:
        panel = panel.merge(p, on="hour_ending_utc", how="outer")
    panel = panel.sort_values("hour_ending_utc").reset_index(drop=True)
    panel = panel.dropna(axis=1, how="all")  # e.g. EIA oil/unknown, never reported for ERCOT

    local = panel["hour_ending_utc"].dt.tz_convert(TZ)
    start_local = (panel["hour_ending_utc"] - pd.Timedelta(hours=1)).dt.tz_convert(TZ)
    panel.insert(1, "hour_ending_local", local)
    panel.insert(2, "date_local", start_local.dt.date)
    panel.insert(3, "hour_ending", start_local.dt.hour + 1)  # 1..24, ERCOT style
    panel.insert(4, "year", start_local.dt.year)
    panel.insert(5, "month", start_local.dt.month)
    panel.insert(6, "day_of_week", start_local.dt.dayofweek)  # Monday = 0

    if {"gen_gas_steam_ct_mw", "gen_gas_cc_mw"} <= set(panel.columns):
        panel["gen_gas_total_mw"] = panel[["gen_gas_steam_ct_mw", "gen_gas_cc_mw"]].sum(axis=1, min_count=1)
    if {"gen_wind_mw", "gen_solar_mw"} <= set(panel.columns):
        panel["gen_wind_solar_mw"] = panel["gen_wind_mw"] + panel["gen_solar_mw"]
        if "load_ercot_mw" in panel.columns:
            # Net load: demand left for dispatchable (non-wind/solar) resources.
            panel["net_load_mw"] = panel["load_ercot_mw"] - panel["gen_wind_solar_mw"]
    return panel


def quality_report(panel, years):
    lines = ["ERCOT hourly panel -- data quality report", "=" * 44, ""]
    lines.append(f"Rows: {len(panel):,}   "
                 f"Range (UTC): {panel.hour_ending_utc.min()} -> {panel.hour_ending_utc.max()}")
    expected = pd.date_range(panel.hour_ending_utc.min(), panel.hour_ending_utc.max(), freq="h")
    lines.append(f"Hours missing from the UTC timeline: {len(expected.difference(panel.hour_ending_utc))}")
    lines.append("")

    lines.append("Missing values by column (count):")
    missing = panel.isna().sum()
    for col, n in missing[missing > 0].items():
        lines.append(f"  {col:<32} {n:>7,}")
    if "fuelmix_intervals" in panel.columns:
        short = (panel["fuelmix_intervals"] < 4).sum()
        lines.append(f"\nHours with fewer than 4 fuel-mix intervals: {short}")

    lines.append("\nRows per year (local time; 8760, or 8784 in leap years):")
    lines.append(panel.groupby("year").size().to_string())

    checks = [("load_ercot_mw", "eia_demand_mw", "ERCOT load vs EIA demand"),
              ("gen_wind_mw", "eia_wind_mw", "ERCOT wind vs EIA wind"),
              ("gen_solar_mw", "eia_solar_mw", "ERCOT solar vs EIA solar")]
    lines.append("\nCross-source checks (same quantity, two publishers):")
    for a, b, label in checks:
        if {a, b} <= set(panel.columns):
            both = panel[[a, b]].dropna()
            if len(both):
                diff = (both[a] - both[b]).abs() / both[b].abs().clip(lower=1)
                lines.append(f"  {label:<26} corr={both[a].corr(both[b]):.4f}  "
                             f"median abs diff={diff.median():.1%}  n={len(both):,}")
    lines.append("\nSummary statistics (MW):")
    mw = [c for c in panel.columns if c.endswith("_mw")]
    lines.append(panel[mw].describe().T[["mean", "min", "max"]].round(0).to_string())
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", type=int, default=2018)
    ap.add_argument("--end", type=int, default=2025)
    ap.add_argument("--skip-eia", action="store_true", help="skip EIA-930 (~40 MB per half-year)")
    ap.add_argument("--force-download", action="store_true")
    args = ap.parse_args()
    years = list(range(args.start, args.end + 1))
    for d in (RAW, PROCESSED, FINAL):
        d.mkdir(exist_ok=True)

    print("ERCOT hourly load ...")
    load = load_ercot_load(years, args.force_download)
    load.to_parquet(PROCESSED / "ercot_load_hourly.parquet", index=False)

    print("ERCOT fuel mix ...")
    fuel = load_ercot_fuelmix(years, args.force_download)
    fuel.to_parquet(PROCESSED / "ercot_fuelmix_hourly.parquet", index=False)

    parts = [load, fuel]
    if not args.skip_eia:
        print("EIA-930 ...")
        eia = load_eia930(years, args.force_download)
        eia.to_parquet(PROCESSED / "eia930_ercot_hourly.parquet", index=False)
        parts.append(eia)

    print("Building panel ...")
    panel = build_panel(parts)
    panel = panel[panel["year"].between(args.start, args.end)]
    panel.to_parquet(FINAL / "hourly_panel.parquet", index=False)
    panel.assign(hour_ending_utc=panel.hour_ending_utc.astype(str),
                 hour_ending_local=panel.hour_ending_local.astype(str)
                 ).to_csv(FINAL / "hourly_panel.csv", index=False)

    report = quality_report(panel, years)
    (FINAL / "data_quality_report.txt").write_text(report)
    print("\n" + report)
    print(f"\nDone. Panel: {FINAL / 'hourly_panel.parquet'}")


if __name__ == "__main__":

    
    main()
