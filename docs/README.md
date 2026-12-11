# Metric Patrol — Architecture & Business Alignment Documentation

This directory contains the executive and technical alignment deck for **Metric Patrol (v3.1)**, designed for **PulseTrack Wearables** (a synthetic DTC Sports Wearables & Subscription Ecosystem).

- **PDF (GitHub inline preview):** [`Metric_Patrol_Architecture_Deck.pdf`](./Metric_Patrol_Architecture_Deck.pdf)
- **Editable Source (PPTX):** [`Metric_Patrol_Architecture_Deck.pptx`](./Metric_Patrol_Architecture_Deck.pptx)

## Presentation Table of Contents

| Slide | Section | Key Takeaways |
| :---: | :--- | :--- |
| **1** | **Architecture Overview — Metric Patrol** | Four-layer autonomous analytics platform connecting Ad Platforms & Web Analytics to ClickHouse DWH, the Semantic Layer & Autonomous Core (GPT-6 Agents + offline Python Sandbox), and 2-way Slack & Google Sheets workflows. |
| **2** | **Business Impact** | Up to **80% reduction in manual ad reporting**, faster reaction to stop ad waste in hours, Single Source of Truth SQL, Company Memory to avoid repeating failed tests, and Zero-Friction adoption inside Slack and Google Sheets. |
| **3** | **AS IS / TO BE Comparison** | Side-by-side operational shift from delayed CAC spike detection, metric wars, lost experiment history, and manual daily reporting to automated alerts, shared SQL, institutional memory, and chat/sheet delivery. |
| **4** | **Semantic Layer & Metric Log** | Five-artifact semantic foundation (`DWH Docs`, `Metrics Docs`, `Web Analytics`, `Google Sheets Docs`, `Metric Log`) compiled within strict token budgets into a closed-loop HITL memory workflow (`Draft → Human [Verify] → Memory Updated`). |
| **5** | **Hypothesis Log & Query Builder** | Three-stage experimentation memory (`Collect → Store in ops.hypothesis_log → Reuse via Query Builder`) combining ad marts with verified test history and pinned structural events so AI skips previously failed ideas. |
| **6** | **First Agents & GPT-6 Models** | Production agent roster and model routing across the OpenAI GPT-6 suite: `cac_anomaly_monitor` (`gpt-6-luna`), `roas_growth_ideator` (`gpt-6.2-sol`), `valuation_researcher` (`gpt-6.2-sol`), and Phase 2 `slack_thread_copilot` (`gpt-6.1-terra`). |
| **7** | **Security, Quotas & FinOps** | Read-only ClickHouse quotas (`15s` cap), no-egress Docker Sandbox, RBAC + HITL approvals, 50–75% Prompt Caching savings, 24h Pre-Flight Data Freshness SLA (`$0` on stale data), daily `MAX_DAILY_COST_USD` circuit breaker, and CTO Trade-Off note (`ReplacingMergeTree` in MVP → PostgreSQL state split in Phase 2). |

> **Note on Scope:** Phase 1 operates strictly without a custom Web UI — all team workflows run inside `#growth-analytics`, `#metric-patrol-ops`, `/patrol` commands, and governed Google Sheets tabs. Interactive Slack thread Q&A (`slack_thread_copilot`) and a dedicated Web BI/Copilot UI are scheduled for Phase 2.
