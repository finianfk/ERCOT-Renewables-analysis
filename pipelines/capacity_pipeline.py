"""
ERCOT installed capacity from EIA-860M -- Stage 2.

Builds a monthly series of installed generating capacity in ERCOT by fuel
category (wind, solar, batteries, gas, coal, ...), using the same categories
as the ERCOT Fuel Mix columns in the hourly panel.

Usage (from this folder):
    python capacity_pipeline.py                  # months from Jan 2018 on
    python capacity_pipeline.py --start 2015     # earlier start year
    python capacity_pipeline.py --force-download

Method:
    EIA-860M is a monthly inventory of every U.S. generator >= 1 MW. The
    latest file lists each generator's operating start month, and its
    "Retired" sheet lists each retired generator's start and retirement
    months. Capacity in month m is the sum over ERCOT generators that started
    on or before m and had not retired by m. Year-end snapshot files
    (December of each year) are downloaded to check this reconstruction
    against what EIA actually published at the time.

Outputs:
    raw/eia860m/                             original EIA files
    processed/eia860m_ercot_generators.parquet   one row per ERCOT generator
    processed/ercot_capacity_monthly.parquet     one row per month (wide, cap_* columns)
    processed/ercot_capacity_monthly_long.parquet  month x category, with net summer/winter MW
    final/capacity_validation.txt            reconstruction vs. year-end snapshots
"""

import argparse
import re
from pathlib import Path

import pandas as pd
import requests

from ercot_pipeline import HEADERS, download

ROOT = Path(__file__).resolve().parent          # pipelines/
DATA = ROOT.parent / "data"                  # data/raw, data/processed, data/final
RAW = DATA / "raw" / "eia860m"
PROCESSED = DATA / "processed"
FINAL = DATA / "final"

EIA860M_PAGE = "https://www.eia.gov/electricity/data/eia860m/"
MONTHS = ["january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december"]

# EIA technology -> category matching the hourly panel's gen_*_mw columns.
# ERCOT's fuel mix "Gas" covers steam, combustion turbines and recip engines;
# "Gas-CC" is combined cycle. Batteries are reported as "storage".
CATEGORIES = {
    "Onshore Wind Turbine": "wind",
    "Offshore Wind Turbine": "wind",
    "Solar Photovoltaic": "solar",
    "Solar Thermal without Energy Storage": "solar",
    "Solar Thermal with Energy Storage": "solar",
    "Batteries": "storage",
    "Flywheels": "storage",
    "Natural Gas Fired Combined Cycle": "gas_cc",
    "Natural Gas Fired Combustion Turbine": "gas_steam_ct",
    "Natural Gas Internal Combustion Engine": "gas_steam_ct",
    "Natural Gas Steam Turbine": "gas_steam_ct",
    "Other Natural Gas": "gas_steam_ct",
    "Natural Gas with Compressed Air Storage": "gas_steam_ct",
    "Conventional Steam Coal": "coal",
    "Coal Integrated Gasification Combined Cycle": "coal",
    "Nuclear": "nuclear",
    "Conventional Hydroelectric": "hydro",
    "Hydroelectric Pumped Storage": "hydro",
    "Wood/Wood Waste Biomass": "biomass",
    "Landfill Gas": "biomass",
    "Other Waste Biomass": "biomass",
    "Municipal Solid Waste": "biomass",
}
CATEGORY_ORDER = ["wind", "solar", "storage", "gas_cc", "gas_steam_ct", "coal",
                  "nuclear", "hydro", "biomass", "other"]

NUMERIC = {"Nameplate Capacity (MW)": "nameplate_mw",
           "Net Summer Capacity (MW)": "net_summer_mw",
           "Net Winter Capacity (MW)": "net_winter_mw",
           "Nameplate Energy Capacity (MWh)": "energy_mwh",
           "Latitude": "latitude", "Longitude": "longitude"}


# ---------------------------------------------------------------- download

def list_files():
    """Return EIA-860M file URLs from the EIA page, newest first."""
    html = requests.get(EIA860M_PAGE, headers=HEADERS, timeout=60).text
    links = re.findall(r'href="([^"]+/(\w+)_generator(\d{4})\.xlsx)"', html)
    files = {(int(y), MONTHS.index(m) + 1): "https://www.eia.gov" + href
             for href, m, y in links if m in MONTHS}
    return dict(sorted(files.items(), reverse=True))


