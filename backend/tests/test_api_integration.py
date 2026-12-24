"""API integration tests against a seeded, demo-mode database."""

from __future__ import annotations

from sqlalchemy import select

from app.models.events import NewsEvent
from app.models.market import Instrument


def test_events_and_overview(demo_db, client):
    feed = client.get("/api/events?limit=5")
    assert feed.status_code == 200
    body = feed.json()
    assert body["total"] >= 5
    assert body["data_mode"] == "demo"
    assert body["items"]

    event_id = body["items"][0]["id"]
    detail = client.get(f"/api/events/{event_id}")
    assert detail.status_code == 200
    assert detail.json()["predictions"]

    overview = client.get("/api/overview")
    assert overview.status_code == 200
    data = overview.json()
    assert data["data_mode"] in {"demo", "mixed"}
    assert data["colab"]["connected"] is False
    assert data["counts"]["events_24h"] >= 0


def test_event_intelligence_filters_and_provenance(demo_db, client):
    from app.models.events import EventEntity
    from app.models.market import Exchange, Instrument

    event = demo_db.scalar(select(NewsEvent).where(NewsEvent.is_synthetic.is_(True)))
    entity = demo_db.scalar(select(EventEntity).where(EventEntity.event_id == event.id))
    instrument = demo_db.get(Instrument, entity.instrument_id)
    exchange = demo_db.get(Exchange, instrument.exchange_id)

    detail = client.get(f"/api/events/{event.id}").json()
    assert detail["verification_status"] == "demo"
    assert detail["provenance"]["raw_document_id"] == event.raw_document_id
    assert detail["provenance"]["event_content_hash"] == event.content_hash
    assert "provider_payload" not in detail["provenance"]

    by_instrument = client.get(f"/api/events?instrument_id={instrument.id}&verification_status=demo").json()
    assert event.id in {row["id"] for row in by_instrument["items"]}
    filters = f"market={exchange.code}&verification_status=demo"
    if instrument.sector:
        filters += f"&sector={instrument.sector}"
    by_market = client.get(f"/api/events?{filters}").json()
    assert event.id in {row["id"] for row in by_market["items"]}
    assert client.get("/api/events?from_date=2035-01-02&to_date=2035-01-01").status_code == 422


def test_accuracy_excludes_synthetic(demo_db, client):
    response = client.get("/api/accuracy/summary")
    assert response.status_code == 200
    body = response.json()
    assert body["evaluated_total"] == 0  # only synthetic outcomes exist
    assert body["data_mode"] == "demo"
    assert any(row["synthetic_evaluated"] > 0 for row in body["models"])
    assert "profitability" in body["disclaimer"].lower()


def test_predictions_page(demo_db, client):
    response = client.get("/api/predictions?limit=5")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] >= 5
    assert len(body["items"]) <= 5
    assert all(0 <= p["p_bullish"] <= 1 for p in body["items"])


def test_stock_intelligence(demo_db, client):
    instrument = demo_db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))
    response = client.get(f"/api/instruments/{instrument.id}/intelligence")
    assert response.status_code == 200
    body = response.json()
    assert body["instrument"]["ticker"] == "AAPL"
    assert body["latest_price"] is not None
    assert body["data_mode"] == "demo"


def test_watchlist_crud(demo_db, client):
    instrument = demo_db.scalar(select(Instrument).where(Instrument.ticker == "MSFT"))
    created = client.post("/api/watchlists", json={"name": "Tech", "description": "test"})
    assert created.status_code == 201
    watchlist_id = created.json()["id"]

    item = client.post(f"/api/watchlists/{watchlist_id}/items", json={"instrument_id": instrument.id})
    assert item.status_code == 201
    assert item.json()["ticker"] == "MSFT"

    duplicate = client.post(f"/api/watchlists/{watchlist_id}/items", json={"instrument_id": instrument.id})
    assert duplicate.status_code == 409

    listing = client.get("/api/watchlists")
    assert listing.status_code == 200
    names = [row["name"] for row in listing.json()]
    assert "Core watchlist" in names and "Tech" in names
    tech = next(row for row in listing.json() if row["id"] == watchlist_id)
    enriched = tech["items"][0]
    assert enriched["exchange"] is not None
    assert "price_is_stale" in enriched
    assert isinstance(enriched["recent_events"], list)
    assert isinstance(enriched["recent_predictions"], list)

    removed = client.delete(f"/api/watchlists/{watchlist_id}/items/{item.json()['id']}")
    assert removed.status_code == 204
    deleted = client.delete(f"/api/watchlists/{watchlist_id}")
    assert deleted.status_code == 204


