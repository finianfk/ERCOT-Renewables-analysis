# Data dictionary and pipeline details (DSCI 311)

Paths below are relative to this `data/` folder; scripts live in `../pipelines/`
and commands are run from the repository root.

Research question: *With rising extreme-weather risk, does Texas's investment in
renewables make a noticeable difference to grid supply during extreme demand
events?*

`ercot_pipeline.py` downloads public ERCOT and EIA data, cleans it, and merges it
into one hourly table (`final/hourly_panel.parquet`) for 2018–2025.
`capacity_pipeline.py` builds monthly installed capacity from EIA-860M, and
`weather_pipeline.py` builds hourly NOAA weather by zone; `load_panel()`
attaches both to every hour.

## Running it

```bash
python pipelines/capacity_pipeline.py               # installed capacity (~100 MB first run)
python pipelines/ercot_pipeline.py                  # 2018–2025, all sources (~10 min first run)
python pipelines/ercot_pipeline.py --skip-eia       # ERCOT only, faster
python pipelines/ercot_pipeline.py --start 2019 --end 2024
python pipelines/ercot_pipeline.py --force-download # ignore cached raw files
python pipelines/geo_pipeline.py                    # weather zone map shapes (~80 MB first run; needs geopandas)
python pipelines/weather_pipeline.py                # NOAA hourly weather (~160 MB first run; run after ercot_pipeline.py)
```

Requires `pandas`, `openpyxl`, `pyarrow`, `requests` (all included in Anaconda).
`geo_pipeline.py` and `load_zones()` also need geopandas, installed with
`pip install "geopandas<1.1" "pyproj<3.7" pyogrio` (these versions have
prebuilt wheels for numpy 1.26, so nothing else gets upgraded).
No API keys are needed for this stage. Downloads are cached in `raw/`, so
rerunning only re-parses.

