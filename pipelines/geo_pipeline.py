"""
ERCOT weather zone geography -- Stage 3 (maps).

Builds map shapes for ERCOT's 8 weather zones (the same zones as the
load_*_mw columns in the hourly panel) and assigns every ERCOT generator
to a zone, so load and installed generation can be compared by region.

Usage (from this folder):
    python geo_pipeline.py
    python geo_pipeline.py --force-download

Requires geopandas (pip install "geopandas<1.1" "pyproj<3.7" pyogrio).

Method:
    1. ERCOT defines weather zones by ZIP code (Load Profiling Guide,
       Appendix D, sheet "ZipToZone"; 2,476 ZIP codes).
    2. ZIP codes are not shapes, so each ZIP is matched to its Census ZIP Code
       Tabulation Area (ZCTA) polygon. PO-box-only ZIPs have no ZCTA and drop out.
    3. ZCTAs leave gaps (they don't cover empty land), so each Texas county is
       assigned to the zone holding the largest share of its zoned ZCTA area.
       The zone shapes are the merged counties, which matches how ERCOT draws
       its published weather zone map.
    4. ERCOT's ZIP table also lists ZIPs outside the ERCOT grid (e.g. El Paso,
       Beaumont), so the footprint is trimmed with EIA-861 (utility x county
       service territories, and each utility's balancing authority). A county
       is marked outside ERCOT if
         a. less than 2% of its land is in ERCOT ZIP areas, or
         b. none of the utilities serving it is in ERCOT, or
         c. all its utilities report customers to EIA-861 and under 15% of
            the estimated customers are on ERCOT utilities. A utility's Texas
            customers are spread evenly over its counties, which overweights
            big utilities in rural counties, so only clear-cut cases are cut
            (El Paso, Hudspeth, Panhandle counties served by SPS). A 50%
            cutoff would wrongly drop Lubbock and Walker (Huntsville).
       Texas wires-only utilities (Oncor, CenterPoint, AEP Texas, TNMP) don't
       appear in the bundled customer table; they are all in ERCOT.
       Border counties are split in reality; whole-county assignment is an
       approximation for mapping only.
    5. Generators (EIA-860M, already filtered to balancing authority ERCO) are
       placed in a zone by their latitude/longitude. A plant that sits just
       outside the zone shapes (e.g. Panhandle wind tied into ERCOT) gets the
       nearest zone and is flagged zone_nearest=True.

Outputs:
    raw/geo/                                   original downloads
    processed/ercot_weather_zones.parquet      8 zone polygons (GeoParquet, EPSG:3083 Texas Albers)
    processed/texas_outline.parquet            Texas state polygon (for non-ERCOT areas)
    processed/ercot_county_zones.parquet       county -> zone crosswalk with assignment share
    processed/ercot_generators_zoned.parquet   eia860m_ercot_generators + zone columns
    final/geo_validation.txt                   coverage and assignment checks
"""

import argparse
from pathlib import Path

import geopandas as gpd
import pandas as pd

from ercot_pipeline import LOAD_ZONES, download

ROOT = Path(__file__).resolve().parent          # pipelines/
DATA = ROOT.parent / "data"                  # data/raw, data/processed, data/final
RAW = DATA / "raw" / "geo"
PROCESSED = DATA / "processed"
FINAL = DATA / "final"

ZIP_TO_ZONE_URL = ("https://www.ercot.com/files/docs/2024/04/30/"
                   "Appendix_D_Profile_Decision_Tree_050124.xlsx")
CENSUS = "https://www2.census.gov/geo/tiger/GENZ{year}/shp/{name}.zip"
ZCTA = ("2020", "cb_2020_us_zcta520_500k")      # ZIP areas (2020 is the latest ZCTA vintage)
COUNTY = ("2023", "cb_2023_us_county_500k")
STATE = ("2023", "cb_2023_us_state_500k")
EIA861_URL = "https://www.eia.gov/electricity/data/eia861/archive/zip/f8612024.zip"

CRS = 3083  # NAD83 / Texas Centric Albers Equal Area: correct areas for Texas
ZONE_NAMES = {"coast": "Coast", "east": "East", "far_west": "Far West",
              "north": "North", "north_central": "North Central", "south": "South",
              "south_central": "South Central", "west": "West"}


def fetch(force):
    paths = {"zip_to_zone": download(ZIP_TO_ZONE_URL, RAW / "ercot_lpg" / Path(ZIP_TO_ZONE_URL).name, force)}
    for key, (year, name) in {"zcta": ZCTA, "county": COUNTY, "state": STATE}.items():
        paths[key] = download(CENSUS.format(year=year, name=name), RAW / "census" / f"{name}.zip", force)
    paths["eia861"] = download(EIA861_URL, RAW / "eia861" / Path(EIA861_URL).name, force)
    for p in paths.values():  # ERCOT/Census sometimes serve an HTML error page instead
        if p.read_bytes()[:2] != b"PK":
            raise RuntimeError(f"{p} is not a zip/xlsx file; delete it and rerun")
    return paths


