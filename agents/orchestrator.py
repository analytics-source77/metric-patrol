"""End-to-end Metric Patrol Orchestrator (v3.1).

Execution Pipeline:
    1. Pre-Flight Data Freshness Gate (`freshness_sla_hours` <= 24h) + Daily FinOps Cap.
    2. DWH Snapshot (`marts.*` RO) & Governed Google Sheets Read (`Monthly_Targets`, `Promo_Events`).
    3. Optional Docker Python Sandbox (AST validation + no-egress container execution;
       stops immediately on failure/timeout/output-limit overflow).
    4. Context Compiler & Query Builder (`token_budget_per_run`, preserves guardrails/pinned/DWH).
    5. OpenAI GPT-6 Structured Outputs inference with required float cost accounting.
    6. Slack alert to `#growth-analytics` with persisted `slack_thread_ts`.
    7. Idempotent persistence to `ops.metric_log_entries` or `ops.hypotheses`.
    8. FinOps telemetry finalized across all exit paths (success, failure, stale, budget).
    9. HITL Gate: RBAC check (`SLACK_APPROVER_IDS`) -> routes metric-log verification vs.
       hypothesis approval -> enforces catalog `access_mode` (`read_only`, `append_only`,
       `append_or_update_by_key`) and `writable_columns` allowlist -> records outcomes in
       `ops.hypothesis_log`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

import structlog

from agents.compiler import ContextCompiler, HypothesisLogEntry, MetricLogEntry
from agents.sandbox.runner import SandboxResult, SandboxRunner
from agents.schemas import GSheetsPatchProposal, HypothesisCard, HypothesisOutcome
from observability.decorators import redact_secrets
from observability.healthchecks import (
    BudgetExceededError,
    StaleDataError,
    check_daily_cost_budget,
    check_mart_freshness,
)
from observability.telemetry import RunTelemetryRecord, TelemetryWriter

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class LLMUsage:
    """Typed token and required USD cost accounting returned by `LLMClient.run_structured`."""

    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    cached_input_tokens: int = 0


class DWHReader(Protocol):
    """Read-only `marts.*` query interface backed by `CH_RO_USER`."""

    def get_mart_last_sync(self, table_name: str) -> datetime: ...
    def fetch_snapshot_markdown(self, agent_id: str) -> str: ...


class OpsRepository(Protocol):
    """Operational `ops.*` storage abstraction (ClickHouse in Phase 1, PostgreSQL in Phase 2)."""

    def get_today_spend_usd(self) -> float: ...
    def fetch_verified_metric_log(self, limit: int = 50) -> list[MetricLogEntry]: ...
    def fetch_hypothesis_log(self, limit: int = 50) -> list[HypothesisLogEntry]: ...
    def upsert_metric_log_draft(
        self,
        *,
        idempotency_key: str,
        agent_id: str,
        metric_name: str,
        entry_type: str,
        summary: str,
        slack_thread_ts: str = "",
    ) -> None: ...
    def verify_metric_log_entry(self, *, idempotency_key: str, verified_by: str) -> None: ...
    def upsert_hypothesis_proposal(
        self,
        *,
        card: HypothesisCard,
        agent_id: str,
        slack_thread_ts: str = "",
    ) -> None: ...
    def approve_hypothesis(self, *, idempotency_key: str, approved_by: str) -> None: ...
    def record_hypothesis_outcome(self, outcome: HypothesisOutcome) -> None: ...


class GSheetsClient(Protocol):
    """Governed Google Sheets client respecting `semantic_layer/gsheets/gsheets_catalog.yaml`."""

    def read_tabs_markdown(self, tab_names: list[str]) -> str: ...
    def apply_allowlisted_patch(
        self,
        patch: GSheetsPatchProposal,
        *,
        writable_columns: list[str],
        approved_by: str,
    ) -> None: ...


class LLMClient(Protocol):
    """OpenAI GPT-6 Structured Outputs client interface."""

    def run_structured(
        self,
        *,
        model: str,
        reasoning_effort: str,
        system_prefix: str,
        user_suffix: str,
        schema_name: str,
    ) -> tuple[dict[str, Any], LLMUsage | dict[str, int | float]]: ...


class SlackNotifier(Protocol):
    """Slack Bolt publisher returning `slack_thread_ts` for audit & Phase 2 thread Q&A."""

    def post_agent_alert(
        self,
        *,
        channel: str,
        agent_id: str,
        payload: dict[str, Any],
        hitl_actions: list[dict[str, Any]],
    ) -> str: ...


@dataclass(frozen=True)
class OrchestratorRunResult:
    """Summary returned by a single orchestrated agent execution."""

    agent_id: str
    status: str  # completed | skipped_stale_data | halted_budget | failed_sandbox
    slack_thread_ts: str = ""
    draft_idempotency_key: str = ""
    payload: dict[str, Any] | None = None
    sandbox_result: SandboxResult | None = None


def _resolve_llm_usage(
    raw_usage: LLMUsage | dict[str, int | float],
    *,
    fallback_input_tokens: int,
) -> LLMUsage:
    """Validate LLM usage metadata and enforce a required non-negative USD cost."""
    if isinstance(raw_usage, LLMUsage):
        cost = raw_usage.estimated_cost_usd
        if cost < 0.0:
            raise ValueError("LLM usage `estimated_cost_usd` must be non-negative")
        return raw_usage

    if not isinstance(raw_usage, dict):
        raise ValueError("LLM usage must be an LLMUsage instance or mapping")

    raw_cost = raw_usage.get("estimated_cost_usd")
    if raw_cost is None or isinstance(raw_cost, bool) or not isinstance(raw_cost, (int, float)):
        raise ValueError(
            "Successful `run_structured` call must provide a numeric `estimated_cost_usd` "
            "to prevent FinOps daily cap bypass"
        )
    cost = float(raw_cost)
    if cost < 0.0:
        raise ValueError("LLM usage `estimated_cost_usd` must be non-negative")

    return LLMUsage(
        input_tokens=int(raw_usage.get("input_tokens", fallback_input_tokens)),
        cached_input_tokens=int(raw_usage.get("cached_input_tokens", 0)),
        output_tokens=int(raw_usage.get("output_tokens", 0)),
        estimated_cost_usd=cost,
    )


class MetricPatrolOrchestrator:
    """Coordinates Metric Patrol's governed agent workflow end-to-end."""

    def __init__(
        self,
        *,
        repo_root: str | Path,
        dwh_reader: DWHReader,
        ops_repo: OpsRepository,
        gsheets_client: GSheetsClient,
        llm_client: LLMClient,
        slack_notifier: SlackNotifier,
        telemetry_writer: TelemetryWriter,
        sandbox_runner: SandboxRunner | None = None,
        max_daily_cost_usd: float = 25.0,
        approver_ids: list[str] | None = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.compiler = ContextCompiler(repo_root=self.repo_root)
        self.dwh_reader = dwh_reader
        self.ops_repo = ops_repo
        self.gsheets_client = gsheets_client
        self.llm_client = llm_client
        self.slack_notifier = slack_notifier
        self.telemetry_writer = telemetry_writer
        self.sandbox_runner = sandbox_runner or SandboxRunner()
        self.max_daily_cost_usd = max_daily_cost_usd
        self.approver_ids = set(approver_ids or [])

    def _record_telemetry(
        self,
        *,
        started_at: datetime,
        agent_id: str,
        model: str,
        reasoning_effort: str,
        status: str,
        usage: LLMUsage | None = None,
        error_message: str = "",
    ) -> None:
        latency_ms = int((datetime.now(tz=UTC) - started_at).total_seconds() * 1000)
        self.telemetry_writer.record(
            RunTelemetryRecord(
                agent_id=agent_id,
                model=model,
                reasoning_effort=reasoning_effort,
                input_tokens=usage.input_tokens if usage is not None else 0,
                cached_input_tokens=usage.cached_input_tokens if usage is not None else 0,
                output_tokens=usage.output_tokens if usage is not None else 0,
                estimated_cost_usd=usage.estimated_cost_usd if usage is not None else 0.0,
                latency_ms=latency_ms,
                status=status,
                error_message=redact_secrets(error_message) if error_message else "",
            )
        )

    def run_agent(
        self,
        agent_yaml_path: str,
        *,
        sandbox_script: str | None = None,
    ) -> OrchestratorRunResult:
        """Execute a registered Metric Patrol agent through all safety gates."""
        started_at = datetime.now(tz=UTC)
        spec = self.compiler.load_agent_spec(agent_yaml_path)
        agent_id = spec["agent_id"]
        model = str(spec["model"])
        reasoning_effort = str(spec.get("reasoning_effort", "low"))

        # 1. Pre-Flight FinOps & Data Freshness Gates ($0 LLM spend if blocked)
        try:
            today_spend = self.ops_repo.get_today_spend_usd()
            check_daily_cost_budget(
                today_spend_usd=today_spend,
                max_daily_cost_usd=self.max_daily_cost_usd,
            )
        except BudgetExceededError as exc:
            logger.warning("finops_daily_budget_halted", agent_id=agent_id, reason=str(exc))
            self._record_telemetry(
                started_at=started_at,
                agent_id=agent_id,
                model=model,
                reasoning_effort=reasoning_effort,
                status="halted_budget",
                error_message=str(exc),
            )
            return OrchestratorRunResult(agent_id=agent_id, status="halted_budget")

        try:
            for mart_path in spec["semantic_context"].get("dwh_marts", []):
                mart_doc = self.compiler.load_yaml(mart_path)
                last_sync = self.dwh_reader.get_mart_last_sync(mart_doc["table"])
                check_mart_freshness(
                    table_name=mart_doc["table"],
                    last_synced_at=last_sync,
                    sla_hours=int(mart_doc.get("freshness_sla_hours", 24)),
                )
        except StaleDataError as exc:
            logger.warning("freshness_sla_gate_blocked", agent_id=agent_id, reason=str(exc))
            self._record_telemetry(
                started_at=started_at,
                agent_id=agent_id,
                model=model,
                reasoning_effort=reasoning_effort,
                status="skipped_stale_data",
                error_message=str(exc),
            )
            return OrchestratorRunResult(agent_id=agent_id, status="skipped_stale_data")

        resolved_usage: LLMUsage | None = None
        try:
            # 2. Read DWH Snapshot, Governed GSheets & Verified Institutional Memory
            dwh_snapshot = self.dwh_reader.fetch_snapshot_markdown(agent_id)
            read_tabs = spec["semantic_context"].get("gsheets_read_tabs", [])
            gsheets_targets = self.gsheets_client.read_tabs_markdown(read_tabs)
            metric_log = self.ops_repo.fetch_verified_metric_log()
            hypothesis_log = self.ops_repo.fetch_hypothesis_log()

            # 3. Optional No-Egress Docker Python Sandbox Computation
            sandbox_result: SandboxResult | None = None
            if sandbox_script and spec.get("sandbox", {}).get("enabled", False):
                sandbox_result = self.sandbox_runner.run(
                    code=sandbox_script,
                    timeout_seconds=int(spec["sandbox"].get("timeout_seconds", 30)),
                )
                if (
                    sandbox_result.timed_out
                    or sandbox_result.output_limit_exceeded
                    or sandbox_result.exit_code != 0
                ):
                    reason = (
                        f"Sandbox failed (exit_code={sandbox_result.exit_code}, "
                        f"timed_out={sandbox_result.timed_out}, "
                        f"output_limit_exceeded={sandbox_result.output_limit_exceeded}): "
                        f"{sandbox_result.stderr}"
                    ).strip()
                    logger.error("sandbox_analysis_failed", agent_id=agent_id, reason=reason)
                    self._record_telemetry(
                        started_at=started_at,
                        agent_id=agent_id,
                        model=model,
                        reasoning_effort=reasoning_effort,
                        status="failed",
                        error_message=reason,
                    )
                    return OrchestratorRunResult(
                        agent_id=agent_id,
                        status="failed_sandbox",
                        sandbox_result=sandbox_result,
                    )
                dwh_snapshot = f"{dwh_snapshot}\n\n### Sandbox Output\n{sandbox_result.stdout}"

            # 4. Context Compiler & Query Builder (token-budgeted, prompt-cache split)
            compiled = self.compiler.compile_prompt(
                agent_yaml_path,
                dwh_snapshot=dwh_snapshot,
                metric_log_entries=metric_log,
                hypothesis_log_entries=hypothesis_log,
                gsheets_targets=gsheets_targets,
            )

            # 5. OpenAI GPT-6 Structured Outputs Call (required float cost accounting)
            payload, raw_usage = self.llm_client.run_structured(
                model=model,
                reasoning_effort=reasoning_effort,
                system_prefix=compiled.static_prefix,
                user_suffix=compiled.dynamic_suffix,
                schema_name=spec["output_schema"],
            )
            resolved_usage = _resolve_llm_usage(
                raw_usage,
                fallback_input_tokens=compiled.total_tokens,
            )

            # 6. Slack Alert -> Persist `slack_thread_ts` for Audit & Phase 2 Thread Q&A
            outputs_cfg = spec.get("outputs", {})
            slack_thread_ts = self.slack_notifier.post_agent_alert(
                channel=outputs_cfg.get("slack_channel", "#growth-analytics"),
                agent_id=agent_id,
                payload=payload,
                hitl_actions=outputs_cfg.get("hitl_actions", []),
            )

            # 7. Persist Idempotent Draft (Metric Log or Hypothesis Proposal)
            draft_key = str(
                payload.get("incident_key")
                or payload.get("hypothesis_idempotency_key")
                or payload.get("digest_idempotency_key")
                or f"{agent_id}:{started_at.strftime('%Y%m%d')}"
            )
            if outputs_cfg.get("create_metric_log_draft", False):
                self.ops_repo.upsert_metric_log_draft(
                    idempotency_key=draft_key,
                    agent_id=agent_id,
                    metric_name=str(payload.get("metric_name", "blended_cac")),
                    entry_type=str(outputs_cfg.get("metric_log_entry_type", "anomaly_incident")),
                    summary=str(payload.get("metric_log_draft_note", "")),
                    slack_thread_ts=slack_thread_ts,
                )
            elif (
                spec.get("output_schema") == "HypothesisCard"
                or "hypothesis_idempotency_key" in payload
            ):
                card = HypothesisCard.model_validate(payload)
                draft_key = card.hypothesis_idempotency_key
                self.ops_repo.upsert_hypothesis_proposal(
                    card=card,
                    agent_id=agent_id,
                    slack_thread_ts=slack_thread_ts,
                )
        except Exception as exc:
            self._record_telemetry(
                started_at=started_at,
                agent_id=agent_id,
                model=model,
                reasoning_effort=reasoning_effort,
                status="failed",
                usage=resolved_usage,
                error_message=f"{type(exc).__name__}: {exc}",
            )
            raise

        # 8. Record Successful FinOps Telemetry
        self._record_telemetry(
            started_at=started_at,
            agent_id=agent_id,
            model=model,
            reasoning_effort=reasoning_effort,
            status="success",
            usage=resolved_usage,
        )

        return OrchestratorRunResult(
            agent_id=agent_id,
            status="completed",
            slack_thread_ts=slack_thread_ts,
            draft_idempotency_key=draft_key,
            payload=payload,
            sandbox_result=sandbox_result,
        )

    def handle_hitl_approval(
        self,
        *,
        slack_user_id: str,
        draft_idempotency_key: str,
        gsheets_patch: GSheetsPatchProposal | None = None,
        hypothesis_outcome: HypothesisOutcome | None = None,
        approval_target: Literal["metric_log", "hypothesis"] | None = None,
    ) -> None:
        """Process an RBAC-validated Slack HITL button click safely.

        Enforces:
        - `SLACK_APPROVER_IDS` membership.
        - Routing to `ops.hypotheses` (`approve_hypothesis`) vs. `ops.metric_log_entries`
          (`verify_metric_log_entry`).
        - Catalog `access_mode` (`read_only` / `append_only` / `append_or_update_by_key`)
          and `writable_columns` allowlist from `semantic_layer/gsheets/gsheets_catalog.yaml`
          so formula columns in Google Sheets can never be overwritten.
        - Recording verified A/B outcomes into `ops.hypothesis_log`.
        """
        if slack_user_id not in self.approver_ids:
            raise PermissionError(
                f"Slack user {slack_user_id} is not authorized in SLACK_APPROVER_IDS"
            )

        resolved_target = approval_target
        if resolved_target is None:
            resolved_target = (
                "hypothesis"
                if gsheets_patch is not None and gsheets_patch.sheet_name == "Approved_Hypotheses"
                else "metric_log"
            )

        if gsheets_patch is not None:
            catalog = self.compiler.load_yaml("semantic_layer/gsheets/gsheets_catalog.yaml")
            sheet_cfg = catalog["sheets"][gsheets_patch.sheet_name]
            access_mode = sheet_cfg["access_mode"]
            if access_mode == "read_only":
                raise PermissionError(f"Sheet {gsheets_patch.sheet_name} is read_only")
            if access_mode == "append_only" and gsheets_patch.operation != "append_only":
                raise PermissionError(
                    f"Sheet {gsheets_patch.sheet_name} is append_only; "
                    f"operation {gsheets_patch.operation} is not allowed"
                )

            writable_columns: list[str] = list(sheet_cfg.get("writable_columns", []))
            disallowed = set(gsheets_patch.column_values.keys()) - set(writable_columns)
            if disallowed:
                raise ValueError(
                    f"Blocked write to non-allowlisted / protected columns on "
                    f"{gsheets_patch.sheet_name}: {sorted(disallowed)}"
                )

        if resolved_target == "hypothesis":
            self.ops_repo.approve_hypothesis(
                idempotency_key=draft_idempotency_key,
                approved_by=slack_user_id,
            )
        else:
            self.ops_repo.verify_metric_log_entry(
                idempotency_key=draft_idempotency_key,
                verified_by=slack_user_id,
            )

        if gsheets_patch is not None:
            self.gsheets_client.apply_allowlisted_patch(
                gsheets_patch,
                writable_columns=writable_columns,
                approved_by=slack_user_id,
            )

        if hypothesis_outcome is not None:
            self.ops_repo.record_hypothesis_outcome(hypothesis_outcome)
