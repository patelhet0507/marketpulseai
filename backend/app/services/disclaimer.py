"""Mandatory SEBI disclaimer: canonical texts, web acknowledgements, Telegram copy.

Web binding: an acknowledgement is stored per (user, refresh-token *family*,
disclaimer version). The family id is stable across access-token refresh
rotations within one login but is minted fresh on every new login, so the
disclaimer is shown once per login and never re-shown mid-session (page
refresh / session restoration included).

Contexts without a user session (anonymous dev mode, legacy/personal API
keys) are "not applicable": they report ``acknowledged=True`` so API clients
and the no-auth development dashboard are never blocked.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import AuthContext
from app.db.base import utcnow
from app.models.user import DisclaimerAcknowledgement, RefreshToken

DISCLAIMER_VERSION = "1"

WEB_DISCLAIMER_TITLE = "DISCLAIMER"
WEB_DISCLAIMER_PARAGRAPHS: tuple[str, ...] = (
    "We are not registered with the Securities and Exchange Board of India (SEBI) as an "
    "Investment Adviser or Research Analyst. The information provided herein is for general "
    "informational and educational purposes only and does not constitute investment advice, "
    "research recommendations, or an offer or solicitation to buy, sell, or hold any "
    "securities or financial instruments.",
    "Please consult a SEBI-registered professional before making any investment decisions.",
)

# Exact Telegram message (legacy Markdown parse_mode; the asterisks are the
# intended bold markers — the remaining text contains no Markdown specials
# that Telegram would misinterpret).
TELEGRAM_DISCLAIMER_MESSAGE = (
    "⚖️ *MARKETPULSEAI – IMPORTANT DISCLAIMER*\n"
    "\n"
    "We are not registered with the Securities and Exchange Board of India (SEBI) as an "
    "Investment Adviser or Research Analyst.\n"
    "\n"
    "The information provided herein is for general informational and educational purposes "
    "only and does not constitute investment advice, research recommendations, or an offer "
    "or solicitation to buy, sell, or hold any securities or financial instruments.\n"
    "\n"
    "Please consult a SEBI-registered professional before making any investment decisions.\n"
    "\n"
    "*MarketPulseAI is a research and informational platform. All investment decisions "
    "remain your own responsibility.*"
)


def resolve_session_family(db: Session, ctx: AuthContext | None) -> str | None:
    """Refresh-token family for the caller's current session, if any."""
    if ctx is None or not ctx.user_id or not ctx.session_id:
        return None
    row = db.get(RefreshToken, ctx.session_id)
    if row is None or row.user_id != ctx.user_id:
        return None
    return row.family_id


def disclaimer_status(db: Session, ctx: AuthContext | None) -> dict:
    """Acknowledgement state for the caller's current login session."""
    family_id = resolve_session_family(db, ctx)
    if family_id is None:
        # No interactive user session (dev anonymous / API key): not applicable.
        return {"acknowledged": True, "required": False, "disclaimer_version": DISCLAIMER_VERSION}
    row = db.scalar(
        select(DisclaimerAcknowledgement).where(
            DisclaimerAcknowledgement.user_id == ctx.user_id,
            DisclaimerAcknowledgement.family_id == family_id,
            DisclaimerAcknowledgement.disclaimer_version == DISCLAIMER_VERSION,
        )
    )
    acknowledged = row is not None
    return {
        "acknowledged": acknowledged,
        "required": not acknowledged,
        "disclaimer_version": DISCLAIMER_VERSION,
    }


def acknowledge_disclaimer(
    db: Session,
    settings: Settings,
    ctx: AuthContext,
    *,
    request=None,
) -> DisclaimerAcknowledgement:
    """Persist the caller's acknowledgement for this login family (idempotent)."""
    family_id = resolve_session_family(db, ctx)
    if family_id is None or not ctx.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Disclaimer acknowledgement requires a signed-in user session",
        )
    existing = db.scalar(
        select(DisclaimerAcknowledgement).where(
            DisclaimerAcknowledgement.user_id == ctx.user_id,
            DisclaimerAcknowledgement.family_id == family_id,
            DisclaimerAcknowledgement.disclaimer_version == DISCLAIMER_VERSION,
        )
    )
    if existing is not None:
        return existing
    row = DisclaimerAcknowledgement(
        user_id=ctx.user_id,
        family_id=family_id,
        session_id=ctx.session_id,
        disclaimer_version=DISCLAIMER_VERSION,
        acknowledged_at=utcnow(),
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(DisclaimerAcknowledgement).where(
                DisclaimerAcknowledgement.user_id == ctx.user_id,
                DisclaimerAcknowledgement.family_id == family_id,
                DisclaimerAcknowledgement.disclaimer_version == DISCLAIMER_VERSION,
            )
        )
        if existing is not None:
            return existing
        raise
    from app.services.audit import audit_request

    audit_request(
        db, request, actor=ctx.actor, action="auth.disclaimer.acknowledge", outcome="SUCCESS",
        entity_type="user", entity_id=ctx.user_id,
        detail={"disclaimer_version": DISCLAIMER_VERSION, "family_id": family_id},
        actor_user_id=ctx.user_id, trust_proxy=settings.trust_proxy_headers,
    )
    return row
