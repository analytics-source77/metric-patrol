"""FinOps & execution telemetry writer for `ops.agent_run_telemetry`."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import uuid4

import structlog

logger = structlog.get_logger(__name__)


class ClickHouseOpsInsertClient(Protocol):
    """Minimal ClickHouse insert interface compatible with `clickhouse-connect`."""

    def insert(
        self,
        table: str,
        data: list[list[Any]],
        column_names: list[str],
    ) -> Any: ...


@dataclass(frozen=True)
class RunTelemetryRecord:
    """Structured telemetry record written per agent execution."""

    agent_id: str
    model: str
    reasoning_effort: str
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    latency_ms: int
    status: str = "success"
    error_message: str = ""
    run_id: str = field(default_factory=lambda: str(uuid4()))
    created_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))

    @property
    def prompt_cache_hit_ratio(self) -> float:
        if self.input_tokens <= 0:
            return 0.0
        return round(self.cached_input_tokens / self.input_tokens, 4)


class TelemetryWriter:
    """Persists agent FinOps & latency telemetry to `ops.agent_run_telemetry`."""

    TABLE_NAME = "ops.agent_run_telemetry"
    COLUMNS = [
        "run_id",
        "created_at",
        "agent_id",
        "model",
        "reasoning_effort",
        "input_tokens",
        "cached_input_tokens",
        "output_tokens",
        "estimated_cost_usd",
        "latency_ms",
        "status",
        "error_message",
    ]

    def __init__(self, ch_ops_client: ClickHouseOpsInsertClient | None = None) -> None:
        self._client = ch_ops_client
        self.buffer: list[RunTelemetryRecord] = []

    def record(self, item: RunTelemetryRecord) -> None:
        """Emit structured log and insert row into `ops.agent_run_telemetry`."""
        self.buffer.append(item)
        logger.info(
            "agent_run_telemetry",
            run_id=item.run_id,
            agent_id=item.agent_id,
            model=item.model,
            reasoning_effort=item.reasoning_effort,
            input_tokens=item.input_tokens,
            cached_input_tokens=item.cached_input_tokens,
            cache_hit_ratio=item.prompt_cache_hit_ratio,
            output_tokens=item.output_tokens,
            estimated_cost_usd=item.estimated_cost_usd,
            latency_ms=item.latency_ms,
            status=item.status,
        )
        if self._client is not None:
            row = [
                item.run_id,
                item.created_at,
                item.agent_id,
                item.model,
                item.reasoning_effort,
                item.input_tokens,
                item.cached_input_tokens,
                item.output_tokens,
                item.estimated_cost_usd,
                item.latency_ms,
                item.status,
                item.error_message,
            ]
            self._client.insert(self.TABLE_NAME, [row], column_names=self.COLUMNS)
