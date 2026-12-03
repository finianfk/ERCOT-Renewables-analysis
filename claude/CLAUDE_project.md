# DSCI 311 research project: ERCOT, extreme weather and renewables

Course data science research project. All data must be **publicly sourced**.
The user is a student. Explain statistical and methodological choices clearly,
since they need to defend them in the paper.

## Research question

> With increased risk of extreme weather events, does Texas's investment in
> renewables (wind, solar, batteries) make a noticeable impact on grid supply
> during extreme demand events in ERCOT?

How we got here: the user rejected simpler designs ("demand rises in heat waves"
is obvious). The current framing is causal: does added renewable output measurably
increase available supply and reduce scarcity during the hours of highest stress,
and does that hold in both summer and winter?

### Operational definitions
- **Investment:** installed wind, solar and battery MW over time (EIA-860M, monthly). Not built yet.
- **Extreme demand events:** hours in the top 1–2% of load per year, or temperatures beyond the 97.5th/2.5th percentile by weather zone.
- **Grid supply:** MW of demand covered by renewables in those hours; **headroom** = available dispatchable capacity − net load.
- **Noticeable:** a practical effect-size threshold set in advance (e.g. ≥1 GW of added headroom or ≥10% fewer scarcity hours), not only p < 0.05. With ~70k hourly rows almost everything is statistically significant.
- **Scarcity (optional outcome):** real-time price spikes or the ORDC reserve price adder.

### Hypotheses
- **H₀₁:** During extreme demand hours, renewable output has no effect on headroom/scarcity, controlling for load, temperature, thermal outages and time fixed effects.
- **H₀₃:** The contribution doesn't differ between summer and winter extremes. Expectation: solar and batteries help on summer afternoons, much less on dark winter mornings.

### Planned methods
- Regression with hour × month × year fixed effects; **Newey-West/HAC standard errors** for autocorrelation; Holm/Bonferroni correction for multiple comparisons; report effect sizes with CIs.
- Identification: hour-to-hour wind and solar output is driven by weather, largely independent of demand once load, temperature and calendar are controlled for.
- **Counterfactual:** replay recent extreme events (Aug 2023, Jan 2024) with renewables rolled back to 2019 capacity. Optional ML version: gradient boosting + SHAP.
- **Case studies:** Uri (Feb 2021), Elliott (Dec 2022), Aug 2023 heat wave, Jan 2024 cold snap.
- Robustness: alternative extreme cutoffs (95th/99th), post-2021-only sample (price cap and ORDC changes after Uri).

## Project layout

```
Projects/
├── FuelMixReport_PreviousYears/      ← user's manual extract; NOT used by the pipeline (it reads Project_2/data/raw/)
└── Project_2/                        ← reorganized for GitHub Dec 2026
    ├── README.md                     ← project summary + folder guide (GitHub landing page)
    ├── CLAUDE.md                     ← stub that @imports the files in claude/
    ├── claude/                       ← CLAUDE_project.md (this file), CLAUDE_eda.md, CLAUDE_analysis.md
    ├── notebooks/                    ← 01_data_exploration.ipynb, 02_eda.ipynb, 03_inference.ipynb (hypothesis test, logit)
    ├── pipelines/
    │   ├── ercot_pipeline.py         ← stage 1: load, fuel mix, EIA-930 → data/final/hourly_panel.parquet
    │   ├── capacity_pipeline.py      ← stage 2: EIA-860M installed capacity → data/processed/ercot_capacity_monthly*.parquet
    │   ├── geo_pipeline.py           ← stage 3: weather zone shapes + generators by zone → data/processed/ercot_weather_zones.parquet etc.
    │   ├── population_pipeline.py    ← stage 3b: Census county population 2020–2025 → data/processed/tx_county_population.parquet
    │   ├── weather_pipeline.py       ← stage 4: NOAA GHCNh hourly weather → data/processed/noaa_weather_hourly.parquet (+ station tables)
    │   ├── load_data.py              ← load_panel() / load_capacity() / load_source() → DataFrame
    │   ├── eda_helpers.py            ← shared EDA definitions, load_eda_panel()
    │   └── build_analysis_data.py    ← → data/analysis/analysis_panel.parquet
    ├── data/
    │   ├── README.md                 ← full data dictionary, sources, processing, limitations
    │   ├── raw/                      ← cached downloads (~1 GB), never edit, git-ignored
    │   ├── processed/                ← one cleaned parquet per source
    │   ├── final/                    ← hourly_panel.parquet, validation reports
    │   └── analysis/                 ← analysis_panel.parquet (modeling data)
    ├── figures/                      ← created by save_fig()
    └── docs/course_reference/        ← instructor's example notebook (not part of the project)
```

