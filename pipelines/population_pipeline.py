"""
Texas county population -- Stage 3b (geography add-on).

Adds Census population estimates to the Texas county map and to ERCOT's
weather zones, so load can be compared with where people live.

Usage (from this folder, after geo_pipeline.py):
    python population_pipeline.py
    python population_pipeline.py --force-download

Source:
    U.S. Census Bureau, Population Estimates Program, Vintage 2025,
    "Annual Resident Population Estimates ... for Counties" (co-est2025-alldata.csv).
    July 1 estimates for 2020-2025. Public file, no API key.
    County shapes: the Census cartographic boundary file already cached by
    geo_pipeline.py (cb_2023_us_county_500k).

Method:
    1. Keep Texas (STATE 48). SUMLEV 050 rows are counties, SUMLEV 040 is the
       state total (used only to check the county sum).
    2. Join counties to their ERCOT weather zone with the county -> zone
       crosswalk from geo_pipeline.py (zone is None for counties outside ERCOT:
       El Paso, Panhandle, Beaumont area). Whole-county assignment, so border
       counties are approximate, as in the zone map.
    3. Population density = population / land area (Census ALAND, km2).

Outputs:
    raw/census_pop/co-est2025-alldata.csv          original download
    processed/tx_county_population.parquet         254 counties: GeoParquet (EPSG:3083) with
                                                   pop_2020 ... pop_2025, land_km2, density_2025, zone
    final/population_validation.txt                checks
"""

import argparse
from pathlib import Path

import geopandas as gpd
import pandas as pd

from ercot_pipeline import download
from geo_pipeline import CRS, ZONE_NAMES

ROOT = Path(__file__).resolve().parent          # pipelines/
DATA = ROOT.parent / "data"                  # data/raw, data/processed, data/final
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
FINAL = DATA / "final"

VINTAGE = 2025
POP_URL = ("https://www2.census.gov/programs-surveys/popest/datasets/"
           f"2020-{VINTAGE}/counties/totals/co-est{VINTAGE}-alldata.csv")
POP_FILE = RAW / "census_pop" / f"co-est{VINTAGE}-alldata.csv"
COUNTY_SHAPES = RAW / "geo" / "census" / "cb_2023_us_county_500k.zip"
YEARS = range(2020, VINTAGE + 1)


def read_population(path):
    """Texas county and state rows from the Census estimates file."""
    raw = pd.read_csv(path, encoding="latin-1", dtype={"STATE": str, "COUNTY": str, "SUMLEV": str})
    tx = raw[raw["STATE"] == "48"]
    pop_cols = {f"POPESTIMATE{y}": f"pop_{y}" for y in YEARS}
    state = tx[tx["SUMLEV"] == "040"].rename(columns=pop_cols)
    counties = tx[tx["SUMLEV"] == "050"].rename(columns=pop_cols)
    counties = counties.assign(county_fips="48" + counties["COUNTY"])
    return counties[["county_fips", *pop_cols.values()]], state[list(pop_cols.values())].iloc[0]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--force-download", action="store_true")
    args = ap.parse_args()

    xwalk_path = PROCESSED / "ercot_county_zones.parquet"
    if not (xwalk_path.exists() and COUNTY_SHAPES.exists()):
        raise SystemExit("Run geo_pipeline.py first (needs the county shapes and county -> zone table).")

    print("Downloading Census county population estimates ...")
    download(POP_URL, POP_FILE, args.force_download)
    if POP_FILE.read_bytes()[:20].lstrip().lower().startswith(b"<"):
        raise SystemExit(f"{POP_URL} returned HTML, not CSV; check the URL or vintage.")
    pop, state_total = read_population(POP_FILE)

    shapes = gpd.read_file(f"zip://{COUNTY_SHAPES}")
    shapes = shapes[shapes.STATEFP == "48"].to_crs(CRS)
    shapes = shapes.rename(columns={"GEOID": "county_fips", "NAME": "county"})
    shapes["land_km2"] = shapes["ALAND"] / 1e6
    xwalk = pd.read_parquet(xwalk_path)[["county_fips", "zone"]]

    out = (shapes[["county_fips", "county", "land_km2", "geometry"]]
           .merge(pop, on="county_fips", how="left")
           .merge(xwalk, on="county_fips", how="left"))
    out["zone_name"] = out["zone"].map(ZONE_NAMES)
    out["density_2025"] = out[f"pop_{VINTAGE}"] / out["land_km2"]
    out = out.sort_values("county_fips").reset_index(drop=True)

    PROCESSED.mkdir(exist_ok=True)
    out.to_parquet(PROCESSED / "tx_county_population.parquet")

    # ---- checks
    last = f"pop_{VINTAGE}"
    by_zone = (out.groupby(out["zone_name"].fillna("Outside ERCOT"))[last].sum()
               .sort_values(ascending=False))
    top = out.nlargest(5, last)[["county", "zone_name", last]]
    lines = [
        f"Texas county population (Census Vintage {VINTAGE}, July 1 estimates)",
        f"  counties with shapes:            {len(out)} (expected 254)",
        f"  counties missing population:     {out[last].isna().sum()}",
        f"  counties missing from crosswalk: {out['zone'].isna().sum() - (pd.read_parquet(xwalk_path)['zone'].isna().sum())}"
        " (beyond the counties outside ERCOT)",
        f"  sum of counties {VINTAGE}:          {out[last].sum():,.0f}",
        f"  Census state total {VINTAGE}:       {state_total[last]:,.0f}",
        f"  match:                           {out[last].sum() == state_total[last]}",
        "",
        f"Population by weather zone, {VINTAGE}:",
        *[f"  {z:<15} {p:>12,.0f}  ({p / out[last].sum():.1%})" for z, p in by_zone.items()],
        "",
        f"Largest counties, {VINTAGE}:",
        *[f"  {r.county:<12} {str(r.zone_name):<15} {r[last]:>12,.0f}" for _, r in top.iterrows()],
    ]
    FINAL.mkdir(exist_ok=True)
    (FINAL / "population_validation.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
