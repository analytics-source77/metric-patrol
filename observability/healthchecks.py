"""Pre-flight Data Freshness Gate and FinOps Daily Budget Circuit Breaker."""

from __future__ import annotations

from datetime import UTC, datetime


class StaleDataError(RuntimeError):
    """Raised when a required ClickHouse mart exceeds its `freshness_sla_hours` ceiling."""


class BudgetExceededError(RuntimeError):
    """Raised when cumulative daily LLM spend reaches `MAX_DAILY_COST_USD`."""


def check_mart_freshness(
    *,
    table_name: str,
    last_synced_at: datetime,
    sla_hours: int = 24,
    now: datetime | None = None,
) -> float:
    """Verify ClickHouse mart staleness is within `sla_hours`; returns age in hours.

    Raises:
        StaleDataError: If `last_synced_at` is older than `sla_hours`, cancelling the
            agent run before any LLM tokens are consumed ($0 spend).
    """
    reference_now = now or datetime.now(tz=UTC)
    synced_utc = (
        last_synced_at.replace(tzinfo=UTC)
        if last_synced_at.tzinfo is None
        else last_synced_at.astimezone(UTC)
    )
    age_hours = (reference_now - synced_utc).total_seconds() / 3600.0

    if age_hours > sla_hours:
        raise StaleDataError(
            f"Pre-flight gate blocked run: mart `{table_name}` is {age_hours:.1f}h old "
            f"(SLA <= {sla_hours}h)."
        )
    return age_hours


def check_daily_cost_budget(
    *,
    today_spend_usd: float,
    max_daily_cost_usd: float,
) -> float:
    """Verify cumulative UTC daily spend is below `MAX_DAILY_COST_USD`.

    Returns:
        Remaining USD budget for the current UTC day.

    Raises:
        BudgetExceededError: If daily spend has reached or exceeded the hard cap.
    """
    if today_spend_usd >= max_daily_cost_usd:
        raise BudgetExceededError(
            f"Daily FinOps hard stop triggered: today_spend_usd=${today_spend_usd:.2f} "
            f">= MAX_DAILY_COST_USD=${max_daily_cost_usd:.2f}."
        )
    return round(max_daily_cost_usd - today_spend_usd, 4)
