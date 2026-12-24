"""SEC contact validation: no network requests are made."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.connectors.sec_edgar import SECEdgarConnector
from app.core.config import get_settings
from app.core.errors import ConnectorNotConfigured
from app.models.sources import Source
from app.services.ingestion import IngestionService
from app.services.provider_config import provider_configuration, validate_sec_user_agent


def test_sec_user_agent_validation():
    ok, reason = validate_sec_user_agent("")
    assert not ok and "not set" in reason

    ok, reason = validate_sec_user_agent("MarketPulseAI")
    assert not ok and "contact email" in reason

    ok, reason = validate_sec_user_agent("MarketPulseAI test@example.com")
    assert not ok and "placeholder" in reason

    ok, reason = validate_sec_user_agent("MarketPulseAI research@marketpulse.dev")
    assert ok and "configured" in reason.lower()

    ok, _ = validate_sec_user_agent("bad\nheader with name@domain.com")
    assert not ok


def test_provider_configuration_status():
    config = provider_configuration(get_settings())
    sec = config["sec_edgar"]
    assert isinstance(sec["configured"], bool)
    assert sec["required_env"] == "SEC_USER_AGENT"
    assert sec["format"] == "Organization Name contact@your-domain.com"


@pytest.mark.asyncio
async def test_sec_connector_refuses_with_placeholder_contact(seeded_db, monkeypatch):
    db = seeded_db
    settings = get_settings()
    monkeypatch.setattr(settings, "sec_user_agent", "MarketPulseAI test@example.com")
    source = db.scalar(select(Source).where(Source.key == "sec-edgar-8k"))
    connector = SECEdgarConnector(source, settings)
    with pytest.raises(ConnectorNotConfigured):
        await connector.fetch_updates()


@pytest.mark.asyncio
async def test_sec_ingestion_records_not_configured(seeded_db, monkeypatch):
    db = seeded_db
    settings = get_settings()
    monkeypatch.setattr(settings, "sec_user_agent", "MarketPulseAI test@example.com")
    source = db.scalar(select(Source).where(Source.key == "sec-edgar-8k"))
    run = await IngestionService(db, settings).run_source(source)
    assert run.outcome == "NOT_CONFIGURED"
    assert run.status == "skipped"
    assert source.last_success_at is None
    assert source.backoff_until is None
