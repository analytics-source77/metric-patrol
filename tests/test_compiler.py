"""Tests for ContextCompiler token-budget compression & invariant preservation."""

from __future__ import annotations

from pathlib import Path

import pytest

from agents.compiler import (
    ContextCompiler,
    HypothesisLogEntry,
    MetricLogEntry,
    PromptBudgetExceededError,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_compiler_compresses_old_metric_log_while_preserving_invariants() -> None:
    compiler = ContextCompiler(repo_root=REPO_ROOT)

    pinned_entry = MetricLogEntry(
        entry_id="pin-001",
        created_at="2026-06-01T09:00:00Z",
        metric_name="blended_cac",
        entry_type="structural_change",
        summary="PINNED_STRUCTURAL_EVENT: Switched PulseTrack Band Pro checkout to annual-first default.",
        status="verified",
        is_pinned=True,
    )

    draft_entry = MetricLogEntry(
        entry_id="draft-999",
        created_at="2026-12-10T09:00:00Z",
        metric_name="blended_cac",
        entry_type="anomaly_incident",
        summary="UNVERIFIED_DRAFT_SHOULD_NOT_APPEAR_IN_MEMORY",
        status="draft",
        is_pinned=False,
    )

    # Create many verbose historical unpinned verified entries to force budget overflow.
    old_unpinned_entries = [
        MetricLogEntry(
            entry_id=f"hist-{idx:03d}",
            created_at=f"2026-11-{idx:02d}T09:00:00Z",
            metric_name="blended_cac",
            entry_type="anomaly_incident",
            summary=(
                f"Historical verified observation #{idx}: Meta prospecting CPM rose modestly "
                "across US fitness audiences with temporary creative fatigue on Band Core ads "
                "before stabilizing within Finance Monthly_Targets guardrails."
            ),
            status="verified",
            is_pinned=False,
        )
        for idx in range(1, 26)
    ]

    hypothesis_entries = [
        HypothesisLogEntry(
            outcome_id="hyp-001",
            concluded_at="2026-10-15T12:00:00Z",
            target_metric="blended_roas",
            title="Broad TikTok discount hook",
            status="loss",
            observed_lift_pct=-8.4,
            realized_pnl_lift_usd=-14200.0,
            learning_summary="Attracted high-churn buyers with low PulseTrack+ renewal rate.",
        )
    ]

    dwh_snapshot = (
        "DWH_SNAPSHOT_CRITICAL_ROW: report_date=2026-12-11 | blended_cac_usd=78.40 | "
        "blended_roas=3.15 | new_customers=412"
    )

    # First compile with generous budget to verify baseline token size.
    uncompressed = compiler.compile_prompt(
        "agents/registry/cac_anomaly_monitor.yaml",
        dwh_snapshot=dwh_snapshot,
        metric_log_entries=[pinned_entry, draft_entry, *old_unpinned_entries],
        hypothesis_log_entries=hypothesis_entries,
        token_budget_override=20000,
    )
    assert uncompressed.compressed_metric_log_count == 0
    assert "UNVERIFIED_DRAFT_SHOULD_NOT_APPEAR_IN_MEMORY" not in uncompressed.full_prompt

    # Now enforce a tight budget smaller than the uncompressed prompt.
    tight_budget = uncompressed.total_tokens - 250
    compiled = compiler.compile_prompt(
        "agents/registry/cac_anomaly_monitor.yaml",
        dwh_snapshot=dwh_snapshot,
        metric_log_entries=[pinned_entry, draft_entry, *old_unpinned_entries],
        hypothesis_log_entries=hypothesis_entries,
        token_budget_override=tight_budget,
    )

    # 1. Old unpinned metric_log entries were compressed.
    assert compiled.compressed_metric_log_count > 0
    assert "[COMPRESSED]" in compiled.full_prompt
    assert compiled.total_tokens < uncompressed.total_tokens

    # 2. Pinned structural event is guaranteed preserved.
    assert compiled.preserved_pinned_count == 1
    assert "PINNED_STRUCTURAL_EVENT" in compiled.full_prompt

    # 3. Metric guardrails are NEVER truncated.
    assert "Zero-division MUST return 0 via ClickHouse if(denom = 0, 0, num / denom)" in compiled.full_prompt
    assert "Always cross-check Promo_Events" in compiled.full_prompt

    # 4. Live DWH snapshot is NEVER truncated.
    assert "DWH_SNAPSHOT_CRITICAL_ROW" in compiled.full_prompt
    assert "blended_cac_usd=78.40" in compiled.full_prompt

    # 5. Unverified drafts are never leaked into agent memory.
    assert "UNVERIFIED_DRAFT_SHOULD_NOT_APPEAR_IN_MEMORY" not in compiled.full_prompt


def test_compiler_raises_budget_error_when_protected_context_exceeds_budget() -> None:
    compiler = ContextCompiler(repo_root=REPO_ROOT)
    oversized_snapshot = " ".join(str(i) for i in range(9000))

    with pytest.raises(PromptBudgetExceededError):
        compiler.compile_prompt(
            "agents/registry/cac_anomaly_monitor.yaml",
            dwh_snapshot=oversized_snapshot,
            metric_log_entries=[],
            hypothesis_log_entries=[],
        )