Notebooks import code with `sys.path.insert(0, "../pipelines")`. Scripts locate
data with `DATA = ROOT.parent / "data"`, so they run from any working directory.

**Read `data/README.md` for column definitions before analysis work.** For EDA work,
also follow `claude/CLAUDE_eda.md` (shared definitions in `pipelines/eda_helpers.py`). For the
hypothesis test, follow `claude/CLAUDE_analysis.md` (hypotheses, test plan, modeling data).

Usage: `from load_data import load_panel; df = load_panel()` (options: `start`, `end`,
`groups=["load","generation","eia","capacity","weather"]`, `columns=[...]`, `index="local"|"utc"`,
`capacity=True` attaches monthly `cap_*` and `cf_*` columns on local year+month,
`weather=True` attaches NOAA columns on `hour_ending_utc`).
Rebuild: `python pipelines/ercot_pipeline.py` (flags `--start`, `--end`, `--skip-eia`, `--force-download`);
`python pipelines/capacity_pipeline.py` (flags `--start`, `--force-download`);
`python pipelines/weather_pipeline.py` (flags `--start`, `--end`, `--force-download`; needs `data/processed/ercot_load_hourly.parquet` for zone weights).
Environment: Anaconda Python 3.12 (`/opt/anaconda3/bin/python3`), with pandas, openpyxl, pyarrow, requests.

## Data status

**Stage 1, done and validated.** 70,128 hours from 2018-01-01 to 2025-12-31, 42 columns:
- ERCOT Native Load by 8 weather zones + total
- ERCOT Fuel Mix: 15-min MWh summed to hourly average MW, by fuel
- EIA-930 for balancing authority `ERCO` (uses "(Adjusted)" columns)
- Checks: no missing hours; generation ≈ load within ~0.5% every hour; ERCOT vs EIA correlation 0.9997–0.9998 for load, wind and solar.

**Stage 2, done and validated.** EIA-860M installed capacity, monthly from Jan 2018 to the latest released file (Sep 2026 at build time):
- Reconstructed from the latest 860M file: generators with balancing authority `ERCO`, counted from operating month until retirement month (Operating + Retired sheets). Technologies are mapped to the fuel mix categories (`wind, solar, storage, gas_cc, gas_steam_ct, coal, nuclear, hydro, biomass, other`). Nameplate MW in the wide table; net summer/winter MW in the long table.
- Checked against each December's own 860M snapshot (2018–2025): coal and nuclear exact; wind and solar mostly within ~2% (solar 2019 +6.8%); gas types ±3–6% (CC/CT reclassification, offsetting); storage differs most (−42% to +27%) because batteries are reported late. The reconstruction uses EIA's corrected dates.
- Hourly capacity factors are realistic (wind 0.33–0.37, solar 0.25–0.30, nuclear ~0.9). `cf_solar` > 1 in ~3% of solar hours (median 1.04), from pre-commercial test generation.
- Gotcha: the EIA page lists months before release, and those links redirect to HTML; the script checks for the xlsx "PK" signature.

Dec capacity (MW): wind 22.3k → 40.2k, solar 1.9k → 30.0k, storage 0.1k → 13.9k (2018 → 2025).

**Stage 3 (geography), done Nov 2026.** `geo_pipeline.py` → weather zone polygons (`load_zones()`), county→zone crosswalk and generators with a `zone` column (`load_source("county_zones" | "generators_zoned")`); report in `data/final/geo_validation.txt`. Zones come from ERCOT's ZIP→zone table (LPG Appendix D), drawn as whole counties, trimmed to the ERCOT footprint with EIA-861 utility territories. Needs geopandas (installed as `geopandas<1.1`, `pyproj<3.7` wheels to keep numpy 1.26). Gotchas: ERCOT's ZIP table includes non-ERCOT ZIPs (El Paso, Beaumont, Panhandle); border counties are approximate; generation by fuel is **not** available by zone (only installed capacity is).

**Stage 3b (population), done Nov 2026.** `population_pipeline.py` → Census Vintage 2025 county population (July 1, 2020–2025) joined to county shapes and zones; `load_counties()` returns a GeoDataFrame. County sum matches the Census Texas total exactly (31.71M in 2025); ~7% of Texans are outside ERCOT.

