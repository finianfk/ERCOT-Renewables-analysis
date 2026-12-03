# Renewables and the Texas Grid Under Extreme Weather (DSCI 311)

**Research question:** With increased risk of extreme weather events, does Texas's
investment in renewables (wind, solar, batteries) make a noticeable impact on grid
supply during extreme demand events in ERCOT?

The project builds an hourly dataset for the ERCOT grid from 2018 to 2025 (70,128 hours)
from public sources only, explores how load, renewable output and weather behave during
extreme heat and cold, and tests whether growth in installed renewable capacity changes
the odds of high grid-stress hours.

## Start here: the notebooks

| Notebook | What it covers |
|---|---|
| [`notebooks/01_data_exploration.ipynb`](notebooks/01_data_exploration.ipynb) | First look at the merged hourly panel: columns, coverage, basic checks |
| [`notebooks/02_eda.ipynb`](notebooks/02_eda.ipynb) | Exploratory data analysis: extreme demand and weather hours, renewable output, maps, case-study events (Uri, Elliott, Aug 2023, Jan 2024) |
| [`notebooks/03_inference.ipynb`](notebooks/03_inference.ipynb) | Hypothesis test: logistic regression of grid-stress hours on installed wind and solar capacity |

Run them in order. Each one finds the project code with `sys.path.insert(0, "../pipelines")`,
so open them from inside `notebooks/`.

## Repository layout

```
Project_2/
├── README.md               ← you are here
├── notebooks/              ← the three notebooks to read/grade
├── pipelines/              ← all Python code
│   ├── ercot_pipeline.py        stage 1: ERCOT load + fuel mix, EIA-930 → data/final/hourly_panel.parquet
│   ├── capacity_pipeline.py     stage 2: EIA-860M installed capacity by month
│   ├── geo_pipeline.py          stage 3: ERCOT weather-zone shapes, generators by zone
│   ├── population_pipeline.py   stage 3b: Census county population 2020–2025
│   ├── weather_pipeline.py      stage 4: NOAA GHCNh hourly weather by zone
│   ├── load_data.py             load_panel() / load_capacity() / load_source() helpers
│   ├── eda_helpers.py           shared EDA definitions (extreme hours, seasons, events)
│   └── build_analysis_data.py   modeling dataset for the inference notebook
├── data/
│   ├── README.md           ← full data dictionary, sources, processing steps, limitations
│   ├── raw/                ← original downloads (~1 GB, not in git; re-downloaded by the pipelines)
│   ├── processed/          ← one cleaned table per source
│   ├── final/              ← hourly_panel.parquet/.csv + validation reports
│   └── analysis/           ← analysis_panel.parquet (input to 03_inference)
├── claude/                 ← CLAUDE.md instruction files used with Claude Code (AI-use disclosure)
├── CLAUDE.md               ← short stub that loads the files in claude/
└── docs/course_reference/  ← instructor's example notebook (not part of this project)
```

## Data sources (all public)

- **ERCOT** Native Load and Fuel Mix reports: hourly demand by weather zone and generation by fuel
- **EIA-930**: hourly balancing-authority data, used as a cross-check and for battery discharge
- **EIA-860M**: monthly generator inventory → installed wind, solar and battery capacity
- **NOAA GHCNh**: hourly temperature, dew point and wind at 17 airport stations
- **U.S. Census**: county population estimates; **ERCOT / EIA-861** for weather-zone boundaries

See [`data/README.md`](data/README.md) for every column, how each source was cleaned,
and the validation checks.

## Reproducing the data

The processed and final data are included, so the notebooks run without downloading
anything. To rebuild from scratch (run from the repository root):

```bash
python pipelines/ercot_pipeline.py
python pipelines/capacity_pipeline.py
python pipelines/geo_pipeline.py
python pipelines/population_pipeline.py
python pipelines/weather_pipeline.py
python pipelines/build_analysis_data.py
```

Environment: Python 3.12 (Anaconda) with pandas, numpy, pyarrow, openpyxl, requests,
matplotlib, seaborn, scipy, statsmodels, scikit-learn, and geopandas
(`pip install "geopandas<1.1" "pyproj<3.7" pyogrio`). No API keys are needed.

## AI-use disclosure

Claude (Anthropic) was used to help write the data pipelines and analysis code. The
instructions it worked under are in [`claude/`](claude/). The written analysis,
interpretation and conclusions are the author's own.
