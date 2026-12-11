# Metric Patrol Sandbox Helper Library (`sandbox_lib`)

Pre-verified, deterministic analytical helper modules mounted read-only inside `/opt/sandbox_lib` in [`Dockerfile.sandbox`](../Dockerfile.sandbox). Using standardized helpers prevents LLMs from reinventing fragile statistical code during daily runs.

## Modules

| Module | Primary Consumers | Capabilities |
| :--- | :--- | :--- |
| **`unit_econ.py`** | `cac_anomaly_monitor`, `roas_growth_ideator`, `valuation_researcher` | Blended CAC / ROAS decomposition, cohort gross-margin LTV curves, payback period curves, and channel-mix shift attribution (price vs. mix vs. volume). |
| **`anomaly.py`** | `cac_anomaly_monitor`, `valuation_researcher` | Rolling 28-day robust z-score (MAD-based) anomaly detection, day-of-week seasonal adjustment, small-sample suppression (`new_customers < 25`), and promo-window masking. |
| **`ab_stats.py`** | `roas_growth_ideator`, `valuation_researcher` | Two-proportion z-tests, Welch's t-tests for revenue/LTV lift, sequential stopping-boundary checks, minimum detectable effect (MDE) sizing, and realized P&L lift confidence intervals. |

## Security Contract

- All helpers are pure `numpy` / `pandas` / `scipy` / `statsmodels` functions with **zero network I/O** and **zero filesystem access outside `/workspace`**.
- Output artifacts (e.g., PNG cohort charts saved to `/workspace/chart.png`) are collected by the orchestrator after container teardown and indexed in `ops.sandbox_artifacts`.
