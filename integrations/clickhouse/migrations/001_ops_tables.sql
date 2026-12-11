-- Metric Patrol (v3.1) — ClickHouse Operational Schema Migration 001
-- Database: ops (owned by CH_OPS_USER; strictly separated from read-only marts.*)
--
-- CTO Trade-Off Note:
-- Phase 1 (MVP) stores HITL workflow states in ClickHouse ReplacingMergeTree(updated_at)
-- to maintain a single operational database. Always query stateful tables with `FINAL`
-- (or `argMax(..., updated_at)`) to read the latest deduplicated status. Phase 2 splits
-- high-concurrency operational state into PostgreSQL behind the OpsRepository interface.

CREATE DATABASE IF NOT EXISTS ops;

-- 1. Agent Execution & FinOps Telemetry
CREATE TABLE IF NOT EXISTS ops.agent_run_telemetry
(
    run_id              UUID,
    created_at          DateTime64(3, 'UTC') DEFAULT now64(3),
    agent_id            LowCardinality(String),
    model               LowCardinality(String),
    reasoning_effort    LowCardinality(String),
    input_tokens        UInt32,
    cached_input_tokens UInt32 DEFAULT 0,
    output_tokens       UInt32,
    estimated_cost_usd  Float64,
    latency_ms          UInt32,
    status              LowCardinality(String), -- success | failed | skipped_stale_data | halted_budget
    error_message       String DEFAULT ''
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(created_at)
ORDER BY (agent_id, created_at, run_id)
TTL toDateTime(created_at) + INTERVAL 180 DAY;

-- 2. Institutional Memory: Verified & Pinned Metric Log Entries
CREATE TABLE IF NOT EXISTS ops.metric_log_entries
(
    idempotency_key     String,
    entry_id            UUID DEFAULT generateUUIDv4(),
    created_at          DateTime64(3, 'UTC') DEFAULT now64(3),
    updated_at          DateTime64(3, 'UTC') DEFAULT now64(3),
    agent_id            LowCardinality(String),
    metric_name         LowCardinality(String),
    entry_type          LowCardinality(String), -- anomaly_incident | weekly_digest | manual_note | structural_change
    status              LowCardinality(String) DEFAULT 'draft', -- draft | verified | dismissed
    is_pinned           UInt8 DEFAULT 0,
    summary             String,
    verified_by         String DEFAULT '',
    slack_channel       LowCardinality(String) DEFAULT '#growth-analytics',
    slack_thread_ts     String DEFAULT '' -- persisted for audit & Phase 2 interactive thread Q&A
)
ENGINE = ReplacingMergeTree(updated_at)
PARTITION BY toYYYYMM(created_at)
ORDER BY (idempotency_key);

-- 3. Proposed & Approved Growth Hypotheses (HITL Queue)
CREATE TABLE IF NOT EXISTS ops.hypotheses
(
    idempotency_key     String,
    hypothesis_id       UUID DEFAULT generateUUIDv4(),
    created_at          DateTime64(3, 'UTC') DEFAULT now64(3),
    updated_at          DateTime64(3, 'UTC') DEFAULT now64(3),
    agent_id            LowCardinality(String),
    target_metric       LowCardinality(String),
    title               String,
    rationale           String,
    channel_or_surface  LowCardinality(String),
    expected_impact_pct Float64,
    ice_score           Float32,
    status              LowCardinality(String) DEFAULT 'proposed', -- proposed | approved | dismissed | completed
    approved_by         String DEFAULT '',
    slack_thread_ts     String DEFAULT ''
)
ENGINE = ReplacingMergeTree(updated_at)
PARTITION BY toYYYYMM(created_at)
ORDER BY (idempotency_key);

-- 4. Verified A/B Experiment Outcomes & Realized P&L Lift (Consumed by Query Builder)
CREATE TABLE IF NOT EXISTS ops.hypothesis_log
(
    outcome_id          String,
    hypothesis_key      String,
    target_metric       LowCardinality(String), -- indexed for Query Builder metric filtering
    title               String,
    status              Enum8('win' = 1, 'loss' = 2, 'inconclusive' = 3),
    observed_lift_pct   Float64,
    realized_pnl_lift_usd Float64,
    sample_size         UInt64,
    p_value             Float64,
    learning_summary    String,
    concluded_at        DateTime64(3, 'UTC'),
    updated_at          DateTime64(3, 'UTC') DEFAULT now64(3),
    recorded_by         String DEFAULT ''
)
ENGINE = ReplacingMergeTree(updated_at)
PARTITION BY toYYYYMM(concluded_at)
ORDER BY (target_metric, concluded_at, outcome_id);

-- 5. No-Egress Sandbox Output Artifacts (Charts, Tables, Audit Hashes)
CREATE TABLE IF NOT EXISTS ops.sandbox_artifacts
(
    artifact_id         UUID DEFAULT generateUUIDv4(),
    run_id              UUID,
    created_at          DateTime64(3, 'UTC') DEFAULT now64(3),
    agent_id            LowCardinality(String),
    artifact_type       LowCardinality(String), -- png_chart | csv_summary | json_stats
    storage_uri         String,
    code_sha256         FixedString(64),
    execution_ms        UInt32,
    exit_code           Int16
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(created_at)
ORDER BY (agent_id, created_at, run_id, artifact_id)
TTL toDateTime(created_at) + INTERVAL 90 DAY;
