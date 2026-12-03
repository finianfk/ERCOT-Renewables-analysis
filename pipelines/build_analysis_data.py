"""
Build the analysis dataset: the final EDA panel plus the modeling variables
for the hypothesis tests (see claude/CLAUDE_analysis.md).

Usage (from anywhere):
    python pipelines/build_analysis_data.py

Output:
    data/analysis/analysis_panel.parquet   one row per hour, 2018-2025

It's a snapshot of EDA section 9 (`load_eda_panel()` + `add_daylight()`), so
rerun this script if the pipelines or EDA definitions change.
"""

import sys
from pathlib import Path

import pandas as pd

PIPELINES = Path(__file__).resolve().parent
PROJECT_ROOT = PIPELINES.parent
OUT = PROJECT_ROOT / "data" / "analysis" / "analysis_panel.parquet"

sys.path.insert(0, str(PIPELINES))   # eda_helpers + load_data
from eda_helpers import add_daylight, load_eda_panel  # noqa: E402

STRESS_SHARES = {"stress": 0.02, "stress_top1": 0.01, "stress_top5": 0.05}


def build():
    d = add_daylight(load_eda_panel())

    # Weather type: one category per hour from the EDA flags.
    d["wx"] = "normal"
    d.loc[d["extreme_heat"], "wx"] = "heat"
    d.loc[d["extreme_cold"], "wx"] = "cold"

    # Investment and demand in GW (coefficients per GW are easier to read).
    d["renew_cap_gw"] = (d["cap_wind_mw"] + d["cap_solar_mw"] + d["cap_storage_mw"]) / 1000
    d["wind_cap_gw"] = d["cap_wind_mw"] / 1000
    d["solar_cap_gw"] = d["cap_solar_mw"] / 1000
    d["storage_cap_gw"] = d["cap_storage_mw"] / 1000
    d["load_gw"] = d["load_ercot_mw"] / 1000
    d["net_load_gw"] = d["net_load_mw"] / 1000
    d["night"] = (~d["is_day"]).astype(int)

    # Outcome: net load in the top X% of ALL hours 2018-2025 (one fixed MW cutoff).
    # Thresholds are computed without the Uri load-shed hours (recorded load is
    # not real demand there), then applied to every row.
    clean = d.loc[~d["uri_load_shed"], "net_load_mw"]
    for col, share in STRESS_SHARES.items():
        thr = clean.quantile(1 - share)
        d[f"{col}_threshold_mw"] = thr
        d[col] = (d["net_load_mw"] >= thr).astype(int)

    OUT.parent.mkdir(exist_ok=True)
    d.to_parquet(OUT, index=False)
    return d


if __name__ == "__main__":
    d = build()
    print(f"{len(d):,} hours x {d.shape[1]} columns -> {OUT}")
    for col in STRESS_SHARES:
        print(f"{col:<12} threshold {d[f'{col}_threshold_mw'].iloc[0] / 1000:.1f} GW, "
              f"{d[col].sum():,} stress hours")
    print(pd.crosstab(d["wx"], d["stress"], margins=True))
