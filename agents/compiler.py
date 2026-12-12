"""Context Compiler & Query Builder for Metric Patrol (v3.1).

Responsibilities:
1. Load semantic-layer artifacts (DWH marts, metric guardrails + ClickHouse SQL,
   governed Google Sheets metadata, and prompt templates).
2. Assemble prompt-cache-friendly prompts with an invariant static prefix and a
   per-run dynamic suffix.
3. Enforce `token_budget_per_run` by compacting older unpinned `metric_log` and
   `hypothesis_log` records first while NEVER truncating `guardrails`,
   `is_pinned` Metric Log entries, or `dwh_snapshot`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

try:
    import tiktoken
except ImportError:  # pragma: no cover - optional fallback
    tiktoken = None  # type: ignore[assignment]


class PromptBudgetExceededError(ValueError):
    """Raised when protected prompt context still exceeds `token_budget_per_run`."""


@dataclass(frozen=True)
class MetricLogEntry:
    """Single institutional memory record from `ops.metric_log_entries`."""

    entry_id: str
    created_at: str
    metric_name: str
    entry_type: str
    summary: str
    status: str = "verified"
    is_pinned: bool = False


@dataclass(frozen=True)
class HypothesisLogEntry:
    """Single historical experiment outcome from `ops.hypothesis_log`."""

    outcome_id: str
    concluded_at: str
    target_metric: str
    title: str
    status: str  # win | loss | inconclusive
    observed_lift_pct: float
    realized_pnl_lift_usd: float
    learning_summary: str


@dataclass(frozen=True)
class CompiledPrompt:
    """Result of compiling an agent prompt within its token budget."""

    agent_id: str
    static_prefix: str
    dynamic_suffix: str
    full_prompt: str
    total_tokens: int
    token_budget: int
    compressed_metric_log_count: int = 0
    compressed_hypothesis_log_count: int = 0
    preserved_pinned_count: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


class TokenCounter:
    """Offline-safe token counter using tiktoken when cached, else deterministic fallback."""

    _TOKEN_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)

    def __init__(self, encoding_name: str = "cl100k_base") -> None:
        self._encoding = None
        if tiktoken is not None:
            try:
                self._encoding = tiktoken.get_encoding(encoding_name)
            except Exception:
                # Airgapped CI or sandbox without cached BPE vocab: fall back cleanly.
                self._encoding = None

    def count(self, text: str) -> int:
        if not text:
            return 0
        if self._encoding is not None:
            return len(self._encoding.encode(text))
        return len(self._TOKEN_RE.findall(text))


class ContextCompiler:
    """Compiles semantic context & verified memory within `token_budget_per_run`."""

    def __init__(
        self,
        repo_root: str | Path = ".",
        token_counter: TokenCounter | None = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.token_counter = token_counter or TokenCounter()
        self._jinja_env = Environment(
            loader=FileSystemLoader(str(self.repo_root)),
            undefined=StrictUndefined,
            autoescape=False,
            trim_blocks=True,
            lstrip_blocks=True,
        )

    def load_yaml(self, relative_path: str) -> dict[str, Any]:
        full_path = self.repo_root / relative_path
        with full_path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        if not isinstance(data, dict):
            raise ValueError(f"Expected YAML mapping in {relative_path}")
        return data

    def load_agent_spec(self, agent_yaml_path: str) -> dict[str, Any]:
        return self.load_yaml(agent_yaml_path)

    def build_static_context(self, agent_spec: dict[str, Any]) -> tuple[str, str]:
        """Load invariant guardrails and canonical ClickHouse SQL for prompt caching."""
        semantic_ctx = agent_spec["semantic_context"]
        guardrail_lines: list[str] = []
        sql_blocks: list[str] = []

        for metric_path in semantic_ctx.get("metrics", []):
            metric_doc = self.load_yaml(metric_path)
            metric_name = metric_doc["metric_name"]
            guardrail_lines.append(f"## {metric_name} ({metric_doc.get('formula', '')})")
            for rule in metric_doc.get("guardrails", []):
                guardrail_lines.append(f"- {rule}")

            sql_path = metric_doc.get("sql_path")
            if sql_path:
                sql_text = (self.repo_root / sql_path).read_text(encoding="utf-8").strip()
                sql_blocks.append(f"-- Source: {sql_path}\n{sql_text}")

        for mart_path in semantic_ctx.get("dwh_marts", []):
            mart_doc = self.load_yaml(mart_path)
            sla = mart_doc.get("freshness_sla_hours", 24)
            guardrail_lines.append(
                f"- Mart `{mart_doc['table']}` freshness SLA: <= {sla}h "
                f"(grain: {', '.join(mart_doc.get('grain', []))})"
            )

        return "\n".join(guardrail_lines), "\n\n".join(sql_blocks)

    def load_gsheets_context(self, agent_spec: dict[str, Any]) -> dict[str, Any]:
        """Return governed Google Sheets schema slices allowed for this agent."""
        semantic_ctx = agent_spec["semantic_context"]
        catalog_path = semantic_ctx.get("gsheets_catalog")
        if not catalog_path:
            return {}
        catalog = self.load_yaml(catalog_path)
        sheets = catalog.get("sheets", {})
        read_tabs = semantic_ctx.get("gsheets_read_tabs", [])
        return {
            tab: {
                "owner": sheets[tab].get("owner"),
                "access_mode": sheets[tab].get("access_mode"),
                "columns": [c["name"] for c in sheets[tab].get("columns", [])],
            }
            for tab in read_tabs
            if tab in sheets
        }

    def compile_prompt(
        self,
        agent_yaml_path: str,
        *,
        dwh_snapshot: str,
        metric_log_entries: list[MetricLogEntry],
        hypothesis_log_entries: list[HypothesisLogEntry] | None = None,
        gsheets_targets: str = "",
        token_budget_override: int | None = None,
    ) -> CompiledPrompt:
        """Render the agent prompt while enforcing `token_budget_per_run`.

        Compression order when over budget:
        1. Compact oldest unpinned `metric_log_entries` (preserving all `is_pinned=True`
           entries untouched).
        2. Compact oldest `hypothesis_log_entries`.
        3. NEVER truncate `guardrails`, `is_pinned` entries, or `dwh_snapshot`.
        """
        agent_spec = self.load_agent_spec(agent_yaml_path)
        agent_id = agent_spec["agent_id"]
        token_budget = token_budget_override or int(agent_spec["token_budget_per_run"])
        template_path = agent_spec["semantic_context"]["prompt_template"]
        template = self._jinja_env.get_template(template_path)

        guardrails, canonical_sql = self.build_static_context(agent_spec)
        gsheets_meta = self.load_gsheets_context(agent_spec)
        gsheets_block = gsheets_targets.strip() or json.dumps(gsheets_meta, indent=2)

        # Only verified (or pinned) Metric Log records are eligible for agent memory.
        eligible_metric_logs = [
            entry
            for entry in metric_log_entries
            if entry.is_pinned or entry.status == "verified"
        ]
        pinned_logs = sorted(
            [e for e in eligible_metric_logs if e.is_pinned],
            key=lambda e: e.created_at,
            reverse=True,
        )
        unpinned_logs = sorted(
            [e for e in eligible_metric_logs if not e.is_pinned],
            key=lambda e: e.created_at,
            reverse=True,
        )
        hyp_logs = sorted(
            list(hypothesis_log_entries or []),
            key=lambda e: e.concluded_at,
            reverse=True,
        )

        kept_unpinned = list(unpinned_logs)
        kept_hyps = list(hyp_logs)
        compressed_metric_count = 0
        compressed_hyp_count = 0

        def _render(
            u_logs: list[MetricLogEntry],
            h_logs: list[HypothesisLogEntry],
            comp_m: int,
            comp_h: int,
        ) -> str:
            return template.render(
                guardrails=guardrails,
                canonical_sql=canonical_sql,
                metric_log=self._format_metric_log(pinned_logs, u_logs, comp_m),
                hypothesis_log=self._format_hypothesis_log(h_logs, comp_h),
                dwh_snapshot=dwh_snapshot,
                gsheets_targets=gsheets_block,
            )

        rendered = _render(kept_unpinned, kept_hyps, compressed_metric_count, compressed_hyp_count)
        total_tokens = self.token_counter.count(rendered)

        # Step 1: Drop oldest unpinned metric_log entries while over budget.
        while total_tokens > token_budget and kept_unpinned:
            kept_unpinned.pop()
            compressed_metric_count += 1
            rendered = _render(
                kept_unpinned, kept_hyps, compressed_metric_count, compressed_hyp_count
            )
            total_tokens = self.token_counter.count(rendered)

        # Step 2: Drop oldest hypothesis_log entries while still over budget.
        while total_tokens > token_budget and kept_hyps:
            kept_hyps.pop()
            compressed_hyp_count += 1
            rendered = _render(
                kept_unpinned, kept_hyps, compressed_metric_count, compressed_hyp_count
            )
            total_tokens = self.token_counter.count(rendered)

        if total_tokens > token_budget:
            raise PromptBudgetExceededError(
                f"Compiled prompt for `{agent_id}` exceeds token_budget_per_run "
                f"after compressing all eligible history ({total_tokens} > {token_budget} tokens)."
            )

        # Split static prefix vs dynamic suffix for OpenAI Prompt Caching telemetry.
        marker = "### Verified & Pinned Metric Log"
        if marker in rendered:
            static_prefix, rest = rendered.split(marker, 1)
            dynamic_suffix = marker + rest
        else:
            static_prefix = rendered
            dynamic_suffix = ""

        return CompiledPrompt(
            agent_id=agent_id,
            static_prefix=static_prefix.strip(),
            dynamic_suffix=dynamic_suffix.strip(),
            full_prompt=rendered,
            total_tokens=total_tokens,
            token_budget=token_budget,
            compressed_metric_log_count=compressed_metric_count,
            compressed_hypothesis_log_count=compressed_hyp_count,
            preserved_pinned_count=len(pinned_logs),
            metadata={
                "model": agent_spec["model"],
                "reasoning_effort": agent_spec.get("reasoning_effort", "low"),
                "gsheets_read_tabs": agent_spec["semantic_context"].get("gsheets_read_tabs", []),
            },
        )

    @staticmethod
    def _format_metric_log(
        pinned: list[MetricLogEntry],
        unpinned: list[MetricLogEntry],
        compressed_count: int,
    ) -> str:
        lines: list[str] = []
        if pinned:
            lines.append("#### Pinned Structural Events (Never Truncated)")
            for item in pinned:
                lines.append(
                    f"- [PINNED][{item.created_at}] ({item.metric_name} · {item.entry_type}) "
                    f"{item.summary}"
                )
        if unpinned:
            lines.append("#### Recent Verified Metric Log Entries")
            for item in unpinned:
                lines.append(
                    f"- [{item.created_at}] ({item.metric_name} · {item.entry_type}) {item.summary}"
                )
        if compressed_count > 0:
            lines.append(
                f"- [COMPRESSED] {compressed_count} older unpinned metric_log entries omitted "
                f"to satisfy token_budget_per_run."
            )
        return "\n".join(lines) if lines else "No prior verified Metric Log entries."

    @staticmethod
    def _format_hypothesis_log(
        entries: list[HypothesisLogEntry],
        compressed_count: int,
    ) -> str:
        lines: list[str] = []
        for item in entries:
            lines.append(
                f"- [{item.concluded_at}] ({item.target_metric} · {item.status.upper()} · "
                f"lift={item.observed_lift_pct:+.1f}% · pnl=${item.realized_pnl_lift_usd:+,.0f}) "
                f"{item.title}: {item.learning_summary}"
            )
        if compressed_count > 0:
            lines.append(
                f"- [COMPRESSED] {compressed_count} older hypothesis_log records omitted "
                f"to satisfy token_budget_per_run."
            )
        return "\n".join(lines) if lines else "No prior Hypothesis Log outcomes."
