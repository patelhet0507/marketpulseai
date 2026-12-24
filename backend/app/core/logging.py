"""Centralised structured logging with UTC timestamps and secret sanitisation.

Every log record carries request_id (correlation id), component, optional job
metadata (job_id, job_name, provider), execution duration and success/failure
status via ContextVars. A logging Filter sanitises all records - including ones
emitted by third-party libraries - before formatting.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Iterator

from app.core.config import get_settings

correlation_var: ContextVar[str | None] = ContextVar("mp_request_id", default=None)
component_var: ContextVar[str | None] = ContextVar("mp_component", default=None)
job_id_var: ContextVar[str | None] = ContextVar("mp_job_id", default=None)
job_name_var: ContextVar[str | None] = ContextVar("mp_job_name", default=None)
provider_var: ContextVar[str | None] = ContextVar("mp_provider", default=None)
duration_ms_var: ContextVar[int | None] = ContextVar("mp_duration_ms", default=None)
status_var: ContextVar[str | None] = ContextVar("mp_status", default=None)

_SENSITIVE_KEY = re.compile(
    r"password|passwd|secret|token|api[_-]?key|authorization|cookie|credential|session[_-]?id|private[_-]?key|"
    r"email|phone|mobile|address|date[_-]?of[_-]?birth|\bdob\b|ssn|social[_-]?security|personal[_-]?data|"
    r"first[_-]?name|last[_-]?name|full[_-]?name|ip[_-]?address",
    re.IGNORECASE,
)
_SENSITIVE_VALUE = re.compile(
    r"(mpk?_[A-Za-z0-9_\-]{8,}|mpx_[A-Za-z0-9_\-]{8,}|mpw_[A-Za-z0-9_\-]{8,}|"
    r"Bearer\s+[A-Za-z0-9._\-]+|eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+|"
    r"(?:password|passwd|secret|token|api[_-]?key|authorization|cookie|credential)\s*[:=]\s*[\"']?[^\s;\"',]+|"
    r"(?:access_token|refresh_token|client_secret|session)=[^&\s]+|"
    r"X-API-Key:\s*\S+|Cookie:\s*[^\s;]+|"
    r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}|"
    r"(?<!\d)(?:\+?1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]\d{3}[ .-]\d{4}(?!\d)|"
    r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d))",
    re.IGNORECASE,
)
REDACTED = "[REDACTED]"


def sanitize_log_text(value: object, *, _depth: int = 0) -> object:
    """Redact secrets and personal identifiers from log messages/fields."""
    if _depth > 5:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        return {
            str(k): REDACTED if _SENSITIVE_KEY.search(str(k)) else sanitize_log_text(v, _depth=_depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_log_text(v, _depth=_depth + 1) for v in value[:30]]
    if isinstance(value, str):
        cleaned = _SENSITIVE_VALUE.sub(REDACTED, value)
        return cleaned[:2000]
    return value


class SanitizingFilter(logging.Filter):
    """Apply redaction to every record before any handler formats it."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = sanitize_log_text(record.getMessage())
            record.args = ()
            # Third-party and application records may carry structured values
            # directly in ``extra`` rather than through log_event(). Sanitize
            # those too, while leaving standard LogRecord internals untouched.
            standard = logging.makeLogRecord({}).__dict__
            for key, value in list(record.__dict__.items()):
                if key not in standard and key not in {"msg", "args"}:
                    record.__dict__[key] = sanitize_log_text(value)
        except Exception:  # pragma: no cover - defensive
            record.msg = "[UNFORMATTABLE LOG RECORD]"
            record.args = ()
        return True


class JsonFormatter(logging.Formatter):
    """Production-friendly single-line JSON log records."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "request_id": correlation_var.get(),
            "message": str(record.getMessage()),
        }
        for field, var, default in (
            ("component", component_var, record.name),
            ("job_id", job_id_var, None),
            ("job_name", job_name_var, None),
            ("provider", provider_var, None),
            ("duration_ms", duration_ms_var, None),
            ("status", status_var, None),
        ):
            payload[field] = getattr(record, f"mp_{field}", None) or var.get() or default
        if hasattr(record, "extra_fields"):
            payload["context"] = sanitize_log_text(getattr(record, "extra_fields"))
        if record.exc_info:
            payload["exception"] = sanitize_log_text(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


class TextFormatter(logging.Formatter):
    """Development-friendly single-line log with the same context fields."""

    def format(self, record: logging.LogRecord) -> str:
        stamp = datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat()
        fields = {"request_id": correlation_var.get()}
        component = getattr(record, "mp_component", None) or component_var.get() or record.name
        for field, var in (
            ("job_id", job_id_var), ("job_name", job_name_var), ("provider", provider_var),
            ("duration_ms", duration_ms_var), ("status", status_var),
        ):
            fields[field] = getattr(record, f"mp_{field}", None) or var.get()
        extra = " ".join(f"{k}={v}" for k, v in fields.items() if v is not None)
        if hasattr(record, "extra_fields"):
            extra += " " + json.dumps(sanitize_log_text(getattr(record, "extra_fields")), default=str)
        line = f"{stamp} | {record.levelname:<7} | {component}"
        if extra:
            line += f" | {extra.strip()}"
        line += f" | {record.getMessage()}"
        if record.exc_info:
            line += "\n" + str(sanitize_log_text(self.formatException(record.exc_info)))
        return line


_CONFIGURED = False


def configure_logging() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    settings = get_settings()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if settings.log_format == "json" else TextFormatter())
    handler.addFilter(SanitizingFilter())
    root = logging.getLogger()
    root.setLevel(settings.log_level.upper())
    # Avoid duplicate handlers when tests re-configure settings.
    for existing in list(root.handlers):
        if getattr(existing, "_marketpulse_handler", False):
            root.removeHandler(existing)
    handler._marketpulse_handler = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(name)


def log_event(
    logger: logging.Logger,
    level: int,
    message: str,
    *,
    component: str | None = None,
    job_id: str | None = None,
    job_name: str | None = None,
    provider: str | None = None,
    duration_ms: int | None = None,
    status: str | None = None,
    **fields,
) -> None:
    """Emit a sanitised structured event with explicit reliability context."""
    logger.log(
        level,
        sanitize_log_text(message),
        extra={
            "extra_fields": sanitize_log_text(fields),
            "mp_component": component,
            "mp_job_id": job_id,
            "mp_job_name": job_name,
            "mp_provider": provider,
            "mp_duration_ms": duration_ms,
            "mp_status": status,
        },
    )


@contextmanager
def log_context(
    *,
    request_id: str | None = None,
    component: str | None = None,
    job_id: str | None = None,
    job_name: str | None = None,
    provider: str | None = None,
    duration_ms: int | None = None,
    status: str | None = None,
) -> Iterator[None]:
    """Temporarily bind structured logging context variables."""
    tokens = []
    for var, value in (
        (correlation_var, request_id),
        (component_var, component),
        (job_id_var, job_id),
        (job_name_var, job_name),
        (provider_var, provider),
        (duration_ms_var, duration_ms),
        (status_var, status),
    ):
        if value is not None:
            tokens.append((var, var.set(value)))
    try:
        yield
    finally:
        for var, token in reversed(tokens):
            var.reset(token)