def zip_to_zone(path):
    z = pd.read_excel(path, sheet_name="ZipToZone", header=4)
    z = z.rename(columns={"Svc. Address ZIP Code": "zip", "Weather Zone Code": "code"})
    z = z[["zip", "code"]].dropna()
    z["zip"] = z["zip"].astype(int).astype(str).str.zfill(5)
    z["zone"] = z["code"].str.strip().map(lambda c: LOAD_ZONES[c])
    return z


def county_zones(z, paths, texas):
    """Assign each Texas county to the zone covering most of its zoned ZCTA area."""
    zcta = gpd.read_file(f"zip://{paths['zcta']}", columns=["ZCTA5CE20"]).to_crs(CRS)
    zcta = zcta[zcta.ZCTA5CE20.isin(z.zip)].merge(z, left_on="ZCTA5CE20", right_on="zip")
    counties = gpd.read_file(f"zip://{paths['county']}")
    counties = counties[counties.STATEFP == "48"].to_crs(CRS)[["GEOID", "NAME", "geometry"]]

    pieces = gpd.overlay(counties, zcta[["zone", "geometry"]], how="intersection", keep_geom_type=True)
    pieces["area"] = pieces.area
    share = pieces.groupby(["GEOID", "zone"]).area.sum().unstack(fill_value=0)
    county_area = counties.set_index("GEOID").area
    xwalk = pd.DataFrame({
        "zone": share.idxmax(axis=1),
        # share of the county's zoned ZCTA area in the winning zone (1.0 = unanimous)
        "zone_share": share.max(axis=1) / share.sum(axis=1),
        # share of the county's land covered by any ERCOT ZCTA
        "zcta_coverage": share.sum(axis=1) / county_area.reindex(share.index),
    })
    out = counties.merge(xwalk, left_on="GEOID", right_index=True, how="left")
    out = out.rename(columns={"GEOID": "county_fips", "NAME": "county"})
    out["zcta_coverage"] = out.zcta_coverage.fillna(0)
    return out, len(zcta)


def county_utilities(path):
    """EIA-861: per Texas county, whether any utility is in ERCOT and the
    estimated share of customers on ERCOT utilities (NaN if not estimable)."""
    import zipfile
    with zipfile.ZipFile(path) as zf:
        terr_name = next(n for n in zf.namelist() if n.startswith("Service_Territory"))
        sales_name = next(n for n in zf.namelist() if n.startswith("Sales_Ult_Cust_2"))
        terr = pd.read_excel(zf.open(terr_name), sheet_name="Counties_States")
        sales = pd.read_excel(zf.open(sales_name), sheet_name=0, header=[0, 1, 2])
    terr = terr[terr.State == "TX"]
    sales.columns = [c[2] if "Unnamed" in c[1] else f"{c[0]}|{c[2]}" for c in sales.columns]
    sales = sales[sales.State == "TX"].copy()
    sales["customers"] = pd.to_numeric(sales["TOTAL|Count"], errors="coerce").fillna(0)
    by_ba = sales.groupby(["Utility Number", "BA Code"]).customers.sum().unstack(fill_value=0)
    util = pd.DataFrame({"customers": by_ba.sum(axis=1),
                         "ercot_customers": by_ba.get("ERCO", 0)})

    terr = terr.merge(util, left_on="Utility Number", right_index=True, how="left")
    terr["in_sales"] = terr.customers.notna()
    # Utilities missing from the bundled table are Texas wires-only utilities (all ERCOT).
    terr["is_ercot"] = ~terr.in_sales | (terr.ercot_customers > 0)
    n_counties = terr.groupby("Utility Number").County.transform("size")
    terr["w"] = terr.customers / n_counties
    terr["w_ercot"] = terr.ercot_customers / n_counties
    g = terr.groupby("County")
    out = pd.DataFrame({
        "any_ercot_utility": g.is_ercot.any(),
        "ercot_customer_share": (g.w_ercot.sum() / g.w.sum()).where(g.in_sales.all()),
        "utilities": g["Utility Name"].agg("; ".join),
    })
    return out


def trim_to_ercot(counties, utils):
    c = counties.merge(utils, left_on="county", right_index=True, how="left")
    reason = pd.Series(None, index=c.index, dtype=object)
    reason[c.ercot_customer_share < 0.15] = "EIA-861: <15% of customers on ERCOT utilities"
    reason[c.any_ercot_utility == False] = "EIA-861: no ERCOT utility"  # noqa: E712
    reason[c.zcta_coverage < 0.02] = "not in ERCOT ZIP table"
    c["outside_reason"] = reason
    c["zone_zip_table"] = c.zone          # what ERCOT's ZIP table alone says
    c.loc[reason.notna(), "zone"] = None
    return c