def fetch(url, force):
    """Download an 860M workbook; None if EIA doesn't actually serve it.

    The EIA page lists months ahead of release, and those links redirect to
    an HTML page instead of failing, so check the file is really an .xlsx
    (a zip archive, starting with b"PK")."""
    dest = RAW / Path(url).name
    try:
        download(url, dest, force)
    except requests.HTTPError:
        return None
    with open(dest, "rb") as f:
        if f.read(2) == b"PK":
            return dest
    dest.unlink()
    return None


def fetch_latest(files, force):
    """Download the newest file EIA actually serves."""
    for key, url in files.items():
        path = fetch(url, force)
        if path:
            return key, path
    raise RuntimeError("no EIA-860M file could be downloaded")


# ------------------------------------------------------------------ parse

def read_sheet(path, sheet):
    """Read one inventory sheet. The header row moves between file vintages,
    and each sheet ends with a block of notes, so both are handled here."""
    raw = pd.read_excel(path, sheet_name=sheet, header=None, dtype=str)
    header_row = raw.index[raw.iloc[:, :6].eq("Plant ID").any(axis=1)][0]
    df = raw.iloc[header_row + 1:].copy()
    df.columns = raw.iloc[header_row].astype(str).str.strip()
    df = df[pd.to_numeric(df["Plant ID"], errors="coerce").notna()]
    df = df.apply(lambda s: s.str.strip() if s.dtype == object else s)
    for src, dst in NUMERIC.items():
        if src in df.columns:
            df[dst] = pd.to_numeric(df[src], errors="coerce")
    return df


def to_period(year, month):
    """Year/month text columns -> monthly Period (NaT where blank)."""
    y = pd.to_numeric(year, errors="coerce")
    m = pd.to_numeric(month, errors="coerce").fillna(1)  # rare blank month -> January
    out = pd.to_datetime(dict(year=y, month=m, day=1), errors="coerce")
    return out.dt.to_period("M")


def ercot_generators(path):
    """One row per ERCOT generator (operating or retired) from one 860M file."""
    keep = ["Plant ID", "Plant Name", "Generator ID", "County", "Technology",
            "Energy Source Code", "Prime Mover Code"]
    frames = []
    for sheet in ("Operating", "Retired"):
        df = read_sheet(path, sheet)
        df = df[df["Balancing Authority Code"] == "ERCO"]
        out = df[keep].copy()
        for col in NUMERIC.values():
            out[col] = df[col] if col in df.columns else float("nan")
        out["operating_month"] = to_period(df["Operating Year"], df["Operating Month"])
        if sheet == "Retired":
            out["retirement_month"] = to_period(df["Retirement Year"], df["Retirement Month"])
            out["status"] = "(RE) Retired"
        else:
            out["retirement_month"] = pd.Series(pd.NaT, index=df.index).dt.to_period("M")
            out["status"] = df["Status"]
        frames.append(out)
    gens = pd.concat(frames, ignore_index=True)
    gens["category"] = gens["Technology"].map(CATEGORIES).fillna("other")
    gens.columns = [c.lower().replace(" ", "_") for c in gens.columns]
    return gens


# ---------------------------------------------------------------- monthly

def monthly_capacity(gens, start, end):
    """Month x category capacity, counting generators in service during the month."""
    months = pd.period_range(start, end, freq="M")
    rows = []
    for m in months:
        live = gens[(gens.operating_month <= m)
                    & (gens.retirement_month.isna() | (gens.retirement_month > m))]
        agg = live.groupby("category").agg(
            nameplate_mw=("nameplate_mw", "sum"),
            net_summer_mw=("net_summer_mw", "sum"),
            net_winter_mw=("net_winter_mw", "sum"),
            energy_mwh=("energy_mwh", "sum"),
            n_generators=("plant_id", "size"),
        ).reindex(CATEGORY_ORDER, fill_value=0)
        agg.insert(0, "month", m)
        rows.append(agg.reset_index())
    return pd.concat(rows, ignore_index=True)


