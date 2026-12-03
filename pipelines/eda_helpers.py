"""
Shared helpers for the EDA notebooks.

Keeps definitions (extreme hours, seasons, events) in one place so every
notebook and figure uses the same ones. Import from a notebook in notebooks/ (after sys.path.insert(0, "../pipelines")):

    from eda_helpers import load_eda_panel, flag_extreme_demand, EVENTS, save_fig
    df = load_eda_panel()
"""

import sys
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

PIPELINES = Path(__file__).resolve().parent     # pipelines/
PROJECT_ROOT = PIPELINES.parent
DATA = PROJECT_ROOT / "data"
FIGURES = PROJECT_ROOT / "figures"

# Make load_data.py (same folder) importable.
if str(PIPELINES) not in sys.path:
    sys.path.insert(0, str(PIPELINES))

from load_data import load_capacity, load_counties, load_panel, load_source, load_zones  # noqa: E402

SEASONS = {12: "winter", 1: "winter", 2: "winter",
           3: "spring", 4: "spring", 5: "spring",
           6: "summer", 7: "summer", 8: "summer",
           9: "fall", 10: "fall", 11: "fall"}

# Case-study windows (local dates, inclusive).
EVENTS = {
    "Winter Storm Uri": ("2021-02-13", "2021-02-20"),
    "Winter Storm Elliott": ("2022-12-21", "2022-12-26"),
    "Aug 2023 heat wave": ("2023-08-07", "2023-08-12"),
    "Jan 2024 cold snap": ("2024-01-13", "2024-01-18"),
}

# Consistent colors for supply sources across all figures.
FUEL_COLORS = {"nuclear": "#7b5ea7", "coal": "#5b4636", "gas": "#9e9e9e",
               "wind": "#3a7dc9", "solar": "#f2b701", "battery (proxy)": "#2ca25f"}
FUEL_COLUMNS = {"nuclear": "gen_nuclear_mw", "coal": "gen_coal_mw", "gas": "gen_gas_total_mw",
                "wind": "gen_wind_mw", "solar": "gen_solar_mw", "battery (proxy)": "battery_proxy_mw"}

# Hours when ERCOT shed load: recorded load understates demand.
URI_LOAD_SHED = ("2021-02-15", "2021-02-18")


def add_features(df):
    """Add the derived columns used throughout the EDA.

    season              meteorological season (winter = Dec-Feb)
    battery_proxy_mw    battery discharge. ERCOT's fuel mix puts it inside
                        "Other", so gen_other_mw (clipped at 0) is used for every
                        year; it matches eia_battery_mw where both exist.
                        Before ~2022 this column is mostly small non-battery output.
    renewable_mw        wind + solar + battery_proxy
    renewable_share     renewable_mw / load (share of demand covered)
    wind_solar_share    (wind + solar) / load
    uri_load_shed       True during Feb 15-18, 2021
    """
    out = df.copy()
    out["season"] = out["month"].map(SEASONS)
    out["battery_proxy_mw"] = out["gen_other_mw"].clip(lower=0)
    out["renewable_mw"] = out["gen_wind_solar_mw"] + out["battery_proxy_mw"]
    out["renewable_share"] = out["renewable_mw"] / out["load_ercot_mw"]
    out["wind_solar_share"] = out["gen_wind_solar_mw"] / out["load_ercot_mw"]
    d = pd.to_datetime(out["date_local"])
    out["uri_load_shed"] = d.between(*URI_LOAD_SHED)
    return out


def flag_extreme_demand(df, q=0.98, col="load_ercot_mw", by=("year",)):
    """Flag hours in the top (1 - q) share of load within each group.

    Default by=("year",): within-year percentiles keep the definition fair as
    demand grows. A fixed MW threshold would label almost every 2025 summer
    afternoon "extreme" and almost nothing in 2018. q=0.98 = top 2% (~175 h/yr).

    by=("year", "season") computes the threshold separately for each season.
    Adds `extreme_threshold_mw` and `extreme_demand` columns.
    """
    out = df.copy()
    out["extreme_threshold_mw"] = out.groupby(list(by))[col].transform(lambda s: s.quantile(q))
    out["extreme_demand"] = out[col] >= out["extreme_threshold_mw"]
    return out


def flag_extreme_weather(df, tail=0.025, col="temp_ercot_f"):
    """Flag the hottest and coldest hours by temperature over the whole period.

    tail=0.025: extreme heat = hottest 2.5% of hours, extreme cold = coldest
    2.5% (the 97.5th / 2.5th percentiles from the project plan). Unlike load,
    temperature has no strong growth trend, so the thresholds are computed
    over all years together rather than within each year.
    col: "temp_ercot_f" (load-weighted ERCOT average) or a zone's temp_<zone>_f.
    Adds `heat_threshold_f`, `cold_threshold_f`, `extreme_heat`, `extreme_cold`,
    `extreme_weather` (either one).
    """
    out = df.copy()
    out["heat_threshold_f"] = out[col].quantile(1 - tail)
    out["cold_threshold_f"] = out[col].quantile(tail)
    out["extreme_heat"] = out[col] >= out["heat_threshold_f"]
    out["extreme_cold"] = out[col] <= out["cold_threshold_f"]
    out["extreme_weather"] = out["extreme_heat"] | out["extreme_cold"]
    return out


