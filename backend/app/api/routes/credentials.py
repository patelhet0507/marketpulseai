"""Per-account provider credentials (encrypted at rest, masked in responses).

Every route resolves ownership from the authenticated principal via the
hardened ``_owner`` helper - a credential id belonging to another account
simply does not exist here (404), so cross-account reads/writes/deletes
are impossible by construction.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.core.security import AuthContext, require_api_key
from app.db.base import new_uuid, utcnow
from app.models.user import ProviderCredential
from app.schemas.credentials import ProviderCredentialCreate, ProviderCredentialOut, ProviderCredentialUpdate
from app.services.audit import audit_request
from app.services.credentials import (
    KNOWN_PROVIDERS,
    decrypt_credential,
    encrypt_credential,
    mask_credential,
    normalize_provider,
)

router = APIRouter(prefix="/credentials", tags=["credentials"], dependencies=[Depends(require_api_key)])


def _owner(ctx: AuthContext) -> str:
    from app.api.routes.user import _owner as resolve_owner

    return resolve_owner(ctx)


def _own_credential(db: DbSession, credential_id: str, user_id: str) -> ProviderCredential:
    row = db.scalar(
        select(ProviderCredential).where(
            ProviderCredential.id == credential_id,
            ProviderCredential.user_id == user_id,
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Credential not found")
    return row


@router.get("", response_model=list[ProviderCredentialOut])
def list_credentials(db: DbSession, ctx: AuthContext = Depends(require_api_key)):
    rows = db.scalars(
        select(ProviderCredential)
        .where(ProviderCredential.user_id == _owner(ctx))
        .order_by(ProviderCredential.provider, ProviderCredential.label)
    ).all()
    return [ProviderCredentialOut.model_validate(row) for row in rows]


@router.get("/providers")
def list_provider_catalog(ctx: AuthContext = Depends(require_api_key)):
    return {"providers": list(KNOWN_PROVIDERS)}


@router.post("", response_model=ProviderCredentialOut, status_code=status.HTTP_201_CREATED)
def create_credential(
    payload: ProviderCredentialCreate,
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    try:
        provider = normalize_provider(payload.provider)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    user_id = _owner(ctx)
    label = payload.label.strip() or "default"
    existing = db.scalar(
        select(ProviderCredential).where(
            ProviderCredential.user_id == user_id,
            ProviderCredential.provider == provider,
            ProviderCredential.label == label,
        )
    )
    if existing is None:
        row = ProviderCredential(
            id=new_uuid(),
            user_id=user_id,
            provider=provider,
            label=label,
            encrypted_value="",
            masked_hint="",
            status="active",
        )
        db.add(row)
    else:
        row = existing
    row.encrypted_value = encrypt_credential(settings, payload.value)
    row.masked_hint = mask_credential(payload.value)
    row.status = "active"
    audit_request(
        db, request, actor=ctx.actor, action="credentials.create", outcome="SUCCESS",
        entity_type="provider_credential", entity_id=row.id,
        detail={"provider": provider, "label": label, "updated_existing": existing is not None},
        actor_user_id=user_id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    db.refresh(row)
    return ProviderCredentialOut.model_validate(row)


@router.put("/{credential_id}", response_model=ProviderCredentialOut)
def update_credential(
    credential_id: str,
    payload: ProviderCredentialUpdate,
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    user_id = _owner(ctx)
    row = _own_credential(db, credential_id, user_id)
    if payload.label is not None:
        row.label = payload.label.strip() or row.label
    if payload.value is not None:
        row.encrypted_value = encrypt_credential(settings, payload.value)
        row.masked_hint = mask_credential(payload.value)
    if payload.status is not None:
        row.status = payload.status
    audit_request(
        db, request, actor=ctx.actor, action="credentials.update", outcome="SUCCESS",
        entity_type="provider_credential", entity_id=row.id,
        detail={"provider": row.provider, "label": row.label, "status": row.status, "value_changed": payload.value is not None},
        actor_user_id=user_id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    db.refresh(row)
    return ProviderCredentialOut.model_validate(row)


@router.post("/{credential_id}/validate", response_model=ProviderCredentialOut)
def validate_credential(
    credential_id: str,
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    """Decrypt-check the stored credential (no live provider call made)."""
    user_id = _owner(ctx)
    row = _own_credential(db, credential_id, user_id)
    try:
        decrypt_credential(settings, row.encrypted_value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    row.last_validated_at = utcnow()
    audit_request(
        db, request, actor=ctx.actor, action="credentials.validate", outcome="SUCCESS",
        entity_type="provider_credential", entity_id=row.id,
        detail={"provider": row.provider, "label": row.label},
        actor_user_id=user_id, trust_proxy=settings.trust_proxy_headers,
    )
    db.commit()
    db.refresh(row)
    return ProviderCredentialOut.model_validate(row)


@router.delete("/{credential_id}")
def delete_credential(
    credential_id: str,
    request: Request,
    db: DbSession,
    settings: SettingsDep,
    ctx: AuthContext = Depends(require_api_key),
):
    user_id = _owner(ctx)
    row = _own_credential(db, credential_id, user_id)
    audit_request(
        db, request, actor=ctx.actor, action="credentials.delete", outcome="SUCCESS",
        entity_type="provider_credential", entity_id=row.id,
        detail={"provider": row.provider, "label": row.label},
        actor_user_id=user_id, trust_proxy=settings.trust_proxy_headers,
    )
    db.delete(row)
    db.commit()
    return {"deleted": True}
