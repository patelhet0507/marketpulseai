"""Market Signals: simple label engine, universe/constituent integrity and API isolation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.main import app
from app.models.market import Instrument
from app.models.user import User
from app.services.signals import classify_signal, signal_history
from app.services.scalper.indicators import Candle, compute_indicators

TEST_SECRET = "signals-unit-test-secret-not-for-production-0123456789"
PASSWORD = "Str0ng-Passphrase!2026"


@pytest.fixture()
def signals_client(db):
    settings = get_settings().model_copy(update={
        "registration_enabled": True,
        "auth_secret_key": TEST_SECRET,
        "auth_cookie_samesite": "lax",
        "cookie_auth_enabled": True,
        "api_key": "",
        "rate_limit_enabled": False,
        "angelone_api_key": "",
        "angelone_enabled": False,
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


def _promote_admin(client, db, user_id: str, email: str) -> dict:
    row = db.get(User, user_id)
    row.role = "ADMIN"
    db.commit()
    login = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _bullish_values() -> dict:
    return {
        "ltp": 105.0, "last_close": 104.0, "vwap": 103.5,
        "ema9": 104.2, "ema21": 103.1, "ema20": 103.0, "ema50": 101.0,
        "rsi": 64.0, "pct_change": 1.8, "relative_volume": 2.1,
        "range_position_pct": 82.0, "atr_pct": 1.4,
        "prev_day_high": 108.0, "prev_day_low": 98.0,
    }


# ---------------- Engine rules ----------------


def test_bullish_requires_multiple_confirmations():
    # One positive indicator alone must NOT produce Bullish.
    single = classify_signal({"ltp": 100.0, "rsi": 70.0})
    assert single["label"] in {"Neutral", "Unavailable"}
    assert single["label"] != "Bullish"

    result = classify_signal(_bullish_values())
    assert result["label"] in {"Bullish", "Strong Momentum"}
    assert result["tone"] in {"bull"}
    assert result["confidence"] in {"Low", "Medium", "High"}
    assert len(result["reasons"]) >= 2
    assert all("text" in r for r in result["reasons"])


def test_bearish_when_confirmations_align_down():
    values = {
        "ltp": 95.0, "vwap": 96.5, "ema9": 95.4, "ema21": 96.8,
        "ema20": 96.9, "ema50": 99.0, "rsi": 34.0, "pct_change": -1.9,
        "relative_volume": 1.8, "range_position_pct": 15.0, "atr_pct": 1.6,
        "prev_day_high": 101.0, "prev_day_low": 96.0,
    }
    result = classify_signal(values)
    assert result["label"] in {"Bearish", "Breakdown Watch", "Strong Momentum"}
    assert result["tone"] in {"bear"}


def test_missing_and_stale_data_withhold_signal():
    assert classify_signal({})["label"] == "Unavailable"
    stale = classify_signal(_bullish_values(), stale=True)
    assert stale["label"] == "Unavailable"
    unavailable = classify_signal(_bullish_values(), data_status="unavailable")
    assert unavailable["label"] == "Unavailable"


def test_strong_momentum_requires_volume_and_rsi():
    values = _bullish_values()
    values.update({"pct_change": 2.6, "rsi": 66.0, "relative_volume": 1.6})
    assert classify_signal(values)["label"] == "Strong Momentum"
    # Big % move without volume/RSI confirmation is not Strong Momentum.
    weak = _bullish_values()
    weak.update({"pct_change": 2.6, "rsi": 50.0, "relative_volume": 0.7})
    assert classify_signal(weak)["label"] != "Strong Momentum"


def test_breakout_and_breakdown_watch():
    up = _bullish_values()
    up.update({"ltp": 104.4, "prev_day_high": 104.5, "pct_change": 0.5})
    assert classify_signal(up)["label"] == "Breakout Watch"
    down = {
        "ltp": 99.6, "vwap": 100.4, "ema9": 100.0, "ema21": 100.6,
        "rsi": 44.0, "pct_change": -0.4, "relative_volume": 1.1,
        "prev_day_high": 103.0, "prev_day_low": 99.5, "range_position_pct": 20.0,
    }
    assert classify_signal(down)["label"] == "Breakdown Watch"


def test_high_volatility_and_sideways_tags():
    volatile = _bullish_values()
    volatile["atr_pct"] = 3.4
    result = classify_signal(volatile)
    assert "High Volatility" in result["tags"]

    sideways = {
        "ltp": 100.0, "vwap": 100.02, "ema9": 100.01, "ema21": 100.0,
        "rsi": 50.0, "pct_change": 0.1, "relative_volume": 0.9,
        "atr_pct": 0.5, "range_position_pct": 50.0,
        "prev_day_high": 101.0, "prev_day_low": 99.0,
    }
    assert classify_signal(sideways)["label"] == "Sideways"


def test_signal_history_is_causal():
    start = datetime(2026, 1, 1, 9, 15, tzinfo=timezone.utc)
    candles = []
    for i in range(40):
        close = 100 + i * 0.3
        candles.append(Candle(
            timestamp=start + timedelta(minutes=5 * i),
            open=close - 0.1, high=close + 0.4, low=close - 0.4,
            close=close, volume=1000 + i * 10,
        ))
    series = compute_indicators(candles)
    history = signal_history(candles, series, lookback=8)
    assert len(history) == 8
    assert all(h["label"] in {
        "Bullish", "Bearish", "Neutral", "Strong Momentum", "High Volatility",
        "Sideways", "Breakout Watch", "Breakdown Watch", "Unavailable",
    } for h in history)
    # Timestamps strictly increasing and never beyond the last candle.
    stamps = [h["timestamp"] for h in history]
    assert stamps == sorted(stamps)
    assert stamps[-1] == candles[-1].timestamp.isoformat()


# ---------------- API ----------------


def test_config_exposes_labels_universes_and_guide(signals_client):
    client, _ = signals_client
    user = _register(client, "signals-cfg@example.com")
    resp = client.get("/api/signals/config", headers=user["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["labels"]) == 9
    assert len(body["indicator_guide"]) >= 5
    keys = {u["key"] for u in body["universes"]}
    assert {"nifty50", "sensex", "banknifty", "bse500"} <= keys
    assert "research-only" in body["disclaimer"].lower()


def test_feed_unavailable_without_provider_never_fabricates(signals_client, seeded_db):
    client, _ = signals_client
    user = _register(client, "signals-feed@example.com")
    resp = client.post("/api/signals/feed", json={
        "exchange": "NSE", "universe": "all", "scan_limit": 5, "limit": 5,
    }, headers=user["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["universe_size"] >= 10
    assert body["scanned"] <= 5
    assert all(item["label"] == "Unavailable" for item in body["items"])
    assert all(item["ltp"] is None for item in body["items"])
    assert body["disclaimer"]


def test_overview_returns_sample_breadth(signals_client, seeded_db):
    client, _ = signals_client
    user = _register(client, "signals-overview@example.com")
    resp = client.get("/api/signals/overview?exchange=NSE&sample=5", headers=user["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["sample_size"] == 5
    assert set(body["breadth"]) >= {"bullish", "bearish", "neutral", "unavailable", "by_label"}
    assert "sample" in body["note"].lower()


def test_index_universe_requires_imported_dataset(signals_client, seeded_db):
    client, _ = signals_client
    user = _register(client, "signals-idx@example.com")
    resp = client.post("/api/signals/feed", json={
        "exchange": "NSE", "universe": "nifty50",
    }, headers=user["headers"])
    assert resp.status_code == 409
    assert "constituent" in resp.json()["detail"].lower()


def test_constituent_import_creates_universe_and_instruments(signals_client, seeded_db):
    client, _settings = signals_client
    db = seeded_db
    user = _register(client, "signals-const@example.com")
    headers = _promote_admin(client, db, user["user"]["id"], "signals-const@example.com")

    csv_text = (
        "index_code,exchange,symbol,company_name\n"
        "NIFTY50,NSE,RELIANCE,Reliance Industries\n"
        "NIFTY50,NSE,TCS,Tata Consultancy\n"
        "NIFTY50,NSE,NEWCO,New Constituent Ltd\n"
        "SENSEX,BSE,500325,RELIANCE BSE\n"
    )
    resp = client.post("/api/signals/constituents/import", json={
        "csv": csv_text,
        "dataset_source": "test-nse-official-list",
        "dataset_date": "2026-01-01",
        "dataset_url": "https://example.com/constituents",
    }, headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["inserted"] == 4
    assert body["instruments_created"] >= 1

    status = client.get("/api/signals/constituents/status", headers=headers).json()
    codes = {row["index_code"]: row for row in status}
    assert codes["NIFTY50"]["count"] == 3
    assert codes["SENSEX"]["dataset_date"] == "2026-01-01"

    # Non-admin cannot import.
    normal = _register(client, "signals-const-user@example.com")
    forbidden = client.post("/api/signals/constituents/import", json={
        "csv": csv_text, "dataset_source": "x", "dataset_date": "2026-01-01",
    }, headers=normal["headers"])
    assert forbidden.status_code == 403

    # The imported universe now resolves (provider unconfigured -> unavailable cards, not 409).
    # Use the post-promotion token: the role claim changed in the original.
    feed = client.post("/api/signals/feed", json={
        "exchange": "NSE", "universe": "nifty50", "scan_limit": 10,
    }, headers=headers)
    assert feed.status_code == 200, feed.text
    assert feed.json()["universe_size"] == 3
    assert feed.json()["universe_meta"]["dataset"]["source"] == "test-nse-official-list"


def test_watchlist_universe_is_user_isolated(signals_client, seeded_db):
    client, _ = signals_client
    owner = _register(client, "signals-wl-a@example.com")
    other = _register(client, "signals-wl-b@example.com")
    inst = seeded_db.scalar(select(Instrument).where(Instrument.ticker == "RELIANCE"))
    wl = client.post("/api/watchlists", json={"name": "A Signals List"}, headers=owner["headers"])
    assert wl.status_code == 201, wl.text
    wl_id = wl.json()["id"]
    item = client.post(f"/api/watchlists/{wl_id}/items", json={"instrument_id": inst.id}, headers=owner["headers"])
    assert item.status_code == 201, item.text

    # Owner can scan it.
    ok = client.post("/api/signals/feed", json={
        "universe": "watchlist", "watchlist_id": wl_id, "scan_limit": 5,
    }, headers=owner["headers"])
    assert ok.status_code == 200, ok.text
    assert ok.json()["universe_size"] == 1

    # Another user cannot use A's watchlist.
    denied = client.post("/api/signals/feed", json={
        "universe": "watchlist", "watchlist_id": wl_id,
    }, headers=other["headers"])
    assert denied.status_code == 404


def test_signal_stock_detail_returns_unavailable_signal_without_provider(signals_client, seeded_db):
    client, _ = signals_client
    user = _register(client, "signals-detail@example.com")
    inst = seeded_db.scalar(select(Instrument).where(Instrument.ticker == "TCS"))
    resp = client.get(f"/api/signals/stock/{inst.id}?timeframe=15m", headers=user["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["signal"]["label"] == "Unavailable"
    assert body["signal_history"] == []
    assert body["timeframe"] == "15m"
    assert len(body["indicator_guide"]) >= 5


def test_feed_filters_price_sector_and_market_cap():
    from app.api.routes.signals import _apply_feed_filters
    from app.schemas.signals import SignalFeedRequest

    cards = [
        {"ltp": 100.0, "sector": "Financials", "market_cap_cr": 5000.0},
        {"ltp": 250.0, "sector": "Information Technology", "market_cap_cr": 50000.0},
        {"ltp": None, "sector": "IT", "market_cap_cr": None},
    ]
    by_price = _apply_feed_filters(cards, SignalFeedRequest(price_min=150, price_max=300))
    assert [c["ltp"] for c in by_price] == [250.0]

    by_sector = _apply_feed_filters(cards, SignalFeedRequest(sector="financial"))
    assert len(by_sector) == 1 and by_sector[0]["ltp"] == 100.0

    by_cap = _apply_feed_filters(cards, SignalFeedRequest(min_market_cap_cr=10000))
    assert len(by_cap) == 1 and by_cap[0]["ltp"] == 250.0

    # Missing values never pass a numeric filter.
    assert _apply_feed_filters(cards, SignalFeedRequest(price_min=0)) == cards[:2]


def test_selected_universe_requires_ids(signals_client):
    client, _ = signals_client
    user = _register(client, "signals-sel@example.com")
    resp = client.post("/api/signals/feed", json={"universe": "selected"}, headers=user["headers"])
    assert resp.status_code == 400


def test_feed_missing_authentication(signals_client, seeded_db):
    """No auth headers at all → 401 in auth-required environments."""
    client, _ = signals_client
    resp = client.post("/api/signals/feed", json={
        "exchange": "NSE", "universe": "all", "scan_limit": 5, "limit": 5,
    })
    assert resp.status_code == 401, resp.text


def test_feed_expired_session(signals_client, seeded_db):
    """Expired/invalid JWT → 401."""
    client, _ = signals_client
    resp = client.post("/api/signals/feed", json={
        "exchange": "NSE", "universe": "all", "scan_limit": 5, "limit": 5,
    }, headers={"Authorization": "Bearer expired.invalid.token"})
    assert resp.status_code == 401, resp.text


def test_feed_invalid_csrf_token(signals_client, seeded_db):
    """Cookie auth with missing CSRF token → 403.

    The frontend sends X-CSRF-Token derived from the mp_csrf cookie.
    Cookie-authenticated POST requests without that header are rejected
    with 403 CSRF validation failed.
    """
    client, _ = signals_client
    # Register + login to establish a session (TestClient stores cookies)
    _register(client, "signals-csrf@example.com")
    login = client.post("/api/auth/login", json={
        "email": "signals-csrf@example.com", "password": PASSWORD,
    })
    assert login.status_code == 200, login.text
    # POST with NO X-CSRF-Token header (cookies sent by TestClient, but no CSRF header)
    resp = client.post("/api/signals/feed", json={
        "exchange": "NSE", "universe": "all", "scan_limit": 5, "limit": 5,
    })  # No Authorization header, no X-CSRF-Token header
    assert resp.status_code == 403, resp.text
    body = resp.json()
    assert "csrf" in body.get("detail", "").lower() or body.get("error", {}).get("code") == "FORBIDDEN"


def test_feed_limited_api_key_can_access_feed(signals_client, seeded_db):
    """Personal API key with limited scope ("read" only) CAN access feed POST.

    After the fix, /signals/* POST endpoints no longer require
    watchlists:manage (a write permission) for a read-only operation.
    Any authenticated principal can access the feed. This is the fix for
    the production 403: a personal API key scoped to ["read"] no longer
    gets 403 on POST /api/signals/feed.
    """
    client, _ = signals_client
    user = _register(client, "signals-limited@example.com")

    # Create a personal API key with only "read" scope
    key_resp = client.post("/api/auth/api-keys", json={
        "name": "limited-key",
        "scopes": ["read"],
        "expires_in_days": 90,
    }, headers=user["headers"])
    assert key_resp.status_code == 201, key_resp.text
    key_data = key_resp.json()
    api_key = key_data["token"]

    # Use the limited key to access feed → 200 (fix: no longer requires watchlists:manage)
    resp = client.post("/api/signals/feed", json={
        "exchange": "NSE", "universe": "all", "scan_limit": 5, "limit": 5,
    }, headers={"X-API-Key": api_key})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "items" in body
    assert "disclaimer" in body


def test_feed_authenticated_user_succeeds(signals_client, seeded_db):
    """Valid authenticated request → 200 (regression guard for the fix)."""
    client, _ = signals_client
    user = _register(client, "signals-ok@example.com")
    resp = client.post("/api/signals/feed", json={
        "exchange": "NSE", "universe": "all", "scan_limit": 5, "limit": 5,
    }, headers=user["headers"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "items" in body
    assert "disclaimer" in body
