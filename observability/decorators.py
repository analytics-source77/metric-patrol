"""Failure alerting decorator with automatic credential redaction."""

from __future__ import annotations

import functools
import re
import traceback
from collections.abc import Callable
from typing import ParamSpec, TypeVar

import structlog

logger = structlog.get_logger(__name__)

P = ParamSpec("P")
R = TypeVar("R")

# Order matters: full Bearer credentials MUST be redacted before generic
# key/value assignments so `Authorization: Bearer <token>` cannot leak `<token>`.
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # OpenAI API keys (sk-..., sk-proj-...)
    (re.compile(r"sk-(?:proj-)?[A-Za-z0-9_\-]{12,}"), "[REDACTED]"),
    # Slack Bot / App / User tokens (xoxb-, xapp-, xoxp-)
    (re.compile(r"x(?:ox[bpa]|app)-[A-Za-z0-9\-]{10,}"), "[REDACTED]"),
    # Bearer tokens (redacted in full before generic `Authorization:` matching)
    (re.compile(r"(?i)Bearer\s+[A-Za-z0-9._\-]+"), "[REDACTED]"),
    # Generic key/token/password assignments in tracebacks or reprs
    (
        re.compile(
            r"(?i)(password|passwd|secret|api_key|token|authorization)\s*([=:])\s*['\"]?([^\s'\",;}]+)"
        ),
        r"\1\2[REDACTED]",
    ),
)


def redact_secrets(text: str) -> str:
    """Scrub API keys, Slack tokens, Bearer headers, and password values from text."""
    redacted = text
    for pattern, replacement in _SECRET_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def alert_on_failure(
    *,
    ops_channel: str = "#metric-patrol-ops",
    notify_fn: Callable[[str, str], None] | None = None,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Wrap an agent entrypoint to post redacted tracebacks to `#metric-patrol-ops`."""

    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            try:
                return func(*args, **kwargs)
            except Exception as exc:
                raw_tb = traceback.format_exc()
                safe_tb = redact_secrets(raw_tb)
                safe_msg = (
                    f":rotating_light: *Metric Patrol Failure* in `{func.__name__}`\n"
                    f"Exception: `{type(exc).__name__}: {redact_secrets(str(exc))}`\n"
                    f"```{safe_tb[-1800:]}```"
                )
                logger.error(
                    "metric_patrol_unhandled_failure",
                    function=func.__name__,
                    ops_channel=ops_channel,
                    error=redact_secrets(str(exc)),
                )
                if notify_fn is not None:
                    notify_fn(ops_channel, safe_msg)
                raise

        return wrapper

    return decorator
