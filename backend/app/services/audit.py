"""Structured, sanitised security and domain audit logging."""

from __future__ import annotations

import re
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.logging import correlation_var
from app.models.user import AuditLog

SENSITIVE_KEY = re.compile(
    r"password|passwd|secret|token|api[_-]?key|authorization|cookie|credential|bearer|private[_-]?key",
    re.IGNORECASE,
)
SENSITIVE_VALUE = re.compile(r"(mpk?_[A-Za-z0-9_\-]{8,}|Bearer\s+\S+|eyJ[A-Za-z0-9_\-]+\.)", re.IGNORECASE)
REDACTED = "[REDACTED]"


def sanitize_audit_detail(value: Any, *, _depth: int = 0) -> Any:
    """Recursively remove secrets from audit metadata before persistence."""
    if _depth > 6:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if SENSITIVE_KEY.search(key_str):
                result[key_str] = REDACTED
            else:
                result[key_str] = sanitize_audit_detail(item, _depth=_depth + 1)
        return result
    if isinstance(value, (list, tuple)):
        return [sanitize_audit_detail(item, _depth=_depth + 1) for item in value[:50]]
    if isinstance(value, str):
        if SENSITIVE_VALUE.search(value):
            return REDACTED
        return value[:1000]
    return value


def client_ip(request: Request | None, *, trust_proxy: bool = False) -> str | None:
    if request is None:
        return None
    if trust_proxy:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else None


def correlation_id(request: Request | None) -> str | None:
    if request is None:
        return None
    value = getattr(request.state, "correlation_id", None)
    return str(value)[:64] if value else None


def record_audit(
    db: Session,
    *,
    actor: str,
    action: str,
    entity_type: str | None = None,
    entity_id: str | None = None,
    detail: dict[str, Any] | None = None,
    ip_address: str | None = None,
    outcome: str = "SUCCESS",
    correlation: str | None = None,
    actor_user_id: str | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor=actor[:128],
        user_id=actor_user_id,
        action=action[:128],
        entity_type=entity_type[:64] if entity_type else None,
        entity_id=entity_id[:36] if entity_id else None,
        detail=sanitize_audit_detail(detail or {}),
        ip_address=ip_address,
        outcome=outcome[:16],
        correlation_id=correlation or correlation_var.get(),
    )
    db.add(entry)
    db.flush()
    return entry


def audit_request(
    db: Session,
    request: Request | None,
    *,
    actor: str,
    action: str,
    outcome: str = "SUCCESS",
    entity_type: str | None = None,
    entity_id: str | None = None,
    detail: dict[str, Any] | None = None,
    actor_user_id: str | None = None,
    trust_proxy: bool = False,
) -> AuditLog:
    principal = getattr(request.state, "principal", None) if request is not None else None
    return record_audit(
        db,
        actor=actor or getattr(principal, "actor", "system") or "system",
        actor_user_id=actor_user_id or getattr(principal, "user_id", None),
        action=action,
        outcome=outcome,
        entity_type=entity_type,
        entity_id=entity_id,
        detail=detail,
        ip_address=client_ip(request, trust_proxy=trust_proxy),
        correlation=correlation_id(request),
    )
