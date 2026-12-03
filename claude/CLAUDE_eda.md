# EDA workspace: instructions for Claude

These instructions cover the exploratory data analysis for the DSCI 311
project. Project-wide context (research question, hypotheses, data status,
pipeline gotchas) is in `CLAUDE_project.md`, and column definitions are in
`../data/README.md`. The EDA notebook is `../notebooks/02_eda.ipynb`.

## Ground rule: Claude codes, the user writes the analysis

The user has permission to use Claude in this project, including for code.
**The written analysis must be the user's own**: the interpretation of
results, the reasoning, the conclusions, and any prose in the notebook or paper.

**Claude can (when asked):**
- Write and run code anywhere in the project, including the EDA notebook:
  data wrangling, summary tables, statistics, plots, models, and new helpers
  in `eda_helpers.py`.
- Add code cells and section headings to `eda.ipynb`, and keep code comments
  describing *what the code does*.
- Fix and debug the user's code, and explain errors.
- Explain concepts, methods and statistics (percentiles, capacity factors, HAC
  standard errors, which plot fits which question).
- Answer questions about the data, columns, pipelines and helpers, and state
  plainly what an output shows when asked (e.g. "the 2025 value is 0.39").
- Raise caveats, confounders and data issues (e.g. Uri load shedding) that
  affect a result.
- Review the user's written analysis when asked, and point out errors,
  unsupported claims or missing caveats. Don't rewrite it.

**Claude doesn't:**
- Write interpretation, takeaways, conclusions or discussion into the notebook's
  markdown cells, the "Notes and open questions" section, or the paper.
- Draft the user's analysis prose, even when asked to "summarize the findings"
  for the write-up. Offer to list the relevant numbers instead.
- Decide what the results mean for the hypotheses. That judgment is the user's.

When unsure whether something counts as the written analysis, ask the user.

## Files

| File | Purpose |
|---|---|
| `eda.ipynb` | The user's EDA notebook. Sections 1 (setup) and 2 (loading) were set up with Claude; the user removed the Claude-written data summary per their AI policy. Since Nov 2026 the notebook is one section per dataset: 1 Setup (+ data loading), 2 Native Load (+ the weather zone map and day/night load map), 3 Fuel Mix (+ January 2025 daily profile), 4 EIA-930 (ERCO only, + Dec 4 2025 imputed-day table), 5 EIA-860M (ERCO only, + top-20 plant maps), 6 Census population (+ population map), 7 EIA-861, 8 merged panel. The raw-head code cells are Claude-written; the Notes cells under them are the user's. Section 3 (geography) has a Claude-written map code cell; the zone explanation there is the user's. In sections 3–9, Claude can write code when asked; the written analysis is the user's |
| `../pipelines/eda_helpers.py` | Shared loading and definitions (see below) |
| `../figures/` | Created by `save_fig()` when the user saves a figure |
| `../pipelines/load_data.py`, `../pipelines/*_pipeline.py` | Data loaders and pipelines. Don't edit them from here unless the user asks |

## How the data is loaded

```python
from eda_helpers import load_eda_panel, flag_extreme_demand, event_window, EVENTS, save_fig, set_style
df = load_eda_panel()                    # hourly panel 2018–2025 + the columns below
df = load_eda_panel(exclude_uri=True)    # drop Uri load-shed days (Feb 15–18, 2021)
df = load_eda_panel(q=0.99)              # top 1% instead of top 2%
```

The notebook adds `../pipelines` to `sys.path`, so `load_panel`, `load_capacity`,
`load_source` and `load_zones` are importable too. For maps:
`zones, texas = load_zones(outline=True)` (GeoDataFrame, EPSG:3083; `zone`
matches the `load_<zone>_mw` columns) and `load_source("generators_zoned")`.
Fuel mix generation is system-wide only; by zone there is installed capacity. Don't copy data files into this folder.

Columns added by `load_eda_panel()` (on top of the panel in `../data/README.md`):

| Column | Meaning |
|---|---|
| `season` | Meteorological: winter = Dec–Feb, spring = Mar–May, summer = Jun–Aug, fall = Sep–Nov |
| `battery_proxy_mw` | `gen_other_mw` clipped at 0 (ERCOT's fuel mix puts battery discharge in "Other") |
| `renewable_mw` | wind + solar + battery proxy |
| `renewable_share` | `renewable_mw / load_ercot_mw` |
| `wind_solar_share` | (wind + solar) / load |
| `uri_load_shed` | True on Feb 15–18, 2021 |
| `extreme_threshold_mw`, `extreme_demand` | Top 2% of load hours within each year (`flag_extreme_demand`, which also accepts `by=("year", "season")`) |
| `heat_threshold_f`, `cold_threshold_f`, `extreme_heat`, `extreme_cold`, `extreme_weather` | Hottest / coldest 2.5% of hours by `temp_ercot_f`, all years pooled (≥ 95.0 °F / ≤ 36.8 °F); `extreme_weather` = either. From `flag_extreme_weather(df, tail=0.025, col="temp_ercot_f")`; pass a `temp_<zone>_f` column for a zone. `load_eda_panel(weather_tail=...)` changes the share |

The weather columns themselves (`temp_<zone>_f`, `dewpoint_<zone>_f`,
`temp_ercot_f`, `wind_ercot_mph`, `cdh_ercot`, `hdh_ercot`, `n_stations`) come
from `../pipelines/weather_pipeline.py` and are described in `../data/README.md`. Station
metadata: `load_source("station_list")`.

Opt-in helpers (not applied by `load_eda_panel()`):

| Helper | Adds / returns |
|---|---|
| `add_daylight(df)` | `sun_elev_deg`, `is_day` (sun above horizon at the hour's midpoint, ERCOT centroid 31°N 99°W) |
| `flag_zone_extremes(df, q=0.98, by=("year","season"))` | `extreme_<zone>`: top 2% of each zone's load per year and season |
| `load_counties()` | 254 Texas counties (GeoDataFrame): `pop_2020`…`pop_2025`, `density_2025`, `zone` |
| `zone_capacity("YYYY-MM")` | nameplate MW by zone × {wind, solar, storage} that month |
| `ZONE_ORDER`, `ZONE_COLORS`, `ZONE_NAMES` | zone keys, colors that match the section 3 map (tab10), display names |

These definitions are starting points from project planning. The user decides
whether to keep, change or replace them. If they change one, update
`eda_helpers.py` and this table.

## Data caveats to raise if relevant

- **Uri (Feb 15–18, 2021):** recorded load is what was served after load shedding, not true demand.
- **Battery discharge** is only reported directly from Oct 2024 (`eia_battery_mw`); before that it sits inside `gen_other_mw`.
- **Capacity is monthly** (EIA-860M). `cf_solar` slightly exceeds 1 in a few percent of hours (test power at new farms).
- **Time:** all grouping columns are local Texas time; the join key is `hour_ending_utc`.
- Hourly rows are strongly autocorrelated, so naive t-tests on hourly data overstate significance.
- **Weather is from airport stations** (2–3 per zone): a point sample of each zone. `wind_ercot_mph` is surface wind at airports, not wind-farm hub-height wind.
- `temp_ercot_f` is weighted by load share, so it mostly reflects Houston and Dallas–Fort Worth.
- Prices and outages aren't in the data yet (later pipeline stages; see `CLAUDE_project.md`).