Load the result in Python with `load_data.py` (it builds the panel first if
it doesn't exist yet):

```python
from load_data import load_panel, load_source

df = load_panel()                                   # all columns, 2018–2025
df = load_panel(start=2021, end=2024)               # a range of years
df = load_panel(groups=["load", "generation"])      # column groups: load, generation, eia, capacity, weather
df = load_panel(capacity=False)                     # skip the capacity columns
df = load_panel(weather=False)                      # skip the weather columns
cap = load_capacity()                               # monthly capacity table (long=True for per-category rows)
df = load_panel(groups=["load"], columns=["gen_wind_mw"])  # group + individual columns
df = load_panel(index="local")                      # Texas-time index, for resampling
daily_peak = df.resample("D")["load_ercot_mw"].max()

eia = load_source("eia930")                         # one source before merging: load, fuelmix, eia930, generators
zones, texas = load_zones(outline=True)             # weather zone polygons (GeoDataFrame) + Texas outline
gens = load_source("generators_zoned")              # every ERCOT generator with its weather zone
stations = load_source("station_list")              # NOAA stations: zone, lat/lon, coverage
wx = load_source("weather_stations")                # hourly readings for each station (long format)
```

`python pipelines/load_data.py` prints a summary (column groups, yearly peak load,
average wind + solar). From a notebook in `notebooks/`, first run
`import sys; sys.path.insert(0, "../pipelines")` (the three project notebooks already do).

## Folder layout

| Path (from repo root) | Contents |
|---|---|
| `data/raw/` | Original downloads, never edited (git-ignored; the pipelines re-download them) |
| `data/processed/` | One cleaned hourly table per source |
| `data/final/` | `hourly_panel.parquet` (use this), `hourly_panel.csv` (same data), `data_quality_report.txt`, `capacity_validation.txt`, `geo_validation.txt`, `population_validation.txt`, `weather_quality_report.txt`, `last_run.log` |
| `data/analysis/` | `analysis_panel.parquet`: EDA panel + modeling variables, built by `pipelines/build_analysis_data.py` |
| `pipelines/ercot_pipeline.py` | Downloads, cleans and merges the data |
| `pipelines/capacity_pipeline.py` | Builds monthly installed capacity from EIA-860M |
| `pipelines/geo_pipeline.py` | Builds weather zone map shapes and assigns generators to zones |
| `pipelines/population_pipeline.py` | Adds Census county population (2020–2025) to the county map and weather zones |
| `pipelines/weather_pipeline.py` | Downloads NOAA GHCNh hourly station data and builds zone and ERCOT-wide weather |
| `pipelines/load_data.py` | `load_panel()` / `load_capacity()` / `load_source()`: load the data as a DataFrame |
| `pipelines/eda_helpers.py` | Shared EDA definitions (extreme hours, seasons, events) and `load_eda_panel()` |
| `notebooks/` | `01_data_exploration.ipynb`, `02_eda.ipynb`, `03_inference.ipynb` |
| `claude/` | Instructions used with Claude Code (AI-use disclosure) |

## Sources

| Source | Publisher | URL | Native format |
|---|---|---|---|
| Hourly load by weather zone ("Native Load") | ERCOT | https://www.ercot.com/gridinfo/load/load_hist | One Excel file per year, hourly, Central time |
| Generation by fuel ("Fuel Mix Report") | ERCOT | https://www.ercot.com/gridinfo/generation | One Excel workbook per year with a sheet per month; rows = day × fuel, columns = 96 fifteen-minute intervals (MWh) |
| Hourly balancing authority data (EIA-930) | U.S. EIA | https://www.eia.gov/electricity/gridmonitor/ | Six-month CSVs covering every U.S. balancing authority; filtered to `ERCO`, UTC |
| Generator inventory (EIA-860M) | U.S. EIA | https://www.eia.gov/electricity/data/eia860m/ | One Excel file per month listing every U.S. generator ≥ 1 MW (Operating, Planned, Retired sheets); filtered to balancing authority `ERCO` |
| Weather zone by ZIP code | ERCOT Load Profiling Guide, Appendix D (May 2024), sheet `ZipToZone` | https://www.ercot.com/mktrules/guides/loadprofiling/current | Excel; 2,476 ZIP codes → 8 weather zone codes |
| ZIP areas (ZCTA), counties, states | U.S. Census cartographic boundary files (2020 ZCTA, 2023 county/state, 1:500k) | https://www.census.gov/geographies/mapping-files/time-series/geo/cartographic-boundary.html | Shapefiles (zipped) |
| County population estimates (Vintage 2025) | U.S. Census Bureau, Population Estimates Program | https://www2.census.gov/programs-surveys/popest/datasets/2020-2025/counties/totals/co-est2025-alldata.csv | CSV; July 1 resident population by county, 2020–2025 |
| Hourly weather observations (GHCNh) | NOAA National Centers for Environmental Information, Global Historical Climatology Network – hourly | https://www.ncei.noaa.gov/products/global-historical-climatology-network-hourly | One parquet per station per year; readings at irregular times (mostly :53 past the hour), UTC, °C and m/s, with quality codes |
| Utility service territories | U.S. EIA Form 861 (2024) | https://www.eia.gov/electricity/data/eia861/ | Excel: utility × county, and customers by utility × balancing authority |

## How the data is processed

1. **Time zones.** ERCOT uses Central Prevailing Time with "hour ending" labels.
   The spring-forward day has 23 hours and the fall-back day has 25 (the repeated
   hour is flagged "DST"). Every timestamp is converted to UTC, where each hour
   is unique, and the sources are joined on `hour_ending_utc`.
   *Check:* hourly generation matches load to within about 0.5% on every hour,
   including the daylight-saving transitions.
2. **15-minute → hourly.** Fuel mix values are MWh per 15-minute interval. The four
   intervals in an hour are summed, so the hourly value in MWh equals the average
   MW over that hour.
3. **Settlement versions.** When a fuel mix day has several settlement versions,
   the most final one is kept (True-Up > Final > Initial).
4. **EIA-930 columns.** EIA's cleaned "(Adjusted)" series is used where it exists,
   and the raw series otherwise. EIA split solar and wind into "with/without
   integrated battery storage" in later files; those parts are summed.

## Data dictionary (`final/hourly_panel.parquet`)

All power values are **average MW over the hour** (equivalently MWh in that hour).

### Time

| Column | Description |
|---|---|
| `hour_ending_utc` | End of the hour, UTC. **Primary key**: unique, no gaps |
| `hour_ending_local` | Same instant in America/Chicago time (with UTC offset) |
| `date_local` | Local calendar date the hour belongs to |
| `hour_ending` | ERCOT-style hour label, 1–24 (repeats on the fall-back day, skips on the spring-forward day) |
| `year`, `month`, `day_of_week` | Local calendar fields (`day_of_week`: Monday = 0) |

### Load (ERCOT Native Load)

| Column | Description |
|---|---|
| `load_ercot_mw` | Total ERCOT load |
| `load_coast_mw` | Coast weather zone (Houston) |
| `load_east_mw` | East (Tyler) |
| `load_far_west_mw` | Far West (Midland/Odessa; Permian Basin) |
| `load_north_mw` | North (Wichita Falls) |
| `load_north_central_mw` | North Central (Dallas–Fort Worth) |
| `load_south_mw` | South (Corpus Christi, Rio Grande Valley) |
| `load_south_central_mw` | South Central (Austin, San Antonio) |
| `load_west_mw` | West (Abilene, San Angelo) |

**Caution:** during Winter Storm Uri (Feb 15–18, 2021) ERCOT shed load, so recorded
load is far below what demand would have been.

### Generation (ERCOT Fuel Mix)

| Column | Description |
|---|---|
| `gen_wind_mw` | Wind |
| `gen_solar_mw` | Solar |
| `gen_gas_cc_mw` | Natural gas, combined cycle |
| `gen_gas_steam_ct_mw` | Natural gas, steam turbines, simple-cycle turbines, reciprocating engines |
| `gen_gas_total_mw` | Sum of the two gas columns |
| `gen_coal_mw` | Coal |
| `gen_nuclear_mw` | Nuclear |
| `gen_hydro_mw` | Hydro |
| `gen_biomass_mw` | Biomass |
| `gen_other_mw` | Other. **Includes battery discharge**, which this report does not break out |
| `gen_storage_charging_mw` | "WSL" (Wholesale Storage Load): battery charging, **negative** values. Reported from 2022 on; missing before that |
| `gen_wind_solar_mw` | Wind + solar |
| `net_load_mw` | `load_ercot_mw − gen_wind_solar_mw`: demand left for dispatchable resources |
| `fuelmix_intervals` | Number of 15-minute intervals in the hour (4 normally) |

### EIA-930 (cross-check, and battery discharge)

| Column | Description |
|---|---|
| `eia_demand_mw` | Demand |
| `eia_demand_forecast_mw` | Day-ahead demand forecast |
| `eia_net_generation_mw` | Total net generation |
| `eia_interchange_mw` | Net flows with neighboring systems (ERCOT's DC ties) |
| `eia_coal_mw`, `eia_gas_mw`, `eia_nuclear_mw`, `eia_hydro_mw` | Generation by fuel. Fuel breakdown starts July 2018 (missing Jan–Jun 2018) |
| `eia_solar_mw`, `eia_wind_mw` | Solar and wind (with and without integrated batteries) |
| `eia_battery_mw` | **Battery storage net output** (discharge positive). Reported only from Oct 23, 2024 |
| `eia_other_mw` | Other sources |

### Installed capacity (EIA-860M, added by `load_panel()`)

Monthly values, matched to each hour by local year and month. Nameplate MW.

| Column | Description |
|---|---|
| `cap_wind_mw`, `cap_solar_mw` | Installed wind / solar |
| `cap_storage_mw` | Battery (and flywheel) power capacity |
| `cap_storage_mwh` | Battery energy capacity (how long batteries can discharge) |
| `cap_gas_cc_mw`, `cap_gas_steam_ct_mw` | Gas, split the same way as the fuel mix columns |
| `cap_coal_mw`, `cap_nuclear_mw`, `cap_hydro_mw`, `cap_biomass_mw`, `cap_other_mw` | Other fuels (other = oil, petroleum coke, waste heat, misc.) |
| `cap_wind_solar_mw`, `cap_total_mw` | Wind + solar; all categories |
| `cf_wind`, `cf_solar`, `cf_wind_solar`, `cf_nuclear`, `cf_coal`, `cf_gas_cc` | Capacity factor = `gen_*_mw` ÷ `cap_*_mw` (0 to ~1) |

How it's built: the latest EIA-860M file lists every ERCOT generator with its
operating start month, and its Retired sheet lists retirements. A generator
counts in a month if it started on or before that month and hadn't retired.
`load_capacity(long=True)` also gives net summer and net winter capacity (what
a plant can actually deliver in each season), which matters for headroom.

Check against what EIA published each December (`final/capacity_validation.txt`):
coal and nuclear match exactly, wind and solar are mostly within ~2%, gas types
within ~3–6% (units reclassified between combined-cycle and simple-cycle,
offsetting each other). Batteries differ most (−42% to +27%) because new
batteries are often reported to EIA months late; the reconstruction uses EIA's
corrected start dates, so it's likely more accurate.

### Weather zone geography (`geo_pipeline.py`, loaded with `load_zones()`)

Map shapes for ERCOT's 8 weather zones, the same zones as the `load_*_mw`
columns. These are for maps and for grouping generators by region; they
don't change any number in the hourly panel.

How the zones are built:
1. ERCOT defines weather zones by ZIP code. Each ZIP is matched to its Census
   ZIP area (ZCTA); PO-box-only ZIPs have no shape and drop out (74% match).
2. ZIP areas leave gaps over empty land, so each Texas county goes to the zone
   holding most of its ZIP-area land, and the counties are merged into zones.
3. ERCOT's ZIP table also lists ZIPs outside the ERCOT grid (El Paso, Beaumont,
   the Panhandle), so counties are dropped if EIA-861 shows no ERCOT utility
   there, or under ~15% of estimated customers on ERCOT utilities. 45 of 254
   counties end up outside ERCOT; each has an `outside_reason`.
4. Generators are placed by latitude/longitude; 26 that sit just outside the
   shapes (Panhandle wind and solar tied into ERCOT, and an Oklahoma gas plant
   with a direct tie) get the nearest zone and `zone_nearest = True`.

| Table | Grain | Key columns |
|---|---|---|
| `load_zones()` | 1 row per zone (8), polygons in EPSG:3083 (Texas Albers, equal-area) | `zone` (e.g. `far_west`), `zone_name`, `load_column` (e.g. `load_far_west_mw`), `area_km2`, `n_counties` |
| `load_source("county_zones")` | 1 row per Texas county (254) | `county_fips`, `county`, `zone` (None = outside ERCOT), `zone_zip_table` (ERCOT table alone), `zone_share`, `zcta_coverage`, `ercot_customer_share`, `outside_reason` |
| `load_source("generators_zoned")` | 1 row per generator (2,568, incl. retired) | the EIA-860M generator columns + `zone`, `zone_nearest`, `zone_distance_km` |

To get installed capacity by zone in a month, filter generators that started
on or before it and hadn't retired (`operating_month`, `retirement_month`),
then group by `zone` and `category`.

### County population (`population_pipeline.py`, loaded with `load_counties()`)

Run after `geo_pipeline.py`: `python pipelines/population_pipeline.py`. Returns a GeoDataFrame,
1 row per Texas county (254), EPSG:3083 like `load_zones()`.

| Column | Meaning |
|---|---|
| `county_fips`, `county` | 5-digit FIPS code, county name |
| `zone`, `zone_name` | ERCOT weather zone from the county crosswalk (None = outside ERCOT) |
| `pop_2020` … `pop_2025` | Census resident population estimate, July 1 of each year |
| `land_km2` | Land area (Census `ALAND`) |
| `density_2025` | `pop_2025 / land_km2`, people per km² |

Check (`final/population_validation.txt`): the county sum equals the Census Texas total
(31,709,821 in 2025). About 7% of Texans live in counties outside ERCOT. Zone totals use
whole-county assignment, so border counties are approximate.

### Weather (NOAA GHCNh, added by `load_panel()`)

Joined on `hour_ending_utc`. 17 airport stations: two per weather zone, three
in Far West (Wink's coverage drops to ~38% in 2025, so Odessa was added).

| Zone | Stations |
|---|---|
| Coast | Houston Intercontinental, Houston Hobby |
| East | Tyler, Lufkin |
| Far West | Midland, Wink, Odessa |
| North | Wichita Falls, Paris |
| North Central | Dallas/Fort Worth, Waco |
| South | Corpus Christi, Brownsville |
| South Central | Austin Bergstrom, San Antonio |
| West | Abilene, San Angelo |

| Column | Description |
|---|---|
| `temp_<zone>_f`, `dewpoint_<zone>_f` | Average temperature / dew point of the zone's stations that hour, °F |
| `temp_ercot_f`, `dewpoint_ercot_f` | Load-weighted average of the zones: each zone weighted by its share of ERCOT load that year (Houston + DFW ≈ 55–60%) |
| `wind_ercot_mph` | Average surface wind speed across stations (airport anemometers, not hub-height wind at wind farms) |
| `cdh_ercot`, `hdh_ercot` | Cooling / heating degree-hours: °F above / below 65 °F, from `temp_ercot_f` |
| `n_stations` | Stations reporting a temperature that hour (max 17) |

How it's built:
1. Keep readings that passed NOAA's quality checks (codes 0, 1, 4, 5, 9, A) and are physically plausible.
2. Average readings into hour-ending UTC slots: a 13:53 UTC reading belongs to the hour ending 14:00 UTC.
3. Interpolate gaps of up to 3 hours per station; longer gaps stay missing.
4. Zone = mean of its available stations; ERCOT-wide = load-weighted zone average, renormalized over zones with data.

Checks (`final/weather_quality_report.txt`):
- Every station falls inside its assigned zone on the weather zone map.
- Station coverage is 97–100%, except Wink (90%).
- `temp_ercot_f` is never missing. Only 1 zone-hour of temperature is missing in the whole period.
- Coldest hour: DFW zone 1.0 °F on Feb 16, 2021 at 7 am (Uri). Hottest: 108.5 °F on Aug 20, 2023.
- The warmest hour of the day is 3–4 pm local time, confirming the time alignment with the load data.

The EDA flags built on this (`extreme_heat`, `extreme_cold`) are in `pipelines/eda_helpers.py`.

### Cross-source agreement (2018–2025)

| Comparison | Correlation | Median absolute difference |
|---|---|---|
| ERCOT load vs EIA demand | 0.9998 | 0.2% |
| ERCOT wind vs EIA wind | 0.9997 | 0.2% |
| ERCOT solar vs EIA solar | 0.9998 | 1.4% |

## Known limitations

- **Battery discharge** is not separate in ERCOT's fuel mix; it's inside
  `gen_other_mw`. The yearly maximum of `gen_other_mw` tracks `eia_battery_mw`
  almost exactly (2024: 3,850 vs 3,867 MW; 2025: 8,720 vs 8,664 MW), and before
  batteries it stays under about 400 MW. So for 2022–2024, `gen_other_mw` is a
  reasonable proxy for battery discharge; state that assumption in your paper.
- **`cf_solar` above 1** in about 3% of solar hours (median 1.04): new solar
  farms produce test power before the commercial start month EIA records.
  Cap at 1 or drop those hours as a robustness check.
- **Capacity is monthly**, so a plant that starts mid-month counts for the whole month.
- **Uri load shedding** (Feb 2021): recorded load understates demand.
- **Generation is not available by zone.** ERCOT's fuel mix is system-wide.
  By zone you have installed capacity (where plants are), not hourly output.
- **Zone borders are approximate** (whole counties; border counties are split
  in reality). See `final/geo_validation.txt`.
- **Weather comes from airport stations**, two or three per zone, so it's a point
  sample, not a zone-wide average. Surface wind at airports doesn't represent
  wind-farm conditions (hub height, rural West Texas).
- **Old fuel mix files** (pre-2016) are `.xls` and need the `xlrd` package if you
  extend the start year.

## Planned next stages

0. ~~Weather zone geography~~ (done: `geo_pipeline.py`).
1. ~~Weather~~ (done: `weather_pipeline.py`).
2. **Grid stress**: real-time hub prices, ORDC reserve adders, outage capacity.