def test_notification_preferences(demo_db, client):
    current = client.get("/api/notifications/preferences")
    assert current.status_code == 200
    payload = {**current.json(), "min_priority": "CRITICAL", "push_enabled": False}
    updated = client.put("/api/notifications/preferences", json=payload)
    assert updated.status_code == 200
    assert updated.json()["min_priority"] == "CRITICAL"


def test_notification_preferences_devices_and_read_state(demo_db, client):
    from app.db.base import utcnow
    from app.models.user import Notification, User

    prefs = client.get("/api/notifications/preferences").json()
    assert "notify_on_watchlist_events" in prefs
    assert prefs["notify_demo_events"] is False
    public = client.get("/api/settings/public").json()
    assert public["push_status"] == "PUSH_NOT_CONFIGURED"

    registered = client.post("/api/settings/push-tokens", json={
        "token": "test-device-token-0123456789", "platform": "web", "device_label": "test browser",
    })
    assert registered.status_code == 200
    device_id = registered.json()["device_id"]
    devices = client.get("/api/settings/push-devices").json()
    assert len(devices) == 1 and devices[0]["id"] == device_id
    assert "token" not in devices[0]

    user = demo_db.scalar(select(User).where(User.email == "owner@marketpulse.local"))
    notification = Notification(
        user_id=user.id, title="Test event", body="Stored fixture", priority="LOW",
        channel="dashboard", status="sent", dedup_key=f"{user.id}:test:read-state",
        sent_at=utcnow(),
    )
    demo_db.add(notification)
    demo_db.commit()
    unread = client.get("/api/notifications?unread_only=true").json()
    assert notification.id in {row["id"] for row in unread["items"]}
    assert client.post(f"/api/notifications/{notification.id}/read").status_code == 200
    unread_after = client.get("/api/notifications?unread_only=true").json()
    assert notification.id not in {row["id"] for row in unread_after["items"]}
    revoked = client.delete(f"/api/settings/push-devices/{device_id}")
    assert revoked.status_code == 200 and revoked.json()["removed"] is True


def test_backtest_refuses_synthetic_only_history(demo_db, client):
    response = client.post("/api/backtests", json={"horizon_days": 3, "min_events": 3})
    assert response.status_code == 422
    assert "evaluated prediction" in response.json()["detail"].lower()
    runs = client.get("/api/backtests")
    assert runs.status_code == 200 and runs.json() == []


def test_adapters_and_source_catalog(demo_db, client):
    adapters = client.get("/api/ml/adapters")
    assert adapters.status_code == 200
    keys = {a["key"]: a for a in adapters.json()["adapters"]}
    assert keys["baseline"]["available"] is True
    assert keys["finbert"]["available"] is False
    assert keys["finbert"]["availability_reason"]

    catalog = client.get("/api/sources/catalog")
    assert catalog.status_code == 200
    assert "provider_flags" in catalog.json()

    health = client.get("/api/sources/health")
    assert health.status_code == 200
    assert health.json()["sources"]


def test_event_predict_endpoint_is_idempotent(demo_db, client):
    event = demo_db.scalar(select(NewsEvent).where(NewsEvent.is_synthetic.is_(True)))
    first = client.post(f"/api/events/{event.id}/predict", json={"horizon_days": 1})
    assert first.status_code == 200
    # Baseline may already exist for horizon 3, but horizon 1 is new per event/entity.
    second = client.post(f"/api/events/{event.id}/predict", json={"horizon_days": 1})
    assert second.status_code == 200
    assert second.json()["created"] == []  # immutable: never re-created
    assert second.json()["skipped"]
