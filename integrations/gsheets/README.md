# Governed Google Sheets Integration (2-Way Sync)

Google Sheets acts as Metric Patrol's zero-friction Phase 1 business interface for Finance targets, Brand promo calendars, Growth experiment backlogs, and verified anomaly tracking. Every spreadsheet interaction is governed declaratively by [`semantic_layer/gsheets/gsheets_catalog.yaml`](../../semantic_layer/gsheets/gsheets_catalog.yaml).

## Access Modes & Formula Protection

| Tab | Env Variable | Owner | Access Mode | HITL Required | Formula Protection |
| :--- | :--- | :--- | :--- | :---: | :--- |
| **`Monthly_Targets`** | `${GSHEETS_FINANCE_TARGETS_ID}` | Finance | `read_only` | No | Strictly read-only |
| **`Promo_Events`** | `${GSHEETS_PROMO_CALENDAR_ID}` | Brand & CRM | `read_only` | No | Strictly read-only |
| **`Approved_Hypotheses`** | `${GSHEETS_GROWTH_BACKLOG_ID}` | Growth | `append_only` | **Yes (`[Approve]`)** | Appends only allowlisted columns; never writes `realized_pnl_lift_formula` or `priority_rank_formula` |
| **`Anomaly_Tracker`** | `${GSHEETS_ANOMALY_TRACKER_ID}` | Growth & Analytics Ops | `append_or_update_by_key` | **Yes (`[Verify & Sync]`)** | Updates cells by `incident_key` strictly within `writable_columns` allowlist; never touches `variance_vs_target_formula` or `sla_resolution_hours_formula` |

## Safety Mechanisms

1. **Column Allowlist Enforcement:** Before issuing any `gspread` write/update API call, [`MetricPatrolOrchestrator.handle_hitl_approval`](../../agents/orchestrator.py) compares the proposed payload keys against `writable_columns` in `gsheets_catalog.yaml` and raises `ValueError` if any non-allowlisted or formula column is targeted.
2. **Idempotent Writes:**
   - `Approved_Hypotheses` scans the `hypothesis_idempotency_key` column before appending so Slack retries never create duplicate rows.
   - `Anomaly_Tracker` resolves existing rows by `incident_key` and updates individual allowlisted cells in place rather than overwriting entire rows (preserving adjacent formula cells).
3. **Google API `429 Too Many Requests` Resilience:** All `gspread` calls use exponential backoff with jitter (`1s → 2s → 4s → 8s`, max 5 retries) and batch cell reads to stay well below Sheets API per-minute read/write quotas.
4. **Credential Isolation:** The service account key (`GSHEETS_SA_JSON_B64`) is decoded in memory inside the orchestrator process only and is **never** mounted or exposed to the Docker Python Sandbox.