def load_eda_panel(q=0.98, weather_tail=0.025, exclude_uri=False, **kwargs):
    """load_panel() + add_features() + flag_extreme_demand() + flag_extreme_weather().

    q             percentile for extreme demand hours (default top 2% per year)
    weather_tail  share of hours flagged as extreme heat and as extreme cold
                  (default 2.5% each, by ERCOT-wide temperature)
    exclude_uri   drop the Uri load-shed days (recorded load is not real demand)
    **kwargs      passed to load_panel (start, end, ...)
    """
    df = add_features(load_panel(**kwargs))
    if exclude_uri:
        df = df[~df["uri_load_shed"]]
    df = flag_extreme_demand(df, q=q)
    if "temp_ercot_f" in df.columns:
        df = flag_extreme_weather(df, tail=weather_tail)
    return df


def event_window(df, name):
    """Rows for one case-study event in EVENTS."""
    start, end = EVENTS[name]
    d = pd.to_datetime(df["date_local"])
    return df[d.between(start, end)]


def save_fig(fig, name):
    """Save a figure to figures/<name>.png (for the paper)."""
    FIGURES.mkdir(exist_ok=True)
    fig.savefig(FIGURES / f"{name}.png", dpi=200, bbox_inches="tight")


def set_style():
    plt.rcParams.update({"figure.figsize": (10, 4.5), "axes.grid": True,
                         "grid.alpha": 0.3, "axes.spines.top": False,
                         "axes.spines.right": False, "figure.dpi": 110})


# Center of the ERCOT footprint, used for sunrise/sunset (day vs night).
ERCOT_LAT, ERCOT_LON = 31.0, -99.0

# Zone colors match the weather zone map (tab10, zones in alphabetical order).
ZONE_ORDER = ["coast", "east", "far_west", "north", "north_central",
              "south", "south_central", "west"]
ZONE_COLORS = dict(zip(ZONE_ORDER, plt.get_cmap("tab10").colors))
ZONE_NAMES = {z: z.replace("_", " ").title() for z in ZONE_ORDER}


def solar_elevation(times_utc, lat=ERCOT_LAT, lon=ERCOT_LON):
    """Sun elevation angle (degrees) at a location for UTC timestamps.

    Standard NOAA approximation (equation of time + declination), accurate to
    well under a degree, which is plenty for a day/night flag.
    """
    import numpy as np
    t = pd.DatetimeIndex(times_utc)
    doy = t.dayofyear.to_numpy()
    hour = (t.hour + t.minute / 60).to_numpy()
    g = 2 * np.pi / 365 * (doy - 1 + (hour - 12) / 24)          # fractional year
    eqtime = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g)
                       - 0.014615 * np.cos(2 * g) - 0.040849 * np.sin(2 * g))
    decl = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g)
            - 0.006758 * np.cos(2 * g) + 0.000907 * np.sin(2 * g)
            - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    solar_time = hour * 60 + eqtime + 4 * lon                    # minutes
    ha = np.radians(solar_time / 4 - 180)                        # hour angle
    la = np.radians(lat)
    cos_zen = np.sin(la) * np.sin(decl) + np.cos(la) * np.cos(decl) * np.cos(ha)
    return 90 - np.degrees(np.arccos(np.clip(cos_zen, -1, 1)))


def add_daylight(df):
    """Add `sun_elev_deg` and `is_day` (sun above the horizon at the middle of the hour).

    Uses the interval midpoint (hour ending - 30 min) at the ERCOT centroid.
    The Far West sees sunrise ~40 min later than the East; one point is a
    simplification.
    """
    out = df.copy()
    mid = out["hour_ending_utc"] - pd.Timedelta(minutes=30)
    out["sun_elev_deg"] = solar_elevation(mid)
    out["is_day"] = out["sun_elev_deg"] > 0
    return out


def flag_zone_extremes(df, q=0.98, by=("year", "season")):
    """Add `extreme_<zone>` columns: top (1 - q) of that zone's load within each group.

    Default by=("year", "season"), so winter extremes are the top winter hours.
    With by=("year",) nearly all extreme hours fall on summer afternoons.
    """
    out = df.copy()
    for z in ZONE_ORDER:
        col = f"load_{z}_mw"
        thr = out.groupby(list(by))[col].transform(lambda s: s.quantile(q))
        out[f"extreme_{z}"] = out[col] >= thr
    return out


def zone_capacity(month, categories=("wind", "solar", "storage")):
    """Installed nameplate MW by weather zone and category in a month ('YYYY-MM')."""
    g = load_source("generators_zoned")
    m = pd.Period(month, "M")
    op = pd.PeriodIndex(g["operating_month"], freq="M")
    ret = pd.PeriodIndex(g["retirement_month"].fillna("2100-01"), freq="M")
    live = g[(op <= m) & (ret > m) & g["category"].isin(categories)]
    return (live.groupby(["zone", "category"])["nameplate_mw"].sum()
            .unstack(fill_value=0).reindex(ZONE_ORDER, fill_value=0))
