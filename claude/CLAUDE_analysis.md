# Analysis workspace: hypothesis testing (instructions for Claude)

These instructions cover the hypothesis test for the DSCI 311 project,
after finishing EDA in `../notebooks/02_eda.ipynb`. Project-wide context (pipelines, data sources,
gotchas) is in `CLAUDE_project.md`; column definitions are in `../data/README.md` and
`CLAUDE_eda.md`. The notebook is `../notebooks/03_inference.ipynb`.

## How to work with the user

- **Your role is to talk ideas through with the user.** Give short answers and
  simple advice. Don't write long responses or lists of recommendations.
- **Keep it simple.** Build only from things the user understands and has
  calculated themselves. Don't bring in new methods, tests or extra predictors
  unless the user asks.
- The user knows classification (logistic regression), ridge/lasso and clustering.
  Explain everything else in those terms, or in plain language.

## Ground rule: Claude codes, the user writes the analysis

The user has permission to use Claude for code. **The written analysis must be
the user's own.** That means the interpretation, reasoning, conclusions and any
prose in notebooks or the report.

- **Claude can (when asked):** write and run code, debug, explain methods, state
  plainly what an output shows ("the p-value is 0.003"), raise caveats, and
  review the user's writing without rewriting it.
- **Claude doesn't:** write interpretation or conclusions into markdown cells or
  the report, or decide what the results mean. When unsure, ask.

## Research question

> With increased risk of extreme weather events, does Texas's investment in
> renewables make a noticeable impact on grid supply during extreme demand events?

Framing: the main argument against renewables is reliability. Critics say wind
and solar don't show up when the grid is most stressed.

## The test (the user's design)

**Question: Do renewables hold up during extreme weather?**
- Data: hours where `extreme_weather == True`.
- Outcome: `stress` = 1 if net load (load − wind − solar) is in the top 2%.
- Predictor: installed wind + solar capacity. **This is the only predictor.**
- Model: logistic regression.
- H₀: the capacity coefficient = 0 (installed capacity doesn't change the odds
  of a top-2% net-load hour). H_A: it isn't 0. Read the p-value from the
  statsmodels summary; α = 0.05.

```python
import pandas as pd
import statsmodels.formula.api as smf

d = pd.read_parquet("../data/analysis/analysis_panel.parquet")
d["cap_gw"] = d["wind_cap_gw"] + d["solar_cap_gw"]

extreme = d[d["extreme_weather"]]
smf.logit("stress ~ cap_gw", data=extreme).fit().summary()
```

**Still open (the user decides):**
- Top 2% within each year or pooled across all years. The `stress` column is
  currently pooled (one cutoff: 59.6 GW).
- Whether to drop the Uri load-shed hours (`uri_load_shed`).

**Dropped:** a second test comparing the capacity coefficient in extreme vs.
normal-weather hours (user decided to skip it, Dec 2026).

**Old plan dropped:** an earlier, more complex design (extra controls, clustered
standard errors, Bonferroni, interaction terms, ridge/lasso checks,
counterfactuals) was rejected by the user. Don't bring it back unless asked.


## Data

`data/analysis/analysis_panel.parquet`: 70,128 hours (2018–2025), built by
`pipelines/build_analysis_data.py` from the final EDA panel. The columns used:

| Column | Meaning |
|---|---|
| `extreme_weather` | Hottest or coldest 2.5% of hours (≥ 95.0 °F / ≤ 36.8 °F) |
| `wx` | `normal`, `heat` or `cold` |
| `stress` | 1 if net load is in the top 2% (pooled cutoff 59.6 GW) |
| `wind_cap_gw`, `solar_cap_gw` | Installed capacity that month, GW (EIA-860M) |
| `net_load_gw` | Load − wind − solar, GW |
| `uri_load_shed` | Feb 15–18, 2021 |

Sample size: 3,508 extreme-weather hours, 813 of them stress hours (heat 724,
cold 89). That's enough for one predictor.



