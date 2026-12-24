"""Password policy and bcrypt password hashing.

bcrypt silently truncates at 72 bytes, so a SHA-256 pre-hash (base64 encoded)
is applied before bcrypt to make long passphrases safe. Stored hashes are
bcrypt strings prefixed with ``bcrypt_sha256$`` to identify the scheme.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets

import bcrypt

from app.core.config import Settings

SCHEME_PREFIX = "bcrypt_sha256$"
COMMON_PATTERNS = ("password", "qwerty", "marketpulse", "letmein", "123456", "admin123")

# Invalid bcrypt hash used to equalise timing when a user does not exist.
DUMMY_HASH = "$2b$12$C6UzMDM.H6dfI/f/IKcEeO3bZ6bU4Kq7B6kZ8aP4Q0Y5o3xC0pN9u"


class PasswordPolicyError(ValueError):
    """Raised when a candidate password fails the server-side policy."""


def _prehash(password: str) -> bytes:
    digest = hashlib.sha256(password.encode("utf-8")).digest()
    return base64.b64encode(digest)


def hash_password(password: str, settings: Settings) -> str:
    """Return a salted bcrypt hash; never returns or stores plaintext."""
    validate_password_strength(password, settings, check_common=False)
    salt = bcrypt.gensalt(rounds=max(10, min(settings.bcrypt_rounds, 16)))
    hashed = bcrypt.hashpw(_prehash(password), salt).decode("ascii")
    return f"{SCHEME_PREFIX}{hashed}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Constant-work verification against a stored hash; disables unsafe formats."""
    candidate = _prehash(password)
    target = stored_hash or DUMMY_HASH
    if target.startswith(SCHEME_PREFIX):
        target = target[len(SCHEME_PREFIX):]
    elif target.startswith("!"):
        # Bootstrap/disabled account: never accepts a password.
        bcrypt.checkpw(candidate, DUMMY_HASH.encode("ascii"))
        return False
    elif not (target.startswith("$2a$") or target.startswith("$2b$") or target.startswith("$2y$")):
        # Unknown/legacy scheme: fail closed.
        bcrypt.checkpw(candidate, DUMMY_HASH.encode("ascii"))
        return False
    try:
        return hmac.compare_digest(bcrypt.hashpw(candidate, target.encode("ascii")), target.encode("ascii"))
    except (ValueError, TypeError):
        return False


def verify_dummy_password(password: str) -> None:
    """Burn comparable CPU time when an account does not exist."""
    bcrypt.checkpw(_prehash(password), DUMMY_HASH.encode("ascii"))


def validate_password_strength(password: str, settings: Settings, *, check_common: bool = True) -> None:
    min_len = settings.password_min_length
    max_len = settings.password_max_length
    if len(password) < min_len:
        raise PasswordPolicyError(f"Password must be at least {min_len} characters long")
    if len(password) > max_len:
        raise PasswordPolicyError(f"Password must be at most {max_len} characters long")
    if not re.search(r"[a-z]", password) or not re.search(r"[A-Z]", password):
        raise PasswordPolicyError("Password must include uppercase and lowercase letters")
    if not re.search(r"\d", password):
        raise PasswordPolicyError("Password must include at least one digit")
    if check_common:
        lowered = password.lower()
        if any(pattern in lowered for pattern in COMMON_PATTERNS):
            raise PasswordPolicyError("Password contains a commonly used pattern")


def generate_temporary_password(settings: Settings) -> str:
    """Generate a single-display recovery password meeting the policy."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%^&*"
    while True:
        candidate = "".join(secrets.choice(alphabet) for _ in range(max(16, settings.password_min_length + 4)))
        try:
            validate_password_strength(candidate, settings)
        except PasswordPolicyError:
            continue
        return candidate
