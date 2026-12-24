"""Human review queue and append-only review history."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import DbSession
from app.core.security import require_api_key
from app.schemas.user import ReviewActionCreate, ReviewActionOut, ReviewQueueItemOut
from app.services.review import (
    build_review_queue,
    create_review_action,
    item_history,
    list_review_actions,
)

router = APIRouter(prefix="/review", tags=["review"], dependencies=[Depends(require_api_key)])


@router.get("/queue", response_model=list[ReviewQueueItemOut])
def review_queue(
    db: DbSession,
    item_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    return build_review_queue(db, limit=limit, item_type=item_type)


@router.post("/actions", response_model=ReviewActionOut)
def submit_review(
    payload: ReviewActionCreate,
    db: DbSession,
    request: Request,
):
    return create_review_action(
        db, payload, ip_address=request.client.host if request.client else None
    )


@router.get("/actions", response_model=list[ReviewActionOut])
def review_actions(
    db: DbSession,
    item_type: str | None = None,
    item_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
):
    return list_review_actions(db, item_type=item_type, item_id=item_id, limit=limit)


@router.get("/actions/{item_type}/{item_id}", response_model=list[ReviewActionOut])
def review_item_history(item_type: str, item_id: str, db: DbSession):
    return item_history(db, item_type, item_id)
