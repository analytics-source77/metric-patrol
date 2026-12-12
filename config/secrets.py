"""Validated environment & secret configuration for Metric Patrol (v3.1).

In production, all sensitive fields are injected from a Secret Manager (AWS Secrets
Manager / GCP Secret Manager / HashiCorp Vault) rather than a checked-in .env file.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings aligned 1-to-1 with `.env.example`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # --- ClickHouse Read-Only Marts Connection (marts.*) ---
    CH_RO_HOST: str = Field(..., min_length=1, description="ClickHouse RO hostname")
    CH_RO_PORT: int = Field(default=8443, ge=1, le=65535)
    CH_RO_USER: str = Field(..., min_length=1, description="Read-only ClickHouse user")
    CH_RO_PASSWORD: SecretStr = Field(..., description="Read-only ClickHouse password")
    CH_RO_DATABASE: str = Field(default="marts", min_length=1)
    CH_RO_SECURE: bool = Field(default=True)

    # --- ClickHouse Operational State Connection (ops.*) ---
    CH_OPS_HOST: str = Field(..., min_length=1, description="ClickHouse OPS hostname")
    CH_OPS_PORT: int = Field(default=8443, ge=1, le=65535)
    CH_OPS_USER: str = Field(..., min_length=1, description="Operational state ClickHouse user")
    CH_OPS_PASSWORD: SecretStr = Field(..., description="Operational state ClickHouse password")
    CH_OPS_DATABASE: str = Field(default="ops", min_length=1)
    CH_OPS_SECURE: bool = Field(default=True)

    # --- OpenAI GPT-6 Suite & FinOps Guardrails ---
    OPENAI_API_KEY: SecretStr = Field(..., description="OpenAI API key")
    MAX_DAILY_COST_USD: float = Field(
        default=25.0,
        gt=0.0,
        le=10000.0,
        description="Hard daily FinOps circuit breaker in USD across all agents",
    )

    # --- Slack Bolt & HITL RBAC ---
    SLACK_BOT_TOKEN: SecretStr = Field(..., description="Slack Bot User OAuth token (xoxb-...)")
    SLACK_APP_TOKEN: SecretStr = Field(..., description="Slack App-Level Socket token (xapp-...)")
    SLACK_APPROVER_IDS: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        description="Comma-separated Slack member IDs authorized to approve HITL actions",
    )

    # --- Google Sheets Service Account & Governed Catalog IDs ---
    GSHEETS_SA_JSON_B64: SecretStr = Field(
        ...,
        description="Base64-encoded Google Cloud service account JSON key",
    )
    GSHEETS_FINANCE_TARGETS_ID: str = Field(..., min_length=5)
    GSHEETS_GROWTH_BACKLOG_ID: str = Field(..., min_length=5)
    GSHEETS_PROMO_CALENDAR_ID: str = Field(..., min_length=5)
    GSHEETS_ANOMALY_TRACKER_ID: str = Field(..., min_length=5)

    @field_validator("SLACK_APPROVER_IDS", mode="before")
    @classmethod
    def _parse_approver_ids(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, list):
            ids = [str(item).strip() for item in value if str(item).strip()]
        elif isinstance(value, str):
            ids = [item.strip() for item in value.split(",") if item.strip()]
        else:
            raise ValueError("SLACK_APPROVER_IDS must be a comma-separated string or list")
        if not ids:
            raise ValueError("SLACK_APPROVER_IDS must contain at least one authorized Slack user ID")
        return ids

    @property
    def gsheets_id_map(self) -> dict[str, str]:
        """Resolve catalog env placeholder keys to configured spreadsheet IDs."""
        return {
            "GSHEETS_FINANCE_TARGETS_ID": self.GSHEETS_FINANCE_TARGETS_ID,
            "GSHEETS_GROWTH_BACKLOG_ID": self.GSHEETS_GROWTH_BACKLOG_ID,
            "GSHEETS_PROMO_CALENDAR_ID": self.GSHEETS_PROMO_CALENDAR_ID,
            "GSHEETS_ANOMALY_TRACKER_ID": self.GSHEETS_ANOMALY_TRACKER_ID,
        }

    def is_slack_approver(self, slack_user_id: str) -> bool:
        """Return True if the given Slack user ID is authorized for HITL approvals."""
        return slack_user_id in self.SLACK_APPROVER_IDS


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance validated from the runtime environment."""
    return Settings()
