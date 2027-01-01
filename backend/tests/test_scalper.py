"""Scalper Mode: query validation, indicators, Angel One reliability, isolation and alerts."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.main import app
from app.models.market import Exchange, Instrument, PriceBar
from app.models.scalper import ScalperAlert, ScalperAlertEvent, ScalperSavedScreen
from app.models.user import User, Watchlist, WatchlistItem
from app.services import angelone as angelone_module
from app.services.angelone import AngelOneAuthError, AngelOneRateLimitError, AngelOneSession, _totp
from app.services.scalper import alerts as alerts_module
from app.services.scalper import market as market_module
from app.services.scalper.fundamentals import import_fundamentals_csv
from app.services.scalper.indicators import (
    Candle, aggregate_candles, atr, bollinger, compute_indicators, ema,
    latest_snapshot, macd, relative_volume, rsi, sma, vwap,
)
from app.services.scalper.market import ScalperMarketService
from app.services.scalper.query import PRESET_STRATEGIES, QueryNode, ScreenRequest, count_conditions, evaluate_node
from app.services.scalper.scoring import compute_score

TEST_SECRET = "scalper-unit-test-secret-not-for-production-0123456789"
PASSWORD = "Str0ng-Passphrase!2026"


def _settings(**overrides) -> Settings:
    base = dict(
        environment="test",
        angelone_api_key="dummy-api-key",
        angelone_client_code="DUMMY123",
        angelone_pin="1234",
        angelone_totp_secret="JBSWY3DPEHPK3PXP",
        angelone_rate_limit_per_second=100.0,
    )
    base.update(overrides)
    return Settings(**base)


@pytest.fixture()
def scalper_client(db):
    settings = get_settings().model_copy(update={
        "registration_enabled": True,
        "auth_secret_key": TEST_SECRET,
        "auth_cookie_samesite": "lax",
        "cookie_auth_enabled": True,
        "api_key": "",
        "rate_limit_enabled": False,
        "angelone_api_key": "dummy-api-key",
        "angelone_client_code": "DUMMY123",
        "angelone_pin": "1234",
        "angelone_totp_secret": "JBSWY3DPEHPK3PXP",
        "angelone_enabled": True,
        "angelone_historical_enabled": True,
    })
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as client:
        yield client, settings
    app.dependency_overrides.clear()


def _register(client, email: str) -> dict:
    resp = client.post("/api/auth/register", json={
        "email": email, "display_name": email.split("@")[0], "password": PASSWORD,
    })
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return {"user": body["user"], "headers": {"Authorization": f"Bearer {body['access_token']}"}}


def _candles(n: int = 60, base: float = 100.0) -> list[Candle]:
    start = datetime(2026, 1, 1, 9, 15, tzinfo=timezone.utc)
    out = []
    for i in range(n):
        close = base + i * 0.5 + (i % 5) * 0.2
        out.append(Candle(
            timestamp=start + timedelta(minutes=5 * i),
            open=close - 0.3, high=close + 0.8, low=close - 0.8,
            close=close, volume=1000 + (i % 10) * 100,
        ))
    return out


# ---------------- Query builder validation & evaluation ----------------


def test_query_builder_rejects_unknown_field_and_operator():
    with pytest.raises(ValidationError):
        QueryNode.model_validate({"conditions": [{"field": "DROP TABLE users", "op": "gt", "value": 1}]})
    with pytest.raises(ValidationError):
        QueryNode.model_validate({"conditions": [{"field": "rsi", "op": "exec", "value": 1}]})


def test_query_builder_rejects_bad_between_and_empty_and_depth():
    with pytest.raises(ValidationError):
        QueryNode.model_validate({"conditions": [{"field": "rsi", "op": "between", "value": [50, 40]}]})
    with pytest.raises(ValidationError):
        QueryNode.model_validate({"conditions": []})
    nested = {"conditions": [{"field": "rsi", "op": "gt", "value": 50}]}
    for _ in range(4):
        nested = {"op": "AND", "conditions": [], "groups": [nested]}
    with pytest.raises(ValueError, match="depth"):
        count_conditions(QueryNode.model_validate(nested))


def test_preset_strategies_all_validate():
    assert len(PRESET_STRATEGIES) >= 5
    for preset in PRESET_STRATEGIES:
        q = QueryNode.model_validate(preset["query"])
        assert count_conditions(q) >= 2


def test_and_or_grouped_evaluation():
    values = {"market_cap_cr": 6000.0, "avg_roe_5y": 18.0, "rsi": 68.0, "relative_volume": None}
    node = QueryNode.model_validate({
        "op": "AND",
        "conditions": [{"field": "market_cap_cr", "op": "between", "value": [4000, 12000]}],
        "groups": [
            {"op": "OR", "conditions": [
                {"field": "avg_roe_5y", "op": "gt", "value": 15},
                {"field": "rsi", "op": "lt", "value": 30},
            ]}
        ],
    })
    res = evaluate_node(node, values)
    assert res["passed"] is True
    assert all(r["status"] == "pass" for r in res["results"] if "status" in r)


def test_missing_fundamental_never_passes_filter():
    node = QueryNode.model_validate({"conditions": [{"field": "promoter_holding", "op": "gt", "value": 50}]})
    res = evaluate_node(node, {"ltp": 2500.0})
    assert res["passed"] is False
    detail = res["results"][0]
    assert detail["status"] == "missing"
    assert detail["observed"] is None


def test_stale_market_data_withholds_technical_conditions():
    node = QueryNode.model_validate({"conditions": [{"field": "rsi", "op": "gt", "value": 50}]})
    res = evaluate_node(node, {"rsi": 70.0}, stale=True)
    assert res["passed"] is False
    assert res["results"][0]["status"] == "stale"


def test_pct_change_operator_requires_history():
    node = QueryNode.model_validate({
        "conditions": [{"field": "rsi", "op": "pct_change", "value": 5, "lookback": 3}]
    })
    values = {"rsi": 60.0}
    series = {"rsi": [50.0, 52.0, 55.0, 60.0]}
    assert evaluate_node(node, values, series=series)["passed"] is True
    assert evaluate_node(node, values, series={"rsi": [None, None, None, 60.0]})["passed"] is False


# ---------------- Indicators and candle aggregation ----------------


def test_indicator_calculations_no_lookahead():
    candles = _candles(80)
    closes = [c.close for c in candles]
    assert sma(closes, 5)[4] == pytest.approx(sum(closes[:5]) / 5)
    assert sma(closes, 5)[3] is None
    assert ema(closes, 9)[8] == pytest.approx(sum(closes[:9]) / 9)
    assert ema(closes, 9)[7] is None
    r = rsi(closes, 14)
    assert r[13] is None and r[14] is not None and all(0 <= v <= 100 for v in r if v is not None)
    m = macd(closes)
    assert m["macd"][25] is not None and m["signal"][25] is None
    assert m["histogram"][-1] == pytest.approx(m["macd"][-1] - m["signal"][-1])
    v = vwap(candles)
    assert v[-1] is not None and v[-1] > 0
    a = atr(candles, 14)
    assert a[13] is None and a[14] > 0
    b = bollinger(closes, 20)
    assert b["upper"][-1] > b["middle"][-1] > b["lower"][-1]
    rv = relative_volume([c.volume for c in candles])
    assert rv[-1] is not None and rv[:3] == [None, None, None]


def test_candle_aggregation_5m_to_15m_preserves_ohlc_and_volume():
    candles = _candles(6)
    agg = aggregate_candles(candles, 15)
    assert len(agg) == 2
    assert agg[0].open == candles[0].open
    assert agg[0].high == max(c.high for c in candles[:3])
    assert agg[0].low == min(c.low for c in candles[:3])
    assert agg[0].close == candles[2].close
    assert agg[0].volume == sum(c.volume for c in candles[:3])


def test_compute_indicators_and_latest_snapshot():
    candles = _candles(70)
    series = compute_indicators(candles)
    snap = latest_snapshot(candles, series)
    assert snap["bars"] == 70
    assert snap["rsi"] > 50
    assert snap["vwap"] is not None
    assert snap["relative_volume"] is not None


def test_score_is_explainable_and_withholds_insufficient_data():
    candles = _candles(70)
    snap = latest_snapshot(candles, compute_indicators(candles))
    values = {**snap, "ltp": snap["last_close"], "pct_change": 1.2}
    result = compute_score(values, {"avg_roe_5y": 20.0, "avg_opm_5y": 15.0, "debt_to_equity": 0.3})
    assert 0 <= result["score"] <= 100
    assert len(result["breakdown"]) == 7
    assert result["label"] in (
        "Strong Momentum", "Potential Breakout", "Volume Expansion",
        "Weak Momentum", "Trend Reversal", "Insufficient Data",
    )
    assert compute_score({"ltp": 100.0})["label"] == "Insufficient Data"
    assert compute_score(values, stale=True)["score"] is None


# ---------------- Angel One reliability (auth, rate limit, WS) ----------------


def test_angelone_totp_and_redaction():
    assert len(_totp("JBSWY3DPEHPK3PXP")) == 6
    from app.services.angelone import _redact
    red = _redact({"jwtToken": "abc", "totp": "123456", "ltp": 100})
    assert red["jwtToken"] == "***redacted***" and red["ltp"] == 100


def test_scalper_reauth_on_auth_failure(monkeypatch):
    service = ScalperMarketService.__new__(ScalperMarketService)
    service.settings = _settings()
    calls = {"n": 0}

    class FakeClient:
        _session = None

        async def login(self):
            return AngelOneSession("jwt", "refresh", "feed", "DUMMY123")

    service.client = FakeClient()

    async def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise AngelOneAuthError("Invalid token")
        return {"status": True, "data": [1]}

    assert asyncio.run(service._with_reauth(flaky)) == {"status": True, "data": [1]}
    assert calls["n"] == 2


def test_scalper_candle_rate_limit_returns_stored_bars_labeled_cached(seeded_db):
    inst = seeded_db.scalar(select(Instrument).where(Instrument.ticker == "RELIANCE"))
    seeded_db.add(PriceBar(
        instrument_id=inst.id, interval="5m",
        timestamp=datetime.now(timezone.utc) - timedelta(minutes=10),
        open=100, high=101, low=99, close=100.5, volume=1000,
        currency="INR", source="stored-test", collected_at=datetime.now(timezone.utc),
        validation_status="VALID", is_synthetic=False,
    ))
    seeded_db.commit()
    service = ScalperMarketService(seeded_db, _settings())
    service.resolve_token = AsyncMock(return_value=("NSE", "2885"))
    service.client.get_candles = AsyncMock(side_effect=AngelOneRateLimitError("rate limit"))
    rows, err = asyncio.run(service.fetch_candles(inst, None, "5m"))
    assert rows and rows[0]["stored"] is True
    assert "rate limit" in err.lower()
    snap = asyncio.run(service.build_snapshot(inst, "5m", quote_error=err))
    assert snap["data_status"] in {"cached", "stale"}
    assert snap["error"] is not None


def test_ws_disconnect_reconnect_and_session_invalidation(monkeypatch):
    from app.services.angelone import AngelOneStreamManager

    client = angelone_module.AngelOneClient(_settings())
    client._session = AngelOneSession("jwt", "refresh", "feed", "DUMMY123")
    manager = AngelOneStreamManager(_settings(), client)
    manager.settings = _settings(angelone_ws_reconnect_max_seconds=1)
    attempts = {"n": 0}

    class FakeWS:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def send(self, payload):
            return None

        def __aiter__(self):
            async def gen():
                # First connection rejects with 401; second stays open until cancelled.
                attempts["n"] += 1
                if attempts["n"] == 1:
                    raise RuntimeError("WebSocket Bad Request: 401 Unauthorized")
                manager.connected = True
                await asyncio.sleep(0.05)
                manager._stop.set()
                if False:
                    yield None
            return gen()

    import websockets
    monkeypatch.setattr(websockets, "connect", lambda *a, **kw: FakeWS())
    client.login = AsyncMock(return_value=AngelOneSession("newjwt", "refresh", "feed", "DUMMY123"))
    asyncio.run(manager._run())
    assert attempts["n"] >= 2
    assert client._session is None or client._session.jwt_token == "newjwt"
    assert manager.reconnect_count >= 1


# ---------------- API & user isolation ----------------


def test_config_and_saved_screen_isolation(scalper_client):
    client, _ = scalper_client
    a = _register(client, "scalper-a@example.com")
    b = _register(client, "scalper-b@example.com")
    cfg = client.get("/api/scalper/config", headers=a["headers"])
    assert cfg.status_code == 200
    assert cfg.json()["angelone"]["market_data_only"] is True
    assert "VITE_ANGELONE" not in str(cfg.json())

    q = {"conditions": [{"field": "rsi", "op": "gt", "value": 55}]}
    created = client.post("/api/scalper/screens", json={
        "name": "A private screen", "query": q,
    }, headers=a["headers"])
    assert created.status_code == 201, created.text
    screen_id = created.json()["id"]
    assert client.get("/api/scalper/screens", headers=b["headers"]).json() == []
    assert client.patch(f"/api/scalper/screens/{screen_id}", json={"name": "hijack"}, headers=b["headers"]).status_code == 404
    assert client.delete(f"/api/scalper/screens/{screen_id}", headers=b["headers"]).status_code == 404


def test_watchlist_scalper_flags_and_pin(scalper_client, seeded_db):
    client, _ = scalper_client
    user = _register(client, "scalper-wl@example.com")
    inst = seeded_db.scalar(select(Instrument).where(Instrument.ticker == "RELIANCE"))
    wl = client.post("/api/watchlists", json={"name": "Scalper List", "is_scalper": True}, headers=user["headers"])
    assert wl.status_code == 201, wl.text
    assert wl.json()["is_scalper"] is True
    item = client.post(f"/api/watchlists/{wl.json()['id']}/items", json={
        "instrument_id": inst.id, "pinned": True,
    }, headers=user["headers"])
    assert item.status_code == 201, item.text
    assert item.json()["pinned"] is True
    patched = client.patch(f"/api/watchlists/{wl.json()['id']}/items/{item.json()['id']}", json={"pinned": False}, headers=user["headers"])
    assert patched.status_code == 200 and patched.json()["pinned"] is False


def test_fundamentals_import_and_missing_values(scalper_client, seeded_db):
    client, _ = scalper_client
    user = _register(client, "scalper-fund@example.com")
    # Operator dataset import is an administrative action; the access token
    # embeds the role, so promote then re-authenticate.
    from app.models.user import User
    admin = seeded_db.get(User, user["user"]["id"])
    admin.role = "ADMIN"
    seeded_db.commit()
    login = client.post("/api/auth/login", json={
        "email": "scalper-fund@example.com", "password": PASSWORD,
    })
    assert login.status_code == 200, login.text
    admin_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    csv_text = (
        "ticker,exchange,market_cap_cr,avg_roe_5y,promoter_holding\n"
        "RELIANCE,NSE,950000,18.5,\n"
        "TCS,NSE,,20.1,70\n"
        "UNKNOWNTICKER,NSE,1000,10,50\n"
    )
    resp = client.post("/api/scalper/fundamentals/import", json={
        "csv": csv_text, "source": "operator-dataset",
        "source_url": "https://example.com/dataset",
        "last_updated_at": "2026-01-01T00:00:00Z",
    }, headers=admin_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["inserted"] == 2
    assert resp.json()["skipped_count"] == 1
    rows = client.get("/api/scalper/fundamentals", headers=admin_headers).json()
    reliance = next(r for r in rows if r["ticker"] == "RELIANCE")
    assert reliance["promoter_holding"] is None  # NULL, never 0 or passing
    assert reliance["source"] == "operator-dataset"


def test_alerts_deduplication_cooldown_and_telegram_queue(scalper_client, seeded_db):
    client, settings = scalper_client
    user = _register(client, "scalper-alert@example.com")
    inst = seeded_db.scalar(select(Instrument).where(Instrument.ticker == "RELIANCE"))
    rule = client.post("/api/scalper/alerts", json={
        "name": "Price above 2900", "kind": "price_above",
        "instrument_id": inst.id, "params": {"value": 2900},
        "severity": "WARNING", "cooldown_minutes": 60,
    }, headers=user["headers"])
    assert rule.status_code == 201, rule.text
    snap = {
        "instrument_id": inst.id, "ticker": "RELIANCE", "exchange": "NSE",
        "stale": False, "data_status": "live",
        "observed_at": "2026-01-01T10:00:00+00:00",
        "values": {"ltp": 2950.0, "rsi": 60.0},
    }
    db = seeded_db
    first = alerts_module.process_alerts(db, settings, [snap], user_id=user["user"]["id"])
    second = alerts_module.process_alerts(db, settings, [snap], user_id=user["user"]["id"])
    assert len(first) == 1
    assert second == []
    assert "RELIANCE" in first[0]["message"] and "NSE" in first[0]["message"]
    assert "2900" in first[0]["message"] and "2026-01-01T10:00:00" in first[0]["message"]
    events = list(db.scalars(select(ScalperAlertEvent)).all())
    assert len(events) == 1
    row = db.get(ScalperAlert, rule.json()["id"])
    assert row.trigger_count == 1


def test_stale_alert_never_fires(scalper_client, seeded_db):
    client, settings = scalper_client
    user = _register(client, "scalper-stale@example.com")
    inst = seeded_db.scalar(select(Instrument).where(Instrument.ticker == "TCS"))
    assert client.post("/api/scalper/alerts", json={
        "name": "RSI > 50", "kind": "rsi_above",
        "instrument_id": inst.id, "params": {"value": 50},
    }, headers=user["headers"]).status_code == 201
    snap = {"instrument_id": inst.id, "ticker": "TCS", "exchange": "NSE",
            "stale": True, "data_status": "stale", "values": {"rsi": 80.0}}
    assert alerts_module.process_alerts(seeded_db, settings, [snap], user_id=user["user"]["id"]) == []


def test_scalper_alert_sweep_registered_and_skips_unconfigured():
    from app.workers.scheduler import JOB_HANDLERS, JOB_INTERVALS, scalper_alert_sweep_job
    assert "scalper_alert_sweep" in JOB_HANDLERS
    assert "scalper_alert_sweep" in JOB_INTERVALS
    unconfigured = _settings(
        angelone_api_key="", angelone_client_code="", angelone_pin="", angelone_totp_secret="",
    )
    result = asyncio.run(scalper_alert_sweep_job(unconfigured))
    assert result["skipped"] is True and result["triggered"] == 0


def test_overview_and_stock_detail_survive_without_provider(scalper_client, seeded_db):
    client, settings = scalper_client
    unconfigured = settings.model_copy(update={"angelone_api_key": ""})
    app.dependency_overrides[get_settings] = lambda: unconfigured
    user = _register(client, "scalper-overview@example.com")
    headers = user["headers"]

    overview = client.get("/api/scalper/overview", headers=headers)
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["market_status"]["timezone"] == "Asia/Kolkata"
    assert "breadth" in body and body["breadth"]["evaluated"] == 0
    assert body["disclaimer"]

    inst = seeded_db.scalar(select(Instrument).where(Instrument.ticker == "RELIANCE"))
    detail = client.get(f"/api/scalper/stock/{inst.id}?timeframe=5m", headers=headers)
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["score"]["label"] == "Insufficient Data"
    assert payload["data_status"] == "unavailable"
    assert payload["candles"] == []
    assert "breakdown" in payload["score"]


def test_screen_endpoint_reports_unavailable_when_not_configured(scalper_client, seeded_db):
    client, settings = scalper_client
    unconfigured = settings.model_copy(update={"angelone_api_key": ""})
    app.dependency_overrides[get_settings] = lambda: unconfigured
    user = _register(client, "scalper-noconfig@example.com")
    resp = client.post("/api/scalper/screen", json={
        "query": {"conditions": [{"field": "rsi", "op": "gt", "value": 50}]},
        "max_instruments": 2,
    }, headers=user["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["matched_count"] == 0
    assert all(r["data_status"] == "unavailable" for r in body["all_items"])
    assert all(r["values"].get("rsi") is None for r in body["all_items"])
