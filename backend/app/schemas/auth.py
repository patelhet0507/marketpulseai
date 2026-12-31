"""Authentication, session, API-key and user-management schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

from app.schemas.common import ORMBase

RoleValue = Literal["SUPERADMIN", "OWNER", "ADMIN", "RESEARCHER", "VIEWER"]
ApiKeyScope = Literal["read", "research", "app:read", "app:write", "admin"]


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class RegisterRequest(BaseModel):
    email: EmailStr = Field(max_length=320)
    display_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class PasswordResetRequest(BaseModel):
    email: EmailStr = Field(max_length=320)


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=20, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class RefreshRequest(BaseModel):
    refresh_token: str | None = Field(default=None, max_length=2048)


class DisclaimerStatusOut(BaseModel):
    acknowledged: bool
    required: bool = False
    disclaimer_version: str = "1"


class DisclaimerAckRequest(BaseModel):
    # Only an explicit True counts as acknowledgement.
    acknowledged: Literal[True]


class ProfileUpdate(BaseModel):
    display_name: str = Field(min_length=1, max_length=128)


class UserOut(ORMBase):
    id: str
    email: str
    display_name: str | None = None
    role: str
    is_platform_owner: bool = False
    is_active: bool
    is_verified: bool
    last_login_at: datetime | None = None
    password_changed_at: datetime | None = None
    deactivated_at: datetime | None = None
    created_at: datetime


class AuthSessionOut(BaseModel):
    user: UserOut
    permissions: list[str]
    csrf_token: str
    access_token: str
    expires_at: datetime
    session_id: str
    auth_method: str = "password"


class UserCreate(BaseModel):
    email: EmailStr = Field(max_length=320)
    display_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)
    role: RoleValue = "VIEWER"


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    role: RoleValue | None = None
    is_active: bool | None = None


class SessionOut(BaseModel):
    id: str
    created_at: datetime
    expires_at: datetime
    ip_address: str | None = None
    user_agent: str | None = None
    revoked_at: datetime | None = None
    used_at: datetime | None = None
    is_current: bool = False


class PersonalKeyCreate(BaseModel):
    name: str = Field(min_length=2, max_length=128)
    scopes: list[ApiKeyScope] = Field(min_length=1)
    expires_in_days: int = Field(default=30, ge=1, le=365)


class PersonalKeyOut(ORMBase):
    id: str
    name: str
    prefix: str | None = None
    kind: str
    scopes: list[str]
    last_used_at: datetime | None = None
    last_used_ip: str | None = None
    expires_at: datetime | None = None
    revoked: bool
    revoked_at: datetime | None = None
    revoked_reason: str | None = None
    created_at: datetime


class PersonalKeyCreated(PersonalKeyOut):
    # Plaintext key is returned exactly once and never stored.
    token: str


class EmailNotificationsOut(BaseModel):
    events: dict[str, bool]
    notifier_emails: list[str]
    email_configured: bool


class EmailNotificationsUpdate(BaseModel):
    events: dict[str, bool] = Field(default_factory=dict)
    notifier_emails: list[EmailStr] | None = Field(default=None, max_length=10)


class PublicAuthConfig(BaseModel):
    auth_required: bool
    registration_enabled: bool
    password_reset_enabled: bool
    password_min_length: int
    cookie_auth_enabled: bool
    cookie_secure: bool
    access_token_ttl_seconds: int
    roles: list[str]
