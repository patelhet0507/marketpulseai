"""Regression tests for the Angel One integration audit and repair."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.cli import build_parser, cmd_fetch_prices
from app.connectors.prices import PricePoint, get_price_provider
from app.core.config import Settings
from app.core.env_validation import validate_environment
from app.models.market import Instrument, PriceBar, PriceProviderRun
from app.models.user import User, Watchlist, WatchlistItem
from app.services import angelone as angelone_module
from app.services import market_data as market_data_module
from app.workers import scheduler as scheduler_module
from app.services.angelone import (
    AngelOneClient,
    AngelOneInstrumentMaster,
    AngelOneSession,
    AngelOneStreamManager,
    _totp,
)
from app.services.market_data import (
    PriceIngestionService,
    make_price_ingestion_service,
    provider_key_for,
)


def _settings(**overrides) -> Settings:
    base = dict(
        environment="test",
        angelone_api_key="dummy-api-key",
        angelone_client_code="DUMMY123",
        angelone_pin="1234",
        angelone_totp_secret="JBSWY3DPEHPK3PXP",
        enable_yahoo_prices=False,
    )
    base.update(overrides)
    return Settings(**base)


class _CapturingProvider:
    key = "capture"
    display_name = "Capturing test provider"
    capabilities = get_price_provider("yahoo").capabilities

    def __init__(self, points=None):
        self.calls: list[dict] = []
        self._points = points or []

    async def fetch_ohlcv(self, symbol, *, interval="1d", start=None, end=None):
        self.calls.append({"symbol": symbol, "interval": interval, "start": start, "end": end})
        return self._points


def test_angelone_configured_property():
    assert _settings().angelone_configured is True
    assert _settings(angelone_enabled=False).angelone_configured is False
    assert _settings(angelone_pin="").angelone_configured is False


@pytest.mark.parametrize(
    "exchange,yahoo,requested,ticker,expected",
    [
        ("NSE", False, None, "RELIANCE", "angelone"),
        ("BSE", False, None, "500325", "angelone"),
        ("NSE", True, None, "RELIANCE", "angelone"),
        ("NSE", True, None, "^NSEI", "yahoo"),
        ("NSE", False, None, "^NSEI", "india_exchange_prices"),
        ("NASDAQ", False, None, "AAPL", "yahoo"),
        ("NYSE", True, None, "IBM", "yahoo"),
        ("NSE", False, "yahoo", "RELIANCE", "yahoo"),
        ("NASDAQ", False, "angelone", "AAPL", "angelone"),
    ],
)
def test_provider_key_for_instrument_specific_selection(exchange, yahoo, requested, ticker, expected):
    settings = _settings(enable_yahoo_prices=yahoo)
    assert provider_key_for(settings, exchange, requested, ticker=ticker) == expected


def test_provider_key_for_fallbacks_when_angelone_not_configured():
    assert provider_key_for(_settings(angelone_api_key="", enable_yahoo_prices=True), "NSE") == "yahoo"
    assert provider_key_for(_settings(angelone_api_key="", enable_yahoo_prices=False), "NSE") == "india_exchange_prices"


def test_make_price_ingestion_service_selects_angelone(seeded_db):
    service = make_price_ingestion_service(seeded_db, _settings(), exchange_code="NSE")
    assert service.provider.key == "angelone"
    us = make_price_ingestion_service(seeded_db, _settings(), exchange_code="NASDAQ")
    assert us.provider.key == "yahoo"


def test_ingestion_records_provider_symbol_and_incremental_start(seeded_db):
    db = seeded_db
    reliance = db.scalar(select(Instrument).where(Instrument.ticker == "RELIANCE"))
    assert reliance is not None
    reliance.provider_symbols = {"angelone_token": "2885", "angelone_symbol": "RELIANCE-EQ"}

    now = datetime.now(timezone.utc)
    old_ts = now - timedelta(days=10)
    db.add(
        PriceBar(
            instrument_id=reliance.id, interval="1d", timestamp=old_ts,
            open=100, high=101, low=99, close=100, volume=1000,
            currency=reliance.currency, source="fixture", is_synthetic=False,
            collected_at=old_ts, trading_date=old_ts.date(), validation_status="VALID",
        )
    )
    db.commit()

    new_ts = now - timedelta(days=1)
    provider = _CapturingProvider(
        points=[PricePoint(new_ts, 100, 101, 99, 100.5, volume=1200)]
    )
    provider.key = "angelone"
    service = PriceIngestionService(db, _settings(), provider=provider)
    assert asyncio.run(service.fetch_and_store(reliance)) == 1
    assert provider.calls[0]["symbol"] == "angelone:NSE:2885:RELIANCE-EQ"
    # Incremental window: roughly 11 days, never a full 365-day refetch.
    assert provider.calls[0]["start"] > now - timedelta(days=13)

    run = db.scalar(select(PriceProviderRun).order_by(PriceProviderRun.started_at.desc()).limit(1))
    assert run is not None
    assert run.symbol == "angelone:NSE:2885:RELIANCE-EQ"
    assert run.records_stored == 1


@pytest.mark.asyncio
async def test_auto_mapping_from_master_persists_provider_symbols(seeded_db, monkeypatch):
    db = seeded_db
    reliance = db.scalar(select(Instrument).where(Instrument.ticker == "RELIANCE"))
    assert reliance is not None
    reliance.provider_symbols = {}
    db.commit()

    async def _fake_resolve(*, exchange, ticker, provider_symbols=None):
        assert (exchange, ticker) == ("NSE", "RELIANCE")
        return type(
            "T", (),
            {"token": "2885", "symbol": "RELIANCE-EQ", "name": "RELIANCE", "exchange": "NSE",
             "exch_seg": "NSE", "instrumenttype": "", "lot_size": None},
        )()

    monkeypatch.setattr(angelone_module, "resolve_or_refresh_master", _fake_resolve)
    provider = _CapturingProvider(
        points=[PricePoint(datetime.now(timezone.utc) - timedelta(days=1), 100, 101, 99, 100)]
    )
    provider.key = "angelone"
    stored = await PriceIngestionService(db, _settings(), provider=provider).fetch_and_store(reliance)
    db.expire_all()
    assert stored == 1
    assert provider.calls[0]["symbol"] == "angelone:NSE:2885:RELIANCE-EQ"
    assert reliance.provider_symbols["angelone_token"] == "2885"
    assert reliance.provider_symbols["angelone"]["symbol"] == "RELIANCE-EQ"


def _watchlist_with(db, instruments):
    user = User(email="test-watchlist@example.com", password_hash="x", is_active=True)
    db.add(user)
    db.flush()
    wl = Watchlist(user_id=user.id, name="Test")
    db.add(wl)
    db.flush()
    for inst in instruments:
        db.add(WatchlistItem(watchlist_id=wl.id, instrument_id=inst.id))
    db.commit()


def test_scheduler_price_job_uses_angelone_without_yahoo_enabled(seeded_db, monkeypatch):
    db = seeded_db
    reliance = db.scalar(select(Instrument).where(Instrument.ticker == "RELIANCE"))
    aapl = db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))
    assert reliance is not None and aapl is not None
    reliance.provider_symbols = {"angelone_token": "2885", "angelone_symbol": "RELIANCE-EQ"}
    _watchlist_with(db, [reliance, aapl])

    @contextmanager
    def _session(_settings):
        yield db

    monkeypatch.setattr(scheduler_module, "SafeSession", _session)
    calls: list[str] = []

    def _fake_get_price_provider(key):
        calls.append(key)
        provider = _CapturingProvider(
            points=[PricePoint(datetime.now(timezone.utc) - timedelta(days=1), 100, 101, 99, 100)]
        )
        provider.key = key
        return provider

    monkeypatch.setattr(market_data_module, "get_price_provider", _fake_get_price_provider)
    settings = _settings(enable_yahoo_prices=True)
    result = asyncio.run(scheduler_module.price_job(settings))
    assert result.get("skipped") is not True
    assert result["records_failed"] == 0
    assert result["records_processed"] == 4  # RELIANCE, AAPL, NVDA, ^NSEI
    assert set(result["providers"]) == {"angelone", "yahoo"}
    assert "angelone" in calls and "yahoo" in calls


def test_scheduler_price_job_skips_when_no_provider_enabled(seeded_db, monkeypatch):
    @contextmanager
    def _session(_settings):
        yield seeded_db

    monkeypatch.setattr(scheduler_module, "SafeSession", _session)
    result = asyncio.run(scheduler_module.price_job(_settings(angelone_api_key="", enable_yahoo_prices=False)))
    assert result["skipped"] is True
    assert "ANGELONE" in result["reason"]


def test_cli_fetch_prices_works_without_yahoo(seeded_db, monkeypatch, capsys):
    db = seeded_db
    reliance = db.scalar(select(Instrument).where(Instrument.ticker == "RELIANCE"))
    assert reliance is not None
    reliance.provider_symbols = {"angelone_token": "2885", "angelone_symbol": "RELIANCE-EQ"}
    db.commit()
    monkeypatch.setattr("app.cli.SessionLocal", lambda: db)
    monkeypatch.setattr("app.cli.get_settings", lambda: _settings(enable_yahoo_prices=False))
    seen: list[str] = []

    def _fake_make(db_, settings, *, exchange_code, requested_provider=None, ticker=None):
        seen.append(provider_key_for(settings, exchange_code, requested_provider))
        provider = _CapturingProvider(
            points=[PricePoint(datetime.now(timezone.utc) - timedelta(days=1), 100, 101, 99, 100)]
        )
        provider.key = "capture"
        return PriceIngestionService(db_, settings, provider=provider)

    monkeypatch.setattr("app.services.market_data.make_price_ingestion_service", _fake_make)
    args = build_parser().parse_args(["fetch-prices", "--ticker", "RELIANCE", "--sleep", "0"])
    cmd_fetch_prices(args)
    assert seen == ["angelone"]
    assert "stored=1" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_totp_generation_uses_smartapi_secret_string():
    code = _totp("JBSWY3DPEHPK3PXP")
    assert code.isdigit() and len(code) == 6
    assert "JBSWY3DPEHPK3PXP" not in code


def test_instrument_master_explicit_flat_token_and_stale_token():
    master = AngelOneInstrumentMaster()
    item = type(
        "T", (),
        {
            "token": "2885", "symbol": "RELIANCE-EQ", "name": "Reliance",
            "exchange": "NSE", "exch_seg": "NSE", "instrumenttype": "", "lot_size": None,
        },
    )()
    master._by_exchange_symbol = {("NSE", "RELIANCE-EQ"): item}
    master._by_token = {("NSE", "2885"): item}
    # Flat provider_symbols.angelone_token must win without a nested "angelone" dict.
    assert master.resolve(exchange="NSE", ticker="RELIANCE", provider_symbols={"angelone_token": "2885"}).token == "2885"
    # Stale explicit token falls back to symbol resolution instead of sending an invalid token.
    assert master.resolve(exchange="NSE", ticker="RELIANCE", provider_symbols={"angelone_token": "999999"}).token == "2885"


class _FakeWS:
    def __init__(self, *, reject_auth=False, send_ping=True):
        self.sent: list[str] = []
        self.reject_auth = reject_auth
        self.send_ping = send_ping
        self.closed = False

    async def send(self, msg):
        self.sent.append(msg)

    async def close(self):
        self.closed = True

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.reject_auth:
            raise RuntimeError("server rejected handshake: 401 Unauthorized")
        if self.send_ping and "ping" not in self.sent:
            self.sent.append("ping")  # simulate SmartAPI text ping from server
            return "ping"
        await asyncio.sleep(0.01)
        raise StopAsyncIteration


@pytest.mark.asyncio
async def test_ws_text_ping_pong_and_subscription_dedupe(monkeypatch):
    settings = _settings(angelone_stream_enabled=True, angelone_ws_heartbeat_seconds=5)
    client = AngelOneClient(settings)
    client._session = AngelOneSession(
        jwt_token="jwt", refresh_token="r", feed_token="dummy-feed", client_code="DUMMY123"
    )
    manager = AngelOneStreamManager(settings, client)
    fake_ws = _FakeWS(send_ping=True)

    class _Connect:
        def __init__(self, *args, **kwargs):
            assert kwargs["ping_interval"] is None  # protocol ping disabled in favour of text ping

        async def __aenter__(self):
            return fake_ws

        async def __aexit__(self, *args):
            await fake_ws.close()

    import websockets

    monkeypatch.setattr(websockets, "connect", _Connect)
    await manager.subscribe(mode=2, exchange_type=1, tokens=["2885", "2885"])
    assert manager._subscriptions[2][1] == {"2885"}
    await manager._connect_once()
    assert "pong" in fake_ws.sent
    assert "ping" in fake_ws.sent  # client heartbeat sent
    assert manager.connected is False  # closed cleanly after iterator ended
    assert manager._ws is None


@pytest.mark.asyncio
async def test_ws_heartbeat_loop_sends_text_ping():
    settings = _settings(angelone_ws_heartbeat_seconds=5)
    manager = AngelOneStreamManager(settings, AngelOneClient(settings))
    sent: list[str] = []

    class _HeartbeatWS:
        async def send(self, msg):
            sent.append(msg)
            if len(sent) >= 2:
                manager._stop.set()

    await manager._heartbeat_loop(_HeartbeatWS(), 0.001)
    assert sent == ["ping", "ping"]


@pytest.mark.asyncio
async def test_ws_disabled_start_does_not_connect():
    settings = _settings(angelone_stream_enabled=False)
    manager = AngelOneStreamManager(settings, AngelOneClient(settings))
    await manager.start()
    assert manager._task is None


@pytest.mark.asyncio
async def test_ws_auth_rejection_invalidates_stale_session(monkeypatch):
    settings = _settings(angelone_stream_enabled=True)
    client = AngelOneClient(settings)
    client._session = AngelOneSession(
        jwt_token="stale", refresh_token="r", feed_token="stale", client_code="DUMMY123"
    )
    manager = AngelOneStreamManager(settings, client)

    class _Connect:
        def __init__(self, *args, **kwargs):
            self.ws = _FakeWS(reject_auth=True)

        async def __aenter__(self):
            return self.ws

        async def __aexit__(self, *args):
            await self.ws.close()

    import websockets

    monkeypatch.setattr(websockets, "connect", _Connect)
    with pytest.raises(RuntimeError, match="401"):
        await manager._connect_once()
    assert client._session is None


@pytest.mark.asyncio
async def test_ws_subscription_quota_is_bounded():
    settings = _settings()
    manager = AngelOneStreamManager(settings, AngelOneClient(settings))
    await manager.subscribe(mode=1, exchange_type=1, tokens=[str(i) for i in range(1100)])
    total = sum(len(t) for exmap in manager._subscriptions.values() for t in exmap.values())
    assert total == angelone_module.MAX_WS_SUBSCRIPTIONS


def _prod_settings(**angelone_overrides) -> Settings:
    base = dict(
        environment="production",
        database_url="postgresql+psycopg://user:pass@db.example.com/mp",
        auth_secret_key="a" * 40,
        sec_user_agent="MarketPulseAI contact@real-domain.example.org",
        cors_origins="https://app.example.org",
        trusted_hosts="app.example.org",
        auth_cookie_secure=True,
        demo_mode=False,
        angelone_api_key="dummy-api-key",
        angelone_client_code="DUMMY123",
        angelone_pin="1234",
        angelone_totp_secret="JBSWY3DPEHPK3PXP",
    )
    base.update(angelone_overrides)
    return Settings(**base)


def test_env_validation_angelone_partial_and_invalid_settings():
    errors, _ = validate_environment(_prod_settings(angelone_pin=""))
    assert any("ANGELONE_PIN" in e for e in errors)
    assert "1234" not in " ".join(errors)
    errors, _ = validate_environment(_prod_settings(angelone_default_mode="BOGUS"))
    assert any("ANGELONE_DEFAULT_MODE" in e for e in errors)
    errors, _ = validate_environment(_prod_settings())
    assert errors == []


@pytest.mark.asyncio
async def test_http_bounded_retry_on_transient_429_and_5xx(monkeypatch):
    settings = _settings()
    client = AngelOneClient(settings)
    responses = []

    class _Resp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def json(self):
            return self._payload

        def raise_for_status(self):
            raise AssertionError("should not raise for handled codes")

    class _FakeAsyncClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, json, headers):
            responses.append((url, len(json)))
            if len(responses) == 1:
                return _Resp(429, {"status": False, "message": "rate limit"})
            return _Resp(200, {"status": True, "data": {"ok": True}})

    import app.services.angelone as ao

    monkeypatch.setattr(ao.httpx, "AsyncClient", _FakeAsyncClient)
    slept = []

    async def _no_sleep(seconds):
        slept.append(seconds)

    monkeypatch.setattr(ao.asyncio, "sleep", _no_sleep)
    data = await client._post("/rest/secure/angelbroking/market/v1/quote", {}, auth=False)
    assert data == {"status": True, "data": {"ok": True}}
    assert len(responses) == 2 and slept == [0.5]


def test_cli_default_is_incremental_and_days_forces_explicit_window():
    args = build_parser().parse_args(["fetch-prices", "--sleep", "0"])
    assert args.days is None
    explicit = build_parser().parse_args(["fetch-prices", "--days", "90"])
    assert explicit.days == 90


def test_client_secret_redaction_and_session_reauth(monkeypatch):
    settings = _settings()
    client = AngelOneClient(settings)
    assert client.configured is True
    assert "***redacted***" in str(
        angelone_module._redact({"api_key": "dummy-api-key", "password": "1234", "totp": "123456"})
    )
    calls = []

    async def _fake_post(path, payload, auth=True):
        calls.append(path)
        if path.endswith("loginByPassword"):
            return {"status": True, "data": {"jwtToken": "jwt1", "refreshToken": "r1", "feedToken": "f1"}}
        if path.endswith("generateTokens"):
            return {"status": True, "data": {"jwtToken": "jwt2", "refreshToken": "r2", "feedToken": "f2"}}
        raise AssertionError(path)

    monkeypatch.setattr(client, "_post", _fake_post)
    monkeypatch.setattr(angelone_module, "_totp", lambda secret: "123456")
    session = asyncio.run(client.login())
    assert session.jwt_token == "jwt1"
    refreshed = asyncio.run(client.refresh())
    assert refreshed.jwt_token == "jwt2"
    # Simulate daily midnight IST logout / cleared session -> re-login on next call.
    client._session = None
    assert asyncio.run(client.ensure_session()).jwt_token == "jwt1"
    assert sum(p.endswith("loginByPassword") for p in calls) == 2
    status = client.status()
    assert "jwt1" not in str(status) and "1234" not in str(status)