def place_generators(zones):
    gens = pd.read_parquet(PROCESSED / "eia860m_ercot_generators.parquet")
    pts = gpd.GeoDataFrame(gens, geometry=gpd.points_from_xy(gens.longitude, gens.latitude),
                           crs=4326).to_crs(CRS)
    inside = gpd.sjoin(pts, zones[["zone", "geometry"]], how="left", predicate="within")
    inside = inside[~inside.index.duplicated()]
    gens["zone"] = inside["zone"].values
    gens["zone_nearest"] = gens["zone"].isna()
    if gens.zone_nearest.any():
        miss = pts[gens.zone_nearest.values]
        near = gpd.sjoin_nearest(miss, zones[["zone", "geometry"]], how="left", distance_col="dist_m")
        near = near[~near.index.duplicated()]
        gens.loc[near.index, "zone"] = near["zone"]
        gens.loc[near.index, "zone_distance_km"] = (near["dist_m"] / 1000).round(1)
    return gens


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force-download", action="store_true")
    args = ap.parse_args()
    for d in (RAW, PROCESSED, FINAL):
        d.mkdir(parents=True, exist_ok=True)
    if not (PROCESSED / "eia860m_ercot_generators.parquet").exists():
        raise SystemExit("Run capacity_pipeline.py first (needs the generator table).")

    print("Downloading ERCOT ZIP->zone table and Census boundaries ...")
    paths = fetch(args.force_download)

    print("Building weather zones ...")
    z = zip_to_zone(paths["zip_to_zone"])
    state = gpd.read_file(f"zip://{paths['state']}")
    texas = state[state.STUSPS == "TX"].to_crs(CRS)[["NAME", "geometry"]]
    counties, n_zcta = county_zones(z, paths, texas)
    counties = trim_to_ercot(counties, county_utilities(paths["eia861"]))

    zones = (counties.dropna(subset=["zone"]).dissolve(by="zone", as_index=False)
             [["zone", "geometry"]])
    zones["zone_name"] = zones.zone.map(ZONE_NAMES)
    zones["load_column"] = "load_" + zones.zone + "_mw"
    zones["area_km2"] = (zones.area / 1e6).round(0)
    zones["n_counties"] = zones.zone.map(counties.zone.value_counts())

    print("Placing generators in zones ...")
    gens = place_generators(zones)

    zones.to_parquet(PROCESSED / "ercot_weather_zones.parquet", index=False)
    texas.to_parquet(PROCESSED / "texas_outline.parquet", index=False)
    pd.DataFrame(counties.drop(columns="geometry")).to_parquet(
        PROCESSED / "ercot_county_zones.parquet", index=False)
    gens.to_parquet(PROCESSED / "ercot_generators_zoned.parquet", index=False)

    # ------------------------------------------------------------ validation
    zoned = counties.dropna(subset=["zone"])
    op = gens[gens.status != "(RE) Retired"]
    lines = [
        "ERCOT weather zone geography -- validation",
        "=" * 44,
        f"ZIP codes in ERCOT table:          {len(z):,}",
        f"  matched to a Census ZCTA shape:  {n_zcta:,} ({n_zcta / len(z):.0%}; the rest are PO-box/unique ZIPs)",
        f"Texas counties:                    {len(counties)}",
        f"  assigned to an ERCOT zone:       {len(zoned)}",
        f"  outside ERCOT:                   {counties.zone.isna().sum()}",
        f"  split between zones (<90% one zone): {(zoned.zone_share < 0.9).sum()}",
        "",
        "Counties outside ERCOT (zone_zip_table = what ERCOT's ZIP table alone says):",
        counties[counties.zone.isna()][["county", "zone_zip_table", "ercot_customer_share",
                                        "outside_reason"]]
        .sort_values(["outside_reason", "county"]).round(2).to_string(index=False),
        "",
        "Zones:",
        zones[["zone", "zone_name", "n_counties", "area_km2"]].to_string(index=False),
        "",
        "Counties split between zones (assigned to majority zone):",
        zoned[zoned.zone_share < 0.9][["county", "zone", "zone_share"]]
        .sort_values("zone_share").round(2).to_string(index=False),
        "",
        f"Generators: {len(gens):,} ({len(op):,} not retired)",
        f"  inside a zone shape:  {(~gens.zone_nearest).sum():,}",
        f"  assigned to nearest zone: {gens.zone_nearest.sum():,} "
        f"(max distance {gens.zone_distance_km.max() if 'zone_distance_km' in gens else 0} km)",
        "",
        "Non-retired nameplate MW by zone and category:",
        op.pivot_table(index="zone", columns="category", values="nameplate_mw",
                       aggfunc="sum", fill_value=0).round(0).astype(int).to_string(),
    ]
    report = "\n".join(lines)
    (FINAL / "geo_validation.txt").write_text(report)
    print("\n" + report)
    print(f"\nDone. Zones: {PROCESSED / 'ercot_weather_zones.parquet'}")


if __name__ == "__main__":
    main()
