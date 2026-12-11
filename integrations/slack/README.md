# Slack Bolt Integration (HITL, RBAC & `/patrol` Commands)

Metric Patrol uses **Slack Bolt (Socket Mode)** as its primary Phase 1 operational console — delivering actionable alerts and one-click Human-in-the-Loop (HITL) governance with zero custom Web UI required.

## Channels

| Channel | Purpose |
| :--- | :--- |
| **`#growth-analytics`** | Business-facing alerts (`cac_anomaly_monitor`), weekly hypothesis cards (`roas_growth_ideator`), Friday executive digests (`valuation_researcher`), and HITL action buttons. |
| **`#metric-patrol-ops`** | Engineering & FinOps alerts: Pre-Flight 24h Data Freshness Gate blocks, `MAX_DAILY_COST_USD` hard stops, and redacted tracebacks from `@alert_on_failure`. |

## HITL Buttons & RBAC Enforcement

Every interactive button payload is validated against `SLACK_APPROVER_IDS` (parsed by [`config/secrets.py`](../../config/secrets.py)) before mutating ClickHouse `ops.*` or Google Sheets:

- **`[Verify & Sync to GSheets]`** — Promotes a `draft` row in `ops.metric_log_entries` to `verified` (making it eligible for future agent memory) and runs an allowlisted key-based upsert into `Anomaly_Tracker`.
- **`[Approve]`** — Marks a hypothesis card as `approved` in `ops.hypotheses` and idempotently appends it to `Approved_Hypotheses` in Google Sheets.
- **`[Dismiss]`** — Marks the draft/hypothesis as `dismissed` so it is excluded from institutional memory and never synced to Google Sheets.

Unauthorized users clicking an HITL button receive an ephemeral rejection notice; the audit event is logged via `structlog`.

## Slash Commands (`/patrol`)

| Command | Description |
| :--- | :--- |
| `/patrol run <agent_id>` | Manually trigger a registered agent (e.g., `/patrol run valuation_researcher`), subject to the same 24h Freshness Gate and `MAX_DAILY_COST_USD` cap. |
| `/patrol stats 7d` | Summarize 7-day FinOps spend, prompt-cache hit ratio, run latency, and verification rates from `ops.agent_run_telemetry`. |
| `/patrol note <metric> <text> [--pin]` | Add a human-verified institutional memory entry directly to `ops.metric_log_entries` (optional `--pin` sets `is_pinned=1` so the Context Compiler never compresses it). |

## Phase 2 Planned — Interactive Alert Thread Q&A (`gpt-6.1-terra`)

Every alert posted in Phase 1 persists its `slack_thread_ts` into `ops.metric_log_entries` and `ops.hypotheses`. In **Phase 2**, mentioning `@metric-patrol` inside any existing alert thread invokes `slack_thread_copilot` (`gpt-6.1-terra`, `reasoning_effort: low`), hydrating the exact DWH snapshot, SQL, and Metric Log context linked to `slack_thread_ts` for fast ad-hoc follow-up investigations directly inside the thread.
