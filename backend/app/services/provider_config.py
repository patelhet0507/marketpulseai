"""Provider configuration validation.

Checks are performed without any network access and never return secret
values - only booleans, reason strings and the *name* of the required env var.
"""

from __future__ import annotations

import re

from app.core.config import Settings

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PLACEHOLDER_DOMAINS = {"example.com", "example.org", "domain.com", "email.com"}

SEC_USER_AGENT_FORMAT = "Organization Name contact@your-domain.com"


def validate_sec_user_agent(value: str | None) -> tuple[bool, str]:
    """SEC requires a descriptive User-Agent containing a real contact email."""
    agent = (value or "").strip()
    if not agent:
        return False, (
            "SEC_USER_AGENT is not set. Required format: "
            f"'{SEC_USER_AGENT_FORMAT}' (no account is needed, only a real contact)."
        )
    if "\n" in agent or "\r" in agent or len(agent) > 200:
        return False, "SEC_USER_AGENT must be a single line under 200 characters."
    match = _EMAIL_RE.search(agent)
    if not match:
        return False, (
            "SEC_USER_AGENT must include a contact email so SEC can reach you, "
            f"e.g. '{SEC_USER_AGENT_FORMAT}'."
        )
    domain = match.group(0).split("@", 1)[1].lower()
    if domain in _PLACEHOLDER_DOMAINS or domain.endswith(".example"):
        return False, (
            f"SEC_USER_AGENT uses the placeholder domain {domain!r}. "
            "SEC requires a real contact address - replace it with your own email."
        )
    return True, "SEC contact configured."


def provider_configuration(settings: Settings) -> dict[str, dict]:
    """Non-secret configuration status for every credential-backed provider."""
    sec_ok, sec_reason = validate_sec_user_agent(settings.sec_user_agent)
    return {
        "sec_edgar": {
            "configured": sec_ok,
            "reason": sec_reason,
            "required_env": "SEC_USER_AGENT",
            "format": SEC_USER_AGENT_FORMAT,
            "documentation": "docs/DATA_SOURCES_AND_QUOTAS.md#sec-edgar",
        },
        "fred": {
            "configured": bool(settings.fred_api_key),
            "reason": "FRED_API_KEY configured." if settings.fred_api_key else "FRED_API_KEY is not set (free key).",
            "required_env": "FRED_API_KEY",
        },
        "finnhub": {
            "configured": bool(settings.finnhub_api_key),
            "reason": "FINNHUB_API_KEY configured." if settings.finnhub_api_key else "FINNHUB_API_KEY is not set (free tier).",
            "required_env": "FINNHUB_API_KEY",
        },
        "alpha_vantage": {
            "configured": bool(settings.alpha_vantage_api_key),
            "reason": "ALPHA_VANTAGE_API_KEY configured." if settings.alpha_vantage_api_key else "ALPHA_VANTAGE_API_KEY is not set (free tier, strict quota).",
            "required_env": "ALPHA_VANTAGE_API_KEY",
        },
        "x_api": {
            "configured": bool(settings.x_bearer_token),
            "reason": "X_BEARER_TOKEN configured." if settings.x_bearer_token else "X_BEARER_TOKEN is not set (paid access in practice).",
            "required_env": "X_BEARER_TOKEN",
        },
        "reddit": {
            "configured": bool(settings.reddit_client_id and settings.reddit_client_secret),
            "reason": "Reddit OAuth credentials configured." if settings.reddit_client_id and settings.reddit_client_secret else "REDDIT_CLIENT_ID/SECRET are not set.",
            "required_env": "REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET",
        },
        "yahoo_prices": {
            "configured": bool(settings.enable_yahoo_prices),
            "reason": "Yahoo price access is enabled (unofficial, delayed)." if settings.enable_yahoo_prices else "ENABLE_YAHOO_PRICES is false (unofficial delayed endpoint disabled by default).",
            "required_env": "ENABLE_YAHOO_PRICES",
        },
        "angelone": {
            "configured": bool(settings.angelone_api_key and settings.angelone_client_code and settings.angelone_pin and settings.angelone_totp_secret),
            "reason": (
                "Angel One SmartAPI credentials configured."
                if (settings.angelone_api_key and settings.angelone_client_code and settings.angelone_pin and settings.angelone_totp_secret)
                else "Angel One is not configured (set ANGELONE_API_KEY, ANGELONE_CLIENT_CODE, ANGELONE_PIN, ANGELONE_TOTP_SECRET)."
            ),
            "required_env": "ANGELONE_API_KEY, ANGELONE_CLIENT_CODE, ANGELONE_PIN, ANGELONE_TOTP_SECRET",
            "documentation": "docs/ANGELONE_INTEGRATION.md",
        },
        "fcm": {
            "configured": bool(settings.fcm_enabled and settings.fcm_service_account_json),
            "reason": "FCM configured." if settings.fcm_enabled and settings.fcm_service_account_json else "FCM_ENABLED/FCM_SERVICE_ACCOUNT_JSON not configured (push disabled).",
            "required_env": "FCM_ENABLED, FCM_SERVICE_ACCOUNT_JSON",
        },
    }
