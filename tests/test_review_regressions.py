"""Regression tests for CodeRabbit security, sandbox, HITL, and FinOps findings."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from agents.compiler import HypothesisLogEntry, MetricLogEntry
from agents.orchestrator import LLMUsage, MetricPatrolOrchestrator
from agents.sandbox.runner import SandboxResult, SandboxRunner
from agents.schemas import GSheetsPatchProposal, HypothesisCard
from observability.decorators import redact_secrets
from observability.telemetry import TelemetryWriter

REPO_ROOT = Path(__file__).resolve().parents[1]


# --- 1. Bearer redaction before generic assignments ---


def test_redact_secrets_scrubs_bearer_token_completely() -> None:
    sample = "HTTP error headers={'Authorization': 'Bearer abc123.secret_jwt-token'}"
    redacted = redact_secrets(sample)
    assert "abc123" not in redacted
    assert "secret_jwt-token" not in redacted
    assert "[REDACTED]" in redacted


def test_redact_secrets_preserves_generic_assignment_key_name() -> None:
    assert redact_secrets("password=my_secret_pw") == "password=[REDACTED]"
    assert redact_secrets("Authorization: Bearer tok999").startswith("Authorization:")
    assert "tok999" not in redact_secrets("Authorization: Bearer tok999")


# --- Stubs for offline orchestrator tests ---


class _StubDWHReader:
    def __init__(self, *, stale: bool = False) -> None:
        self.stale = stale

    def get_mart_last_sync(self, table_name: str) -> datetime:
        offset = timedelta(hours=48) if self.stale else timedelta(hours=1)
        return datetime.now(tz=UTC) - offset

    def fetch_snapshot_markdown(self, agent_id: str) -> str:
        return "report_date=2026-12-12 | blended_cac_usd=72.10 | blended_roas=3.40"


class _StubOpsRepo:
    def __init__(self, *, today_spend_usd: float = 0.0) -> None:
        self.today_spend_usd = today_spend_usd
        self.metric_drafts: list[dict[str, Any]] = []
        self.verified_metric_keys: list[tuple[str, str]] = []
        self.hypothesis_proposals: list[tuple[HypothesisCard, str, str]] = []
        self.approved_hypotheses: list[tuple[str, str]] = []

    def get_today_spend_usd(self) -> float:
        return self.today_spend_usd

    def fetch_verified_metric_log(self, limit: int = 50) -> list[MetricLogEntry]:
        return []

    def fetch_hypothesis_log(self, limit: int = 50) -> list[HypothesisLogEntry]:
        return []

    def upsert_metric_log_draft(
        self,
        *,
        idempotency_key: str,
        agent_id: str,
        metric_name: str,
        entry_type: str,
        summary: str,
        slack_thread_ts: str = "",
    ) -> None:
        self.metric_drafts.append(
            {
                "idempotency_key": idempotency_key,
                "agent_id": agent_id,
                "metric_name": metric_name,
                "entry_type": entry_type,
                "summary": summary,
                "slack_thread_ts": slack_thread_ts,
            }
        )

    def verify_metric_log_entry(self, *, idempotency_key: str, verified_by: str) -> None:
        self.verified_metric_keys.append((idempotency_key, verified_by))

    def upsert_hypothesis_proposal(
        self,
        *,
        card: HypothesisCard,
        agent_id: str,
        slack_thread_ts: str = "",
    ) -> None:
        self.hypothesis_proposals.append((card, agent_id, slack_thread_ts))

    def approve_hypothesis(self, *, idempotency_key: str, approved_by: str) -> None:
        self.approved_hypotheses.append((idempotency_key, approved_by))

    def record_hypothesis_outcome(self, outcome: Any) -> None:
        pass


class _StubGSheetsClient:
    def __init__(self) -> None:
        self.applied_patches: list[tuple[GSheetsPatchProposal, list[str], str]] = []

    def read_tabs_markdown(self, tab_names: list[str]) -> str:
        return "Monthly_Targets: max_blended_cac_usd=85.0"

    def apply_allowlisted_patch(
        self,
        patch: GSheetsPatchProposal,
        *,
        writable_columns: list[str],
        approved_by: str,
    ) -> None:
        self.applied_patches.append((patch, writable_columns, approved_by))


class _StubLLMClient:
    def __init__(
        self,
        payload: dict[str, Any],
        usage: LLMUsage | dict[str, int | float],
    ) -> None:
        self.payload = payload
        self.usage = usage
        self.calls = 0

    def run_structured(
        self,
        *,
        model: str,
        reasoning_effort: str,
        system_prefix: str,
        user_suffix: str,
        schema_name: str,
    ) -> tuple[dict[str, Any], LLMUsage | dict[str, int | float]]:
        self.calls += 1
        return self.payload, self.usage


class _StubSlackNotifier:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.posts: list[dict[str, Any]] = []

    def post_agent_alert(
        self,
        *,
        channel: str,
        agent_id: str,
        payload: dict[str, Any],
        hitl_actions: list[dict[str, Any]],
    ) -> str:
        if self.fail:
            raise RuntimeError("Slack post failed with Authorization: Bearer slack_secret_999")
        self.posts.append({"channel": channel, "agent_id": agent_id, "payload": payload})
        return "1733999000.000100"


class _FakeSandboxRunner(SandboxRunner):
    def __init__(self, result: SandboxResult) -> None:
        super().__init__()
        self._result = result

    def run(
        self,
        code: str,
        *,
        timeout_seconds: int | None = None,
        input_files: dict[str, str] | None = None,
        max_output_bytes: int | None = None,
    ) -> SandboxResult:
        return self._result


def _valid_hypothesis_payload() -> dict[str, Any]:
    return {
        "hypothesis_idempotency_key": "hyp-roas-20261212-001",
        "target_metric": "blended_roas",
        "title": "Test annual-first PulseTrack+ hero banner on Meta",
        "rationale": "Cohort data shows annual PulseTrack+ bundles lift 7d-click ROAS by +14%.",
        "channel_or_surface": "meta_ads",
        "expected_impact_pct": 12.5,
        "ice_score": 8.2,
        "evidence_citations": ["marts.mart_ad_spend_daily"],
        "avoided_past_failures": ["hyp-001"],
    }


# --- 2 & 5. HITL append_only enforcement + Hypothesis persistence & approval routing ---


def test_hitl_rejects_mismatched_operation_on_append_only_sheet() -> None:
    ops_repo = _StubOpsRepo()
    gsheets = _StubGSheetsClient()
    orch = MetricPatrolOrchestrator(
        repo_root=REPO_ROOT,
        dwh_reader=_StubDWHReader(),
        ops_repo=ops_repo,
        gsheets_client=gsheets,
        llm_client=_StubLLMClient({}, LLMUsage(10, 5, 0.01)),
        slack_notifier=_StubSlackNotifier(),
        telemetry_writer=TelemetryWriter(),
        approver_ids=["U01GROWTHLEAD"],
    )

    bad_patch = GSheetsPatchProposal(
        sheet_name="Approved_Hypotheses",
        operation="append_or_update_by_key",
        idempotency_key="hyp-roas-20261212-001",
        column_values={"title": "Should be rejected"},
    )

    with pytest.raises(PermissionError, match="append_only"):
        orch.handle_hitl_approval(
            slack_user_id="U01GROWTHLEAD",
            draft_idempotency_key="hyp-roas-20261212-001",
            gsheets_patch=bad_patch,
        )

    assert gsheets.applied_patches == []
    assert ops_repo.approved_hypotheses == []
    assert ops_repo.verified_metric_keys == []


def test_hypothesis_ideator_persists_card_and_routes_hitl_approval() -> None:
    ops_repo = _StubOpsRepo()
    gsheets = _StubGSheetsClient()
    telemetry = TelemetryWriter()
    orch = MetricPatrolOrchestrator(
        repo_root=REPO_ROOT,
        dwh_reader=_StubDWHReader(),
        ops_repo=ops_repo,
        gsheets_client=gsheets,
        llm_client=_StubLLMClient(
            _valid_hypothesis_payload(),
            LLMUsage(input_tokens=1200, cached_input_tokens=800, output_tokens=300, estimated_cost_usd=0.042),
        ),
        slack_notifier=_StubSlackNotifier(),
        telemetry_writer=telemetry,
        approver_ids=["U01GROWTHLEAD"],
    )

    result = orch.run_agent("agents/registry/roas_growth_ideator.yaml")
    assert result.status == "completed"
    assert result.draft_idempotency_key == "hyp-roas-20261212-001"
    assert len(ops_repo.hypothesis_proposals) == 1
    card, saved_agent, saved_ts = ops_repo.hypothesis_proposals[0]
    assert card.hypothesis_idempotency_key == "hyp-roas-20261212-001"
    assert saved_agent == "roas_growth_ideator"
    assert saved_ts == "1733999000.000100"
    assert ops_repo.metric_drafts == []

    patch = GSheetsPatchProposal(
        sheet_name="Approved_Hypotheses",
        operation="append_only",
        idempotency_key="hyp-roas-20261212-001",
        column_values={
            "hypothesis_idempotency_key": "hyp-roas-20261212-001",
            "title": card.title,
        },
    )
    orch.handle_hitl_approval(
        slack_user_id="U01GROWTHLEAD",
        draft_idempotency_key="hyp-roas-20261212-001",
        gsheets_patch=patch,
    )
    assert ops_repo.approved_hypotheses == [("hyp-roas-20261212-001", "U01GROWTHLEAD")]
    assert ops_repo.verified_metric_keys == []
    assert len(gsheets.applied_patches) == 1


# --- 4. Stop run when sandbox fails or times out ---


def test_orchestrator_stops_on_failed_sandbox_and_skips_llm_and_slack() -> None:
    llm = _StubLLMClient({}, LLMUsage(100, 20, 0.01))
    slack = _StubSlackNotifier()
    telemetry = TelemetryWriter()
    failing_sandbox = _FakeSandboxRunner(
        SandboxResult(
            exit_code=1,
            stdout="partial misleading stdout",
            stderr="ZeroDivisionError: division by zero",
            duration_ms=42,
            timed_out=False,
        )
    )

    orch = MetricPatrolOrchestrator(
        repo_root=REPO_ROOT,
        dwh_reader=_StubDWHReader(),
        ops_repo=_StubOpsRepo(),
        gsheets_client=_StubGSheetsClient(),
        llm_client=llm,
        slack_notifier=slack,
        telemetry_writer=telemetry,
        sandbox_runner=failing_sandbox,
    )

    result = orch.run_agent(
        "agents/registry/cac_anomaly_monitor.yaml",
        sandbox_script="print('partial'); 1 / 0",
    )

    assert result.status == "failed_sandbox"
    assert llm.calls == 0
    assert slack.posts == []
    assert len(telemetry.buffer) == 1
    assert telemetry.buffer[0].status == "failed"
    assert telemetry.buffer[0].estimated_cost_usd == 0.0


# --- 6. Telemetry recorded on all non-success exits + required float cost ---


def test_telemetry_recorded_for_budget_and_freshness_early_exits() -> None:
    budget_telemetry = TelemetryWriter()
    budget_orch = MetricPatrolOrchestrator(
        repo_root=REPO_ROOT,
        dwh_reader=_StubDWHReader(),
        ops_repo=_StubOpsRepo(today_spend_usd=30.0),
        gsheets_client=_StubGSheetsClient(),
        llm_client=_StubLLMClient({}, LLMUsage(10, 5, 0.01)),
        slack_notifier=_StubSlackNotifier(),
        telemetry_writer=budget_telemetry,
        max_daily_cost_usd=25.0,
    )
    res_budget = budget_orch.run_agent("agents/registry/cac_anomaly_monitor.yaml")
    assert res_budget.status == "halted_budget"
    assert len(budget_telemetry.buffer) == 1
    assert budget_telemetry.buffer[0].status == "halted_budget"
    assert budget_telemetry.buffer[0].estimated_cost_usd == 0.0

    stale_telemetry = TelemetryWriter()
    stale_orch = MetricPatrolOrchestrator(
        repo_root=REPO_ROOT,
        dwh_reader=_StubDWHReader(stale=True),
        ops_repo=_StubOpsRepo(today_spend_usd=0.0),
        gsheets_client=_StubGSheetsClient(),
        llm_client=_StubLLMClient({}, LLMUsage(10, 5, 0.01)),
        slack_notifier=_StubSlackNotifier(),
        telemetry_writer=stale_telemetry,
    )
    res_stale = stale_orch.run_agent("agents/registry/cac_anomaly_monitor.yaml")
    assert res_stale.status == "skipped_stale_data"
    assert len(stale_telemetry.buffer) == 1
    assert stale_telemetry.buffer[0].status == "skipped_stale_data"
    assert stale_telemetry.buffer[0].estimated_cost_usd == 0.0


def test_telemetry_retains_paid_usage_when_post_llm_step_fails() -> None:
    telemetry = TelemetryWriter()
    orch = MetricPatrolOrchestrator(
        repo_root=REPO_ROOT,
        dwh_reader=_StubDWHReader(),
        ops_repo=_StubOpsRepo(),
        gsheets_client=_StubGSheetsClient(),
        llm_client=_StubLLMClient(
            {"incident_key": "inc-20261212-cac", "metric_log_draft_note": "Spike"},
            {"input_tokens": 900, "cached_input_tokens": 400, "output_tokens": 150, "estimated_cost_usd": 0.031},
        ),
        slack_notifier=_StubSlackNotifier(fail=True),
        telemetry_writer=telemetry,
    )

    with pytest.raises(RuntimeError, match="Slack post failed"):
        orch.run_agent("agents/registry/cac_anomaly_monitor.yaml")

    assert len(telemetry.buffer) == 1
    rec = telemetry.buffer[0]
    assert rec.status == "failed"
    assert rec.estimated_cost_usd == pytest.approx(0.031)
    assert rec.input_tokens == 900
    assert "slack_secret_999" not in rec.error_message


def test_missing_llm_cost_raises_instead_of_defaulting_to_zero() -> None:
    telemetry = TelemetryWriter()
    orch = MetricPatrolOrchestrator(
        repo_root=REPO_ROOT,
        dwh_reader=_StubDWHReader(),
        ops_repo=_StubOpsRepo(),
        gsheets_client=_StubGSheetsClient(),
        llm_client=_StubLLMClient(
            {"incident_key": "inc-20261212-cac"},
            {"input_tokens": 900, "output_tokens": 150},
        ),
        slack_notifier=_StubSlackNotifier(),
        telemetry_writer=telemetry,
    )

    with pytest.raises(ValueError, match="estimated_cost_usd"):
        orch.run_agent("agents/registry/cac_anomaly_monitor.yaml")

    assert len(telemetry.buffer) == 1
    assert telemetry.buffer[0].status == "failed"


# --- 7. SandboxRunner container --name, forced teardown, streaming byte limit & workspace perms ---


def test_build_docker_command_assigns_unique_container_names_and_keeps_rm(tmp_path: Path) -> None:
    runner = SandboxRunner()
    cmd_a = runner.build_docker_command(tmp_path)
    cmd_b = runner.build_docker_command(tmp_path)

    assert "--rm" in cmd_a
    assert "--name" in cmd_a
    name_a = cmd_a[cmd_a.index("--name") + 1]
    name_b = cmd_b[cmd_b.index("--name") + 1]
    assert name_a != name_b
    assert name_a.startswith("metric-patrol-sbx-")


def test_sandbox_runner_forces_docker_rm_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = SandboxRunner(default_timeout_seconds=1, teardown_timeout_seconds=5)
    removed: list[list[str]] = []

    def fake_build_cmd(
        workspace_dir: Path,
        script_name: str = "job.py",
        *,
        container_name: str | None = None,
    ) -> list[str]:
        return [sys.executable, "-c", "import time; time.sleep(10)"]

    real_run = subprocess.run

    def fake_subprocess_run(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["docker", "rm", "-f"]:
            removed.append(cmd)
            assert kwargs.get("check") is False
            assert kwargs.get("timeout") == 5
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(runner, "build_docker_command", fake_build_cmd)
    monkeypatch.setattr(subprocess, "run", fake_subprocess_run)

    result = runner.run("print(1)", timeout_seconds=1)
    assert result.timed_out is True
    assert result.exit_code == 124
    assert len(removed) == 1
    assert removed[0] == ["docker", "rm", "-f", result.container_name]


def test_sandbox_runner_bounds_streaming_output_and_tears_down_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = SandboxRunner(max_output_bytes=1024, teardown_timeout_seconds=5)
    removed: list[list[str]] = []

    def fake_build_cmd(
        workspace_dir: Path,
        script_name: str = "job.py",
        *,
        container_name: str | None = None,
    ) -> list[str]:
        return [sys.executable, "-c", "print('A' * 50000, flush=True)"]

    def fake_subprocess_run(cmd: list[str], *args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[:3] == ["docker", "rm", "-f"]:
            removed.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise AssertionError(f"Unexpected subprocess.run call: {cmd}")

    monkeypatch.setattr(runner, "build_docker_command", fake_build_cmd)
    monkeypatch.setattr(subprocess, "run", fake_subprocess_run)

    result = runner.run("print(1)", timeout_seconds=5)
    assert result.output_limit_exceeded is True
    assert result.exit_code == 137
    assert len(result.stdout.encode("utf-8")) <= 1024
    assert len(removed) == 1
    assert removed[0] == ["docker", "rm", "-f", result.container_name]


def test_workspace_permissions_handles_non_root_without_world_writable_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = SandboxRunner()
    ws = tmp_path / "ws"
    ws.mkdir(mode=0o700)
    job_file = ws / "job.py"
    job_file.write_text("print(1)\n", encoding="utf-8")

    def deny_chown(path: Any, uid: int, gid: int) -> None:
        raise PermissionError("Operation not permitted")

    monkeypatch.setattr(os, "chown", deny_chown)
    runner._prepare_workspace_permissions(ws, [job_file])

    dir_mode = stat.S_IMODE(ws.stat().st_mode)
    file_mode = stat.S_IMODE(job_file.stat().st_mode)
    # Readable/traversable without making workspace root world-writable (no S_IWOTH).
    assert not (dir_mode & stat.S_IWOTH)
    assert dir_mode & stat.S_IXOTH
    assert file_mode & stat.S_IROTH


def test_workspace_permissions_transfers_ownership_to_sandbox_uid_when_permitted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = SandboxRunner()
    ws = tmp_path / "ws_root"
    ws.mkdir(mode=0o700)
    job_file = ws / "job.py"
    job_file.write_text("print(1)\n", encoding="utf-8")

    chowned: list[tuple[Path, int, int]] = []

    def record_chown(path: Any, uid: int, gid: int) -> None:
        chowned.append((Path(path), uid, gid))

    monkeypatch.setattr(os, "chown", record_chown)
    runner._prepare_workspace_permissions(ws, [job_file])

    assert chowned == [(ws, 10001, 10001), (job_file, 10001, 10001)]
    assert stat.S_IMODE(ws.stat().st_mode) == 0o750
    assert stat.S_IMODE(job_file.stat().st_mode) == 0o640