def wide(long):
    """One row per month with cap_<category>_mw columns (nameplate MW)."""
    w = long.pivot(index="month", columns="category", values="nameplate_mw")[CATEGORY_ORDER]
    w.columns = [f"cap_{c}_mw" for c in w.columns]
    w["cap_storage_mwh"] = long[long.category == "storage"].set_index("month")["energy_mwh"]
    w["cap_wind_solar_mw"] = w["cap_wind_mw"] + w["cap_solar_mw"]
    w["cap_total_mw"] = w[[f"cap_{c}_mw" for c in CATEGORY_ORDER]].sum(axis=1)
    w = w.reset_index()
    w.insert(1, "year", w["month"].dt.year)
    w.insert(2, "month_num", w["month"].dt.month)
    w["month"] = w["month"].dt.to_timestamp()  # first day of month, parquet-friendly
    return w


# ------------------------------------------------------------- validation

def validate(long, files, latest_key, force):
    """Compare the reconstruction with year-end snapshots published at the time."""
    lines = ["ERCOT installed capacity -- reconstruction vs. year-end EIA-860M snapshots",
             "=" * 74,
             "Nameplate MW. 'Snapshot' = ERCOT generators in that December's own file.",
             "Differences come from late reporting, later data corrections, and",
             "generators whose balancing authority code changed.", ""]
    table = []
    for year in sorted({p.year for p in long.month}):
        key = (year, 12)
        if key not in files or key >= latest_key:
            continue
        path = fetch(files[key], force)
        if path is None:
            continue
        snap = ercot_generators(path)
        snap = snap[snap.status != "(RE) Retired"].groupby("category")["nameplate_mw"].sum()
        recon = long[long.month == pd.Period(f"{year}-12", "M")].set_index("category")["nameplate_mw"]
        for cat in ["wind", "solar", "storage", "gas_cc", "gas_steam_ct", "coal", "nuclear"]:
            s, r = snap.get(cat, 0.0), recon.get(cat, 0.0)
            table.append({"year": year, "category": cat, "snapshot_mw": round(s),
                          "reconstructed_mw": round(r),
                          "diff_pct": round(100 * (r - s) / s, 1) if s else None})
    t = pd.DataFrame(table)
    if not t.empty:
        lines.append(t.pivot(index="year", columns="category", values="diff_pct")
                     [["wind", "solar", "storage", "gas_cc", "gas_steam_ct", "coal", "nuclear"]]
                     .to_string())
        lines.append("\n(values above: % difference, reconstructed vs snapshot)\n")
        lines.append(t.to_string(index=False))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", type=int, default=2018, help="first year of the monthly series")
    ap.add_argument("--force-download", action="store_true")
    args = ap.parse_args()
    for d in (RAW, PROCESSED, FINAL):
        d.mkdir(parents=True, exist_ok=True)

    print("Finding EIA-860M files ...")
    files = list_files()
    (year, month), latest = fetch_latest(files, args.force_download)
    print(f"  latest available: {latest.name}")

    print("Parsing ERCOT generators ...")
    gens = ercot_generators(latest)
    gens.assign(operating_month=gens.operating_month.astype(str),
                retirement_month=gens.retirement_month.astype(str).replace("NaT", None)
                ).to_parquet(PROCESSED / "eia860m_ercot_generators.parquet", index=False)
    print(f"  {len(gens):,} generators ({(gens.status == '(RE) Retired').sum()} retired)")

    print("Building monthly capacity ...")
    long = monthly_capacity(gens, f"{args.start}-01", f"{year}-{month:02d}")
    w = wide(long)
    w.to_parquet(PROCESSED / "ercot_capacity_monthly.parquet", index=False)
    long.assign(month=long.month.dt.to_timestamp()).to_parquet(
        PROCESSED / "ercot_capacity_monthly_long.parquet", index=False)

    print("Validating against year-end snapshots ...")
    report = validate(long, files, (year, month), args.force_download)
    (FINAL / "capacity_validation.txt").write_text(report)
    print("\n" + report)

    print("\nInstalled capacity each December (nameplate MW):")
    dec = w[w.month_num == 12].set_index("year")
    print(dec[["cap_wind_mw", "cap_solar_mw", "cap_storage_mw", "cap_gas_cc_mw",
               "cap_gas_steam_ct_mw", "cap_coal_mw", "cap_nuclear_mw", "cap_total_mw"]]
          .round(0).to_string())
    print(f"\nDone. Monthly table: {PROCESSED / 'ercot_capacity_monthly.parquet'}")


if __name__ == "__main__":
    main()