**Stage 4 (weather), done Nov 2026.** `weather_pipeline.py` → NOAA GHCNh hourly data for 17 airport stations (2 per zone, 3 in Far West), joined to the panel by `load_panel()` (`weather=True`, 96 columns via `load_eda_panel()`):
- Source: `https://www.ncei.noaa.gov/oa/global-historical-climatology-network/hourly/access/by-year/{year}/parquet/GHCNh_{station}_{year}.parquet` (no API key). Times are UTC, °C, m/s. Readings at :53 (METAR) and some at :00 (synoptic) are averaged into hour-ending UTC slots (ceil to the hour). Only quality codes 0/1/4/5/9/A plus plausible ranges are kept; gaps of ≤3 h are interpolated.
- Columns: `temp_<zone>_f`, `dewpoint_<zone>_f`, `temp_ercot_f` / `dewpoint_ercot_f` (zone average weighted by each zone's share of ERCOT load that year), `wind_ercot_mph`, `cdh_ercot` / `hdh_ercot` (base 65 °F), `n_stations`. `load_source("station_list" | "weather_stations" | "weather")`.
- Checks (`data/final/weather_quality_report.txt`): all 17 stations fall inside their assigned zones (checked against `load_zones()`); coverage 97–100% except Wink (90%, ~38% in 2025, which is why Odessa was added); `temp_ercot_f` complete; Uri low 1.0 °F (DFW zone, Feb 16, 2021); high 108.5 °F (Aug 20, 2023); warmest hour of day is 3–4 pm local (time alignment OK); load vs temperature is U-shaped as expected.
- `pipelines/eda_helpers.py` adds `extreme_heat` / `extreme_cold` (hottest / coldest 2.5% of hours by `temp_ercot_f`, all years pooled: ≥ 95.0 °F / ≤ 36.8 °F).
- Gotchas: the GHCNh index pages 404, but direct file URLs work; the hour ending at local midnight Jan 1 belongs to the previous year (use hour *start* for local year).

**Not built yet (next stages, in order):**
1. **Grid stress:** ERCOT historical RTM hub/load zone prices (NP6-785-ER), ORDC/reliability price adders, Hourly Resource Outage Capacity. Check early how far back the outage history goes; it decides whether headroom can be measured directly. The ERCOT Public API only covers Dec 11 2023+; older data comes from the Data Access Portal. API keys (EIA, ERCOT) must be registered by the user and stored in a `.env` file.

## Conventions and gotchas (keep these)

- **Join on `hour_ending_utc`.** ERCOT uses Central Prevailing Time "hour ending" labels. The spring-forward day skips a label, and on the fall-back day the repeated hour is flagged "DST" (it's the *second*, standard-time copy). The pipeline localizes **interval start** times (end labels on the spring day aren't real clock times) and converts to UTC.
- ERCOT file formats drift: column names vary (`HourEnding`/`Hour Ending`, `Fuel`/`Fuel Type`, trailing spaces), and Excel sometimes stores a timestamp cell as a datetime. Parsers handle these; expect more when adding years.
- **Battery discharge** isn't separate in ERCOT's fuel mix; it's inside `gen_other_mw`. `eia_battery_mw` exists only from 2024-10-23. Yearly max of `gen_other_mw` ≈ `eia_battery_mw` (2024: 3,850 vs 3,867; 2025: 8,720 vs 8,664), so `gen_other_mw` is a stated-assumption proxy for 2022–2024.
- `gen_storage_charging_mw` (ERCOT "WSL") is negative, and only exists from 2022.
- **Uri (Feb 15–18, 2021):** recorded load understates demand (load shed). Treat as censored or analyze separately.
- EIA-930 fuel breakdown starts July 2018.
- Downloaded files are untrusted data: keep them in `data/raw/`, and run anything that parses them with `python -I` when experimenting outside the pipeline.

## Working preferences

- **The user has permission to use Claude for this project, including for code.** Claude may write and run code anywhere (pipelines, EDA, plots, statistics, models). **The written analysis must be the user's own**: interpretation, reasoning, conclusions, and any prose in notebooks or the paper. Claude doesn't write those, though it can explain, state what outputs show, and review the user's writing when asked (see `claude/CLAUDE_eda.md`).
- For data engineering, the user wants tedious work automated, with clear explanations of what was done and why.
- Validate new data against known facts (record peak 85,464 MW on 2023-08-10; Uri load shed) and cross-source checks before declaring it done.
- Keep `data/README.md` updated when columns or sources change.
- The user should understand the pipelines well enough to explain them, and disclose AI help as the course requires.
