# Metric Patrol — Autonomous AI Analytics & DWH Agent Platform (v3.1)

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![ClickHouse](https://img.shields.io/badge/ClickHouse-marts.*%20%2B%20ops.*-FFCC01?logo=clickhouse&logoColor=black)](https://clickhouse.com/)
[![Docker Sandbox](https://img.shields.io/badge/Docker%20Sandbox-No--Egress-2496ED?logo=docker&logoColor=white)](agents/sandbox/Dockerfile.sandbox)
[![OpenAI GPT-6](https://img.shields.io/badge/OpenAI-GPT--6%20Suite-412991?logo=openai&logoColor=white)](agents/registry/)
[![MIT License](https://img.shields.io/badge/License-MIT-2EA44F)](LICENSE)

> **📄 [View Architecture & Business Alignment Deck (PDF)](docs/Metric_Patrol_Architecture_Deck.pdf)** — Executive & CTO walkthrough covering architecture, AS-IS/TO-BE business case, semantic memory, model routing, and FinOps guardrails (see [`docs/README.md`](docs/README.md) for the slide-by-slide index).

**Metric Patrol** is a Python-first **Architecture RFC & Reference Agent Platform (v3.1)** for autonomous marketing analytics, unit-economics monitoring, and experiment ideation on top of ClickHouse.

- **Reference Domain:** **PulseTrack Wearables** — a synthetic DTC Sports Wearables & Subscription Ecosystem (hardware band + recurring coaching/telemetry membership). Zero proprietary, NDA, or production data is included.
- **Phase 1 Interface Philosophy:** Deliberately **no custom Web UI** in Phase 1. Every workflow operates inside the tools growth and finance teams already live in: **Slack** (`#growth-analytics`, `#metric-patrol-ops`, `/patrol` commands) and **governed Google Sheets**.

---

## Business Impact

Synchronized with the [Architecture & Business Alignment Deck](docs/Metric_Patrol_Architecture_Deck.pdf):

| Pillar | Operational Outcome |
| :--- | :--- |
| **Up to 80% Less Manual Analytics** | Automates daily CAC/ROAS/LTV checks, ad-spend anomaly triage, and Friday executive digests so analysts shift from routine reporting to growth strategy. |
| **Faster Reaction & Less Ad Waste** | Detects blended CAC spikes and paid-channel regressions within hours of DWH sync instead of days later. |
| **Single Source of Truth** | Eliminates "metric wars" across teams by grounding every agent query in version-controlled ClickHouse SQL and shared metric guardrails. |
| **Institutional Memory** | Combines a verified **Metric Log** (incidents + pinned structural changes) with a **Hypothesis Log** (actual A/B outcomes & P&L lift) so teams and agents never repeat failed experiments. |
| **Zero-Friction Adoption** | Delivers alerts, HITL approvals, and structured outputs directly inside **Slack** and **Google Sheets** — zero new BI portals to learn in Phase 1. |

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
        O1["Metric Log Drafts<br/>(ops.metric_log_entries)"]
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
    O2 -->|"Human [Verify]"| O1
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
| [`roas_growth_ideator`](agents/registry/roas_growth_ideator.yaml) | Weekly Mon `10:00 UTC` | `gpt-6.2-sol` (`medium`) | `12,000` | 3 ranked hypothesis cards grounded in `ops.hypothesis_log`; appends to `Approved_Hypotheses` on `[Approve]` |
| [`valuation_researcher`](agents/registry/valuation_researcher.yaml) | Weekly Fri `16:00 UTC` + `/patrol run valuation_researcher` | `gpt-6.2-sol` (`high`) | `15,000` | Executive `weekly_digest` draft in Metric Log + Sandbox cohort math + HITL-gated GSheets summary sync |
| `slack_thread_copilot` *(Phase 2)* | On `@mention` inside alert threads | `gpt-6.1-terra` (`low`) | `6,000` | Interactive drill-down Q&A inside existing alert threads via stored `slack_thread_ts` |

### Built-In FinOps Controls
- **Prompt Caching (50–75% cost reduction):** All Jinja2 templates in [`semantic_layer/prompts/`](semantic_layer/prompts/) place invariant role instructions, metric guardrails, and canonical ClickHouse SQL in the static prefix, while dynamic snapshots (`{{metric_log}}`, `{{hypothesis_log}}`, `{{dwh_snapshot}}`, `{{gsheets_targets}}`) sit strictly in the suffix.
- **Deterministic Context Compression:** [`ContextCompiler`](agents/compiler.py) enforces `token_budget_per_run` by compacting older unpinned `metric_log` and `hypothesis_log` records first — **never** truncating `guardrails`, `is_pinned` structural events, or `dwh_snapshot`.
- **Daily Hard Stop (`MAX_DAILY_COST_USD`):** [`check_daily_cost_budget`](observability/healthchecks.py) queries `ops.agent_run_telemetry` before every run and halts execution before calling the LLM if daily spend reaches the configured ceiling.

---

## Security, Governance & HITL

Metric Patrol is engineered for zero unreviewed mutations and zero data exfiltration:

1. **No-Egress Docker Python Sandbox:** Quantitative checks run inside [`Dockerfile.sandbox`](agents/sandbox/Dockerfile.sandbox) as non-root `USER sandbox` with `--network=none`, `--read-only`, `--cpus=1.0`, `--memory=1g`, `--pids-limit=64`, hard wall-clock timeout, and **zero `.env` or secret passthrough**.
2. **Pre-Execution AST Policy Validator:** [`validate_sandbox_code`](agents/sandbox/policy.py) parses generated Python code before container launch, allowing analytical libraries (`pandas`, `numpy`, `scipy`, `statsmodels`, `matplotlib`, `sandbox_lib`) while blocking `os`, `sys`, `socket`, `subprocess`, `urllib`, `requests`, `http`, `eval`, `exec`, `__import__`, and any `open()` call targeting paths outside `/workspace`.
3. **Secret Hygiene & Safe Error Alerts:** All credentials are validated via [`config/secrets.py`](config/secrets.py) (`pydantic-settings`, sourced from a Secret Manager in production) and automatically redacted from stack traces by [`@alert_on_failure`](observability/decorators.py) before posting to `#metric-patrol-ops`.
4. **Pre-Flight Data Freshness Gate (`24h SLA`):** If any required mart exceeds `freshness_sla_hours: 24`, the orchestrator aborts immediately at `$0` LLM cost and notifies `#metric-patrol-ops`.
5. **Idempotency & Google Sheets Formula Protection:** All writes carry a deterministic `idempotency_key`. Every sheet is governed by [`gsheets_catalog.yaml`](semantic_layer/gsheets/gsheets_catalog.yaml) with explicit access modes (`read_only`, `append_only`, `append_or_update_by_key`) and a strict `writable_columns` allowlist so formula columns are never overwritten.
6. **Slack RBAC:** Only Slack user IDs listed in `SLACK_APPROVER_IDS` can click `[Verify & Sync to GSheets]` or `[Approve]`.

### HITL Approval Matrix

| Action | Initiator | Automated Without Human? | Required Gate & RBAC | Target Side-Effect |
| :--- | :--- | :---: | :--- | :--- |
| Read `marts.*` & `Monthly_Targets` / `Promo_Events` | Any scheduled agent | Yes | ClickHouse RO quotas + 24h Freshness Gate | None (read-only) |
| Save `draft` entry to `ops.metric_log_entries` | `cac_anomaly_monitor` / `valuation_researcher` | Yes | `idempotency_key` deduplication | Draft row (excluded from future agent context until verified) |
| Post alert / digest to `#growth-analytics` | Any agent | Yes | FinOps cap + Structured Output validation | Slack message + stored `slack_thread_ts` |
| Promote `draft` → `verified` & sync `Anomaly_Tracker` | Human click `[Verify & Sync to GSheets]` | **No** | `SLACK_APPROVER_IDS` RBAC + `writable_columns` allowlist | Updates `ops.metric_log_entries` & allowlisted GSheets cells |
| Append idea to `Approved_Hypotheses` | Human click `[Approve]` | **No** | `SLACK_APPROVER_IDS` RBAC + `idempotency_key` | Appends row to `Approved_Hypotheses` tab |
| Modify ad platform bids / budgets | Out of scope | **Never** | Strictly prohibited in v3.1 | Zero ad-platform write credentials exist |

---

## Repository Structure

```text
metric-patrol/
├── docs/                                # Executive & CTO Architecture Deck (PDF/PPTX + TOC)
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
│   ├── orchestrator.py                  # End-to-end execution pipeline with Freshness & HITL gates
│   └── sandbox/                         # No-egress Dockerfile, AST policy validator, Docker runner
├── observability/                       # Telemetry writer, secret-masking @alert_on_failure, healthchecks
├── integrations/
│   ├── clickhouse/                      # 001_ops_tables.sql DDL + roles & ReplacingMergeTree guide
│   ├── gsheets/                         # Safe 2-way GSheets sync & formula protection guide
│   └── slack/                           # Slack Bolt commands, HITL buttons & Phase 2 thread Q&A plan
└── tests/                               # Zero-credential offline test suite (AST, compiler, semantic layer)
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

### Phase 1 — Autonomous Core & Zero-Friction Ops *(Current · v3.1)*
- ClickHouse `marts.*` (RO with quotas) + `ops.*` (`ReplacingMergeTree` memory & telemetry).
- Five-artifact Semantic Layer + token-budgeted Context Compiler & Query Builder.
- Three production agent templates (`cac_anomaly_monitor`, `roas_growth_ideator`, `valuation_researcher`) with Metric Log drafts, Slack alerts + HITL approval buttons, and allowlisted Google Sheets sync.
- No-egress Docker Python Sandbox with AST pre-flight policy enforcement.

### Phase 2 — Conversational Follow-Ups & Platform Scale *(Next)*
- **Interactive Slack Alert Thread Q&A:** Reply directly inside any alert thread to run follow-up drill-downs via `gpt-6.1-terra` (`slack_thread_copilot`), hydrated from the persisted `slack_thread_ts` in `ops.metric_log_entries`.
- **Web BI / Copilot UI:** Optional self-serve executive interface layered over the same Semantic Layer and Query Builder.
- **PostgreSQL State Split:** Migrate HITL workflow state and interactive thread memory from ClickHouse `ReplacingMergeTree` to PostgreSQL while keeping analytical telemetry in ClickHouse.
- **GitHub Actions AI PR Review:** Automated semantic-layer SQL linting, metric-guardrail regression checks, and cost-impact estimation on every PR.

---

## License

Released under the [MIT License](LICENSE).
