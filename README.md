# Metric Patrol — Autonomous AI Analytics & DWH Agent Platform (v3.1)

[![CI](https://github.com/analytics-source77/metric-patrol/actions/workflows/ci.yml/badge.svg)](https://github.com/analytics-source77/metric-patrol/actions/workflows/ci.yml)
[![Python 3.11 | 3.12](https://img.shields.io/badge/Python-3.11%20%7C%203.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-2EA44F)](LICENSE)

[![Metric Patrol Architecture Deck](docs/deck-preview.png)](docs/Metric_Patrol_Architecture_Deck.pdf)

*Click the cover above to view the [Architecture & Business Alignment Deck (PDF)](docs/Metric_Patrol_Architecture_Deck.pdf) inline on GitHub, or browse the slide-by-slide index in [`docs/README.md`](docs/README.md).*

**Metric Patrol** is a Python-first **Architecture RFC & Reference Agent Platform (v3.1)** for autonomous marketing analytics, unit-economics monitoring, and experiment ideation on top of ClickHouse.

- **Reference Domain:** **PulseTrack Wearables** — a synthetic DTC Sports Wearables & Subscription Ecosystem (hardware band + recurring coaching/telemetry membership). Zero proprietary, NDA, or production data is included.
- **Phase 1 Interface Philosophy:** Deliberately **no custom Web UI** in Phase 1. Every workflow operates inside the tools growth and finance teams already live in: **Slack** (`#growth-analytics`, `#metric-patrol-ops`, `/patrol` commands) and **governed Google Sheets**.

---

## Core Capabilities & Target Outcomes

- **Automated Anomaly Triage:** Runs scheduled daily and post-sync checks across Blended CAC, Blended ROAS, and paid acquisition slices so unit-economics regressions surface within hours rather than waiting for manual reporting cycles.
- **Single Source of Truth via Versioned ClickHouse SQL:** Grounds every agent calculation in Git-versioned ClickHouse SQL ([`semantic_layer/metrics/sql/`](semantic_layer/metrics/sql/)) and explicit metric guardrails, eliminating conflicting metric definitions across Growth and Finance.
- **Institutional Memory (`Metric Log` + `Hypothesis Log`):** Combines human-verified Metric Log entries (including pinned structural changes) with measured A/B outcomes and realized P&L lift in `ops.hypothesis_log` so teams and agents never repeat failed experiments.
- **Zero-Friction Slack & Google Sheets Ops:** Delivers structured alerts, RBAC-gated HITL approvals, and allowlisted spreadsheet updates directly inside `#growth-analytics`, `#metric-patrol-ops`, `/patrol`, and governed Google Sheets — no custom BI portal to adopt in Phase 1.

---

## Architecture Overview

### 1. Four-Layer System Architecture

```mermaid
flowchart TB
    subgraph L1["Layer 1 — Ingestion & Data Warehouse"]
        ADS["Ad Platforms<br/>(Google Ads, Meta, TikTok)"]
        WEB["Web & App Analytics<br/>(Events, 7d-Click Funnel)"]
        CH_MARTS[("ClickHouse marts.*<br/>(CH_RO_USER · Read-Only · 15s / 2GB / 50M rows)")]
        CH_OPS[("ClickHouse ops.*<br/>(CH_OPS_USER · Telemetry, Metric Log, Hypothesis Log)")]
        ADS --> CH_MARTS
        WEB --> CH_MARTS
    end

    subgraph L2["Layer 2 — Semantic Layer, Query Builder & Verified Memory"]
        SEM["Semantic Layer<br/>(DWH Marts · Metrics SQL · Web Events · GSheets Catalog)"]
        MEM["Verified Memory<br/>(Verified + Pinned Metric Log & Hypothesis Log)"]
        COMP["Context Compiler & Query Builder<br/>(Token-Budgeted Prompt Assembly)"]
        SEM --> COMP
        MEM --> COMP
        CH_MARTS -.->|"Freshness Gate (24h SLA) & Snapshots"| COMP
        CH_OPS -.->|"Verified & Pinned History"| MEM
    end

    subgraph L3["Layer 3 — Offline Computation & GPT-6 Agents"]
        SBX["Docker Python Sandbox (No-Egress)<br/>(AST Validator · --network=none · --read-only · Non-Root)"]
        GPT["OpenAI GPT-6 Agents<br/>(gpt-6-luna · gpt-6.2-sol · Structured Outputs)"]
        COMP --> SBX
        SBX -->|"Verified Stats & Charts"| GPT
        COMP -->|"Cached Static Prefix + Dynamic Context"| GPT
    end

    subgraph L4["Layer 4 — Zero-Friction Team Interfaces (2-Way Sync)"]
        SLACK["Slack Bolt (#growth-analytics · #metric-patrol-ops · /patrol)<br/>(Alerts · HITL Approve/Verify Buttons · RBAC)"]
        GSHEETS["Google Sheets (2-Way Governed Sync)<br/>(Read Targets/Promos · Safe Allowlisted Updates)"]
        GPT -->|"Drafts & Alerts (saves slack_thread_ts)"| SLACK
        SLACK -->|"HITL [Verify] / [Approve]"| CH_OPS
        SLACK -->|"HITL-Gated Write/Update"| GSHEETS
        GSHEETS -.->|"Monthly_Targets & Promo_Events (RO)"| COMP
    end
```

### 2. Semantic Layer & Closed-Loop Memory Flow

```mermaid
flowchart LR
    subgraph ART["5 Semantic Layer Artifacts"]
        A1["1. DWH Docs<br/>marts + 24h SLA"]
        A2["2. Metrics Docs<br/>ClickHouse SQL + guardrails"]
        A3["3. Web Analytics<br/>events_catalog.yaml + funnels"]
        A4["4. Google Sheets Docs<br/>gsheets_catalog.yaml"]
        A5["5. Metric Log<br/>verified + is_pinned entries"]
    end

    QB["Context Compiler &<br/>Query Builder<br/>(Preserves guardrails,<br/>pinned notes & DWH snapshot)"]
    AG["GPT-6 Agents &<br/>HITL Orchestrator"]

    subgraph OUT["Closed-Loop Outputs & Feedback"]
        O1["Metric Log Drafts & Proposals<br/>(ops.metric_log_entries & ops.hypotheses)"]
        O2["Slack Alerts + HITL<br/>(#growth-analytics + slack_thread_ts)"]
        O3["Allowlisted GSheets Sync<br/>(Anomaly_Tracker & Approved_Hypotheses)"]
        O4["Experiment Outcomes<br/>(ops.hypothesis_log · win/loss/P&L)"]
    end

    A1 --> QB
    A2 --> QB
    A3 --> QB
    A4 --> QB
    A5 --> QB
    QB --> AG
    AG --> O1
    AG --> O2
    O2 -->|"Human [Verify] / [Approve]"| O3
    O2 -->|"Human [Verify] / [Approve]"| O1
    O3 -->|"Measured A/B Result"| O4
    O1 -.->|"Verified Memory"| A5
    O4 -.->|"Prevents Repeat Failures"| QB
```

---

## ClickHouse Architecture & CTO Trade-Off

Metric Patrol strictly separates analytical reads from operational agent state using two isolated database roles:

| Database & Role | Purpose | Quotas & Guardrails |
| :--- | :--- | :--- |
| **`marts.*`** via `CH_RO_USER` | Read-only access to `mart_ad_spend_daily`, `mart_orders_cohorts`, and web event aggregates. | `readonly = 1`, `max_execution_time = 15`, `max_memory_usage = 2147483648` (2 GB), `max_rows_to_read = 50000000` (50M rows). Zero DDL/DML privileges. |
| **`ops.*`** via `CH_OPS_USER` | Operational telemetry & memory tables defined in [`001_ops_tables.sql`](integrations/clickhouse/migrations/001_ops_tables.sql): `agent_run_telemetry`, `metric_log_entries` (with `is_pinned`, `idempotency_key`, and `slack_thread_ts`), `hypotheses`, `hypothesis_log`, and `sandbox_artifacts`. | Append/upsert scoped strictly to `ops.*`; no access to raw PII or `marts.*` mutations. |

> **CTO Trade-Off Note — Operational State Storage:**
> In Phase 1 (MVP), Metric Patrol stores HITL workflow statuses (`draft` / `verified` / `dismissed` / `approved`) in ClickHouse using `ReplacingMergeTree` (versioned by `updated_at` and deduplicated via `FINAL` reads) to keep infrastructure minimal — one database to deploy, secure, and observe. All persistence sits behind a clean repository abstraction so operational state can be split cleanly into **PostgreSQL** in Phase 2 when interactive Slack thread sessions and multi-user concurrency scale up.

---

## Model Routing & FinOps (OpenAI GPT-6 Suite)

Every agent declares its exact model, reasoning effort, and token budget in [`agents/registry/`](agents/registry/):

| Agent | Schedule / Trigger | Model & Reasoning Effort | Token Budget / Run | Primary Output & HITL |
| :--- | :--- | :--- | :---: | :--- |
| [`cac_anomaly_monitor`](agents/registry/cac_anomaly_monitor.yaml) | Daily `09:00 UTC` + `trigger_on_dwh_sync` | `gpt-6-luna` (`low`) | `8,000` | Metric Log draft + Slack alert (`#growth-analytics`, saves `slack_thread_ts`) + HITL sync to `Anomaly_Tracker` |
| [`roas_growth_ideator`](agents/registry/roas_growth_ideator.yaml) | Weekly Mon `10:00 UTC` | `gpt-6.2-sol` (`medium`) | `12,000` | Ranked `HypothesisCard` proposals saved to `ops.hypotheses` (grounded in `ops.hypothesis_log`); appends to `Approved_Hypotheses` on `[Approve]` |
| [`valuation_researcher`](agents/registry/valuation_researcher.yaml) | Weekly Fri `16:00 UTC` + `/patrol run valuation_researcher` | `gpt-6.2-sol` (`high`) | `15,000` | Executive `weekly_digest` draft in Metric Log + Sandbox cohort math + HITL-gated GSheets summary sync |
| `slack_thread_copilot` *(Phase 2)* | On `@mention` inside alert threads | `gpt-6.1-terra` (`low`) | `6,000` | Interactive drill-down Q&A inside existing alert threads via stored `slack_thread_ts` |

### Built-In FinOps Controls
- **Prompt Caching (50–75% cost reduction):** All Jinja2 templates in [`semantic_layer/prompts/`](semantic_layer/prompts/) place invariant role instructions, metric guardrails, and canonical ClickHouse SQL in the static prefix, while dynamic snapshots (`{{metric_log}}`, `{{hypothesis_log}}`, `{{dwh_snapshot}}`, `{{gsheets_targets}}`) sit strictly in the suffix.
- **Deterministic Context Compression & Hard Budget Guard:** [`ContextCompiler`](agents/compiler.py) enforces `token_budget_per_run` by compacting older unpinned `metric_log` and `hypothesis_log` records first — **never** truncating `guardrails`, `is_pinned` structural events, or `dwh_snapshot` — and raises `PromptBudgetExceededError` if protected context alone still exceeds the budget.
- **Daily Hard Stop (`MAX_DAILY_COST_USD`) & Complete Telemetry:** [`check_daily_cost_budget`](observability/healthchecks.py) queries `ops.agent_run_telemetry` before every run and halts execution at `$0` LLM cost once daily spend reaches the ceiling. Every execution path (including failed post-LLM steps and early exits) finalizes telemetry with required float USD cost accounting.

---

## Security, Governance & HITL

Metric Patrol is engineered for zero unreviewed mutations and zero data exfiltration:

1. **No-Egress Docker Python Sandbox:** Quantitative checks run inside [`Dockerfile.sandbox`](agents/sandbox/Dockerfile.sandbox) as non-root `USER sandbox` (UID `10001`) with `--network=none`, `--read-only`, `--cpus=1.0`, `--memory=1g`, `--pids-limit=64`, least-privilege workspace permissions, **bounded stdout/stderr streaming** (`max_output_bytes`), unique container `--name` with **forced `docker rm -f` teardown on timeout or output overflow**, and **zero `.env` or secret passthrough**. Failed or timed-out sandbox runs abort immediately before LLM compilation.
2. **Pre-Execution AST Policy Validator:** [`validate_sandbox_code`](agents/sandbox/policy.py) parses generated Python code before container launch, allowing analytical libraries (`pandas`, `numpy`, `scipy`, `statsmodels`, `matplotlib`, `sandbox_lib`) while blocking `os`, `sys`, `socket`, `subprocess`, `urllib`, `requests`, `http`, `eval`, `exec`, `__import__`, dunder escapes, and any `open()` call targeting paths outside `/workspace`.
3. **Secret Hygiene & Safe Error Alerts:** All credentials are validated via [`config/secrets.py`](config/secrets.py) (`pydantic-settings>=2.7.0`, sourced from a Secret Manager in production) and automatically redacted from stack traces — including full `Authorization: Bearer` tokens, OpenAI keys, Slack tokens, and password assignments — by [`@alert_on_failure`](observability/decorators.py) before posting to `#metric-patrol-ops`.
4. **Pre-Flight Data Freshness Gate (`24h SLA`):** If any required mart exceeds `freshness_sla_hours: 24`, the orchestrator aborts immediately at `$0` LLM cost and logs a `skipped_stale_data` telemetry record.
5. **Idempotency & Google Sheets Formula Protection:** All writes carry a deterministic `idempotency_key`. Every sheet is governed by [`gsheets_catalog.yaml`](semantic_layer/gsheets/gsheets_catalog.yaml) with explicit access modes (`read_only`, `append_only`, `append_or_update_by_key`), mode-mismatch rejection in [`handle_hitl_approval`](agents/orchestrator.py), and a strict `writable_columns` allowlist so formula columns are never overwritten.
6. **Slack RBAC:** Only Slack user IDs listed in `SLACK_APPROVER_IDS` can click `[Verify & Sync to GSheets]` or `[Approve]`.

### HITL Approval Matrix

| Action | Initiator | Automated Without Human? | Required Gate & RBAC | Target Side-Effect |
| :--- | :--- | :---: | :--- | :--- |
| Read `marts.*` & `Monthly_Targets` / `Promo_Events` | Any scheduled agent | Yes | ClickHouse RO quotas + 24h Freshness Gate | None (read-only) |
| Save `draft` entry to `ops.metric_log_entries` | `cac_anomaly_monitor` / `valuation_researcher` | Yes | `idempotency_key` deduplication | Draft row (excluded from future agent context until verified) |
| Save `proposed` card to `ops.hypotheses` | `roas_growth_ideator` | Yes | Pydantic `HypothesisCard` validation + `hypothesis_idempotency_key` | Proposed hypothesis row linked to `slack_thread_ts` |
| Post alert / digest to `#growth-analytics` | Any agent | Yes | FinOps cap + Structured Output validation | Slack message + stored `slack_thread_ts` |
| Promote `draft` → `verified` & sync `Anomaly_Tracker` | Human click `[Verify & Sync to GSheets]` | **No** | `SLACK_APPROVER_IDS` RBAC + `writable_columns` allowlist | Updates `ops.metric_log_entries` & allowlisted GSheets cells |
| Approve hypothesis & append to `Approved_Hypotheses` | Human click `[Approve]` | **No** | `SLACK_APPROVER_IDS` RBAC + strict `append_only` enforcement + `idempotency_key` | Marks `ops.hypotheses` approved & appends row to `Approved_Hypotheses` tab |
| Modify ad platform bids / budgets | Out of scope | **Never** | Strictly prohibited in v3.1 | Zero ad-platform write credentials exist |

---

## Repository Structure

```text
metric-patrol/
├── .github/
│   ├── workflows/                       # Offline CI matrix (Python 3.11/3.12) & Gemini AI PR Audit
│   └── scripts/ai_pr_review.py          # Stdlib-only Gemini CTO & Security PR reviewer
├── docs/                                # Executive & CTO Architecture Deck (PDF/PPTX, PNG cover + TOC)
├── config/secrets.py                    # Typed pydantic-settings environment & RBAC validation
├── semantic_layer/
│   ├── dwh_marts/                       # ClickHouse mart contracts (24h freshness SLA, grain, PK)
│   ├── web_analytics/                   # Event catalog & 7d-click funnel definitions
│   ├── gsheets/gsheets_catalog.yaml     # Governed GSheets registry (RO / append_only / allowlisted upsert)
│   ├── metrics/                         # Metric specs + zero-division-safe ClickHouse SQL
│   └── prompts/                         # Prompt-cache-optimized Jinja2 templates (static prefix / dynamic suffix)
├── agents/
│   ├── registry/                        # YAML agent specs (model, schedule, budgets, HITL targets)
│   ├── schemas.py                       # Pydantic Structured Outputs models
│   ├── compiler.py                      # Context Compiler & Query Builder (token-budget compression)
│   ├── orchestrator.py                  # End-to-end execution pipeline with Freshness, Sandbox & HITL gates
│   └── sandbox/                         # No-egress Dockerfile, AST policy validator, bounded Docker runner
├── observability/                       # Telemetry writer, secret-masking @alert_on_failure, healthchecks
├── integrations/
│   ├── clickhouse/                      # 001_ops_tables.sql DDL + roles & ReplacingMergeTree guide
│   ├── gsheets/                         # Safe 2-way GSheets sync & formula protection guide
│   └── slack/                           # Slack Bolt commands, HITL buttons & Phase 2 thread Q&A plan
└── tests/                               # Zero-credential offline test suite (35 tests: AST, compiler, semantic layer, regressions)
```

---

## Quickstart & Local Verification

All unit and contract tests run **100% offline** — no OpenAI API key, Slack token, or live ClickHouse server is required.

```bash
# 1. Create and activate a Python 3.11+ virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install the package with dev dependencies
pip install -e ".[dev]"

# 3. Run the offline verification test suite
make test

# 4. Run static analysis & formatting checks
make lint
```

Optional: build the isolated no-egress Python sandbox image locally:

```bash
make build-sandbox
```

---

## Roadmap

### Phase 1 — Autonomous Core, CI & Zero-Friction Ops *(Current · v3.1)*
- ClickHouse `marts.*` (RO with quotas) + `ops.*` (`ReplacingMergeTree` memory & telemetry).
- Five-artifact Semantic Layer + token-budgeted Context Compiler & Query Builder.
- Three production agent templates (`cac_anomaly_monitor`, `roas_growth_ideator`, `valuation_researcher`) with Metric Log drafts, `ops.hypotheses` proposals, Slack alerts + HITL approval buttons, and allowlisted Google Sheets sync.
- No-egress Docker Python Sandbox with AST pre-flight policy, bounded output streaming, and forced `docker rm -f` teardown.
- Automated GitHub Actions CI (`Python 3.11 | 3.12`, 35 offline tests, `ruff`) + stdlib-only **Gemini AI PR Audit** posting CTO & Security reviews on Pull Requests.

### Phase 2 — Conversational Follow-Ups & Platform Scale *(Next)*
- **Interactive Slack Alert Thread Q&A:** Reply directly inside any alert thread to run follow-up drill-downs via `gpt-6.1-terra` (`slack_thread_copilot`), hydrated from the persisted `slack_thread_ts` in `ops.metric_log_entries`.
- **Web BI / Copilot UI:** Optional self-serve executive interface layered over the same Semantic Layer and Query Builder.
- **PostgreSQL State Split:** Migrate HITL workflow state and interactive thread memory from ClickHouse `ReplacingMergeTree` to PostgreSQL while keeping analytical telemetry in ClickHouse.
- **Expanded AI PR Reviewer:** Extend the existing Gemini PR workflow with automated semantic-layer SQL linting, metric-guardrail regression checks, and ClickHouse query cost-impact estimation.

---

## License

Released under the [MIT License](LICENSE).
