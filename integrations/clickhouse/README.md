# ClickHouse Integration & Security Isolation

Metric Patrol enforces strict role and database separation between analytical marts (`marts.*`) and operational agent memory/telemetry (`ops.*`).

## 1. Database Roles & Hard Quotas

### `CH_RO_USER` (`marts.*` — Analytical Read-Only)
Provisioned exclusively with `SELECT` privileges on curated `marts.*` tables (`mart_ad_spend_daily`, `mart_orders_cohorts`). Protected by a dedicated ClickHouse Settings Profile:

```sql
CREATE SETTINGS PROFILE IF NOT EXISTS metric_patrol_ro_profile SETTINGS
    readonly = 1,
    max_execution_time = 15,
    max_memory_usage = 2147483648,    -- 2 GB hard cap
    max_rows_to_read = 50000000,      -- 50M rows hard cap
    max_result_rows = 100000;

CREATE USER IF NOT EXISTS metric_patrol_ro
    IDENTIFIED BY 'replace_in_secret_manager'
    SETTINGS PROFILE metric_patrol_ro_profile;

GRANT SELECT ON marts.* TO metric_patrol_ro;
```

### `CH_OPS_USER` (`ops.*` — Operational State & Telemetry)
Scoped exclusively to `ops.*` tables defined in [`migrations/001_ops_tables.sql`](./migrations/001_ops_tables.sql). Has zero access to raw PII tables or `marts.*` DDL/DML.

```sql
CREATE USER IF NOT EXISTS metric_patrol_ops
    IDENTIFIED BY 'replace_in_secret_manager';

GRANT SELECT, INSERT ON ops.* TO metric_patrol_ops;
```

## 2. `ReplacingMergeTree` & CTO Trade-Off Note

- Stateful tables (`ops.metric_log_entries`, `ops.hypotheses`, `ops.hypothesis_log`) use `ReplacingMergeTree(updated_at)` keyed by deterministic `idempotency_key` / `(target_metric, concluded_at, outcome_id)`.
- Because ClickHouse deduplicates `ReplacingMergeTree` parts asynchronously during background merges, all reads in the `OpsRepository` use `SELECT ... FROM ops.metric_log_entries FINAL` (or `argMax`) to guarantee consistent HITL status reads.
- **Why ClickHouse for MVP?** Zero extra database infrastructure to deploy, secure, and monitor in Phase 1. When Phase 2 introduces multi-turn interactive Slack thread sessions (`slack_thread_copilot`) and Web UI concurrency, operational workflow state migrates cleanly to **PostgreSQL** without modifying agent logic.
