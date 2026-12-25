"""Per-account provider credential schemas. Values are write-only:
responses contain masked hints and status, never the stored secret."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.common import ORMBase


class ProviderCredentialCreate(BaseModel):
    provider: str = Field(min_length=2, max_length=64)
    label: str = Field(default="default", min_length=1, max_length=128)
    value: str = Field(min_length=1, max_length=8192)


class ProviderCredentialUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=128)
    value: str | None = Field(default=None, min_length=1, max_length=8192)
    status: Literal["active", "disabled"] | None = None


class ProviderCredentialOut(ORMBase):
    id: str
    provider: str
    label: str
    masked_hint: str
    status: str
    last_validated_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
