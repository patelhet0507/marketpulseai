"""Per-account provider credential vault.

Credentials users paste into the dashboard (market-data/news/AI provider
keys, personal Telegram bot tokens) are encrypted at rest with Fernet
(AES-128-CBC + HMAC authentication) and are always scoped by the owning
``user_id``. Plaintext is only ever decrypted server-side at the point of
use for that same account; API responses expose masked hints only.

Resolution policy (never cross-account):
1. The requesting account's own active credential for the provider.
2. Platform-owned env credentials, ONLY when ``allow_platform`` is
   explicitly true (shared system jobs). A user's request never silently
   falls back to another user's credential - there is no such code path.
"""

from __future__ import annotations

import base64
import hashlib
import re

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings

# Known provider slugs. The slug pattern also accepts future providers
# saved as "<slug>" so new integrations don't need a code change first.
KNOWN_PROVIDERS: tuple[str, ...] = (
    "alpha_vantage",
    "finnhub",
    "twelve_data",
    "polygon",
    "financial_modeling_prep",
    "fred",
    "newsapi",
    "openai",
    "anthropic",
    "gemini",
    "groq",
    "cohere",
    "telegram",
    "generic",
)
_PROVIDER_SLUG = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")

# Platform-owned (env) credentials per provider slug. Used only for
# shared/system jobs or when a caller explicitly allows platform fallback.
PLATFORM_ENV_KEYS: dict[str, str] = {
    "alpha_vantage": "alpha_vantage_api_key",
    "finnhub": "finnhub_api_key",
    "fred": "fred_api_key",
}


def normalize_provider(provider: str) -> str:
    slug = str(provider or "").strip().lower().replace(" ", "_").replace("-", "_")
    if not _PROVIDER_SLUG.match(slug):
        raise ValueError(f"Invalid provider name: {provider!r}")
    return slug


def _fernet(settings: Settings) -> Fernet:
    key = (settings.credential_encryption_key or "").strip()
    if key:
        return Fernet(key.encode())
    # Derive a stable 32-byte key from the auth secret so dev/test work
    # without extra config. Production should set CREDENTIAL_ENCRYPTION_KEY
    # explicitly (see env_validation warning).
    material = ("marketpulse-credentials-v1:" + settings.effective_auth_secret_key).encode()
    derived = base64.urlsafe_b64encode(hashlib.sha256(material).digest())
    return Fernet(derived)


def encrypt_credential(settings: Settings, plaintext: str) -> str:
    return _fernet(settings).encrypt(str(plaintext).encode()).decode()


def decrypt_credential(settings: Settings, ciphertext: str) -> str:
    try:
        return _fernet(settings).decrypt(str(ciphertext).encode()).decode()
    except InvalidToken as exc:
        raise ValueError("Stored credential cannot be decrypted (encryption key changed?)") from exc


def mask_credential(plaintext: str) -> str:
    """Display-safe hint: never more than the last 4 characters."""
    value = str(plaintext or "")
    if len(value) <= 4:
        return "••••"
    return "••••" + value[-4:]


def get_active_credential_value(db: Session, settings: Settings, user_id: str, provider: str) -> str | None:
    """This account's own active credential for a provider (decrypted)."""
    from app.models.user import ProviderCredential

    slug = normalize_provider(provider)
    row = db.scalar(
        select(ProviderCredential).where(
            ProviderCredential.user_id == user_id,
            ProviderCredential.provider == slug,
            ProviderCredential.status == "active",
        ).order_by(ProviderCredential.created_at.desc())
    )
    if row is None:
        return None
    return decrypt_credential(settings, row.encrypted_value)


def resolve_provider_key(
    db: Session,
    settings: Settings,
    provider: str,
    *,
    user_id: str | None = None,
    allow_platform: bool = False,
) -> str | None:
    """Resolve a provider key without ever crossing account boundaries.

    Personal credential (for ``user_id``) wins. Platform env credentials
    are used only when ``allow_platform`` is explicitly requested (shared
    system jobs); otherwise returns None rather than borrowing anyone's key.
    """
    slug = normalize_provider(provider)
    if user_id:
        value = get_active_credential_value(db, settings, user_id, slug)
        if value:
            return value
    if allow_platform:
        env_attr = PLATFORM_ENV_KEYS.get(slug)
        if env_attr:
            value = getattr(settings, env_attr, "") or ""
            return value or None
    return None
