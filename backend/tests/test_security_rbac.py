"""RBAC enforcement, privilege-escalation and cross-user isolation tests."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.rbac import Permission, Role, ROLE_PERMISSIONS
from app.core.tokens import ACCESS_TYPE, create_token, hash_token
from app.db.base import new_uuid, utcnow
from app.db.session import SessionLocal
from app.main import app
from app.models.events import NewsEvent
from app.models.user import AuditLog, Notification, RefreshToken, User, Watchlist
from app.services.auth import ensure_bootstrap_owner

TEST_SECRET = "rbac-test-secret-0123456789abcdefghijklmnop"
PASSWORD = "Str0ng-Passphrase!2026"


@pytest.fixture()
def sec_client(db):
    settings = get_settings().model_copy(update={
        "registration_enabled": True,
        "auth_secret_key": TEST_SECRET,
        "cookie_auth_enabled": True,
        "api_key": "",
        "rate_limit_enabled": False,
    })
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as c:
        yield c, settings
    app.dependency_overrides.clear()


def owner_headers(settings) -> dict[str, str]:
    with SessionLocal() as session:
        owner = ensure_bootstrap_owner(session)
        sid = new_uuid()
        session.add(RefreshToken(
            id=sid, user_id=owner.id, family_id=sid,
            token_hash=hash_token(f"owner-test-refresh-{sid}"),
            expires_at=utcnow() + timedelta(hours=1),
        ))
        session.commit()
        token, _, _ = create_token(
            settings=settings, subject=owner.id, session_id=sid,
            token_type=ACCESS_TYPE, ttl_seconds=600,
            role=owner.role, token_version=owner.token_version,
        )
        return {"Authorization": f"Bearer {token}"}


def create_user(client, admin_hdr, email: str, role: str):
    resp = client.post("/api/auth/users", json={
        "email": email, "display_name": email.split("@")[0], "password": PASSWORD, "role": role
    }, headers=admin_hdr)
    assert resp.status_code == 201, resp.text
    return resp.json()


def login_headers(client, email: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return {
        "Authorization": f"Bearer {resp.json()['access_token']}",
        "X-CSRF-Token": resp.json()["csrf_token"],
    }


def test_role_permission_matrix_is_explicit():
    assert Permission.USERS_MANAGE in ROLE_PERMISSIONS[Role.OWNER]
    assert Permission.USERS_MANAGE in ROLE_PERMISSIONS[Role.ADMIN]
    assert Permission.USERS_MANAGE not in ROLE_PERMISSIONS[Role.RESEARCHER]
    assert Permission.USERS_MANAGE not in ROLE_PERMISSIONS[Role.VIEWER]
    assert Permission.PREDICTIONS_CREATE in ROLE_PERMISSIONS[Role.RESEARCHER]
    assert Permission.EXPERIMENTS_MANAGE in ROLE_PERMISSIONS[Role.RESEARCHER]
    assert Permission.SOURCES_MANAGE not in ROLE_PERMISSIONS[Role.RESEARCHER]
    assert Permission.AUDIT_READ not in ROLE_PERMISSIONS[Role.VIEWER]
    assert Permission.AUDIT_READ not in ROLE_PERMISSIONS[Role.RESEARCHER]
    assert Permission.WATCHLISTS_MANAGE in ROLE_PERMISSIONS[Role.VIEWER]


def test_event_detail_requires_authentication(sec_client, demo_db):
    client, settings = sec_client
    event = demo_db.scalar(select(NewsEvent))
    assert client.get(f"/api/events/{event.id}").status_code == 401
    assert client.get(f"/api/events/{event.id}", headers=owner_headers(settings)).status_code == 200


def test_backend_enforces_roles_and_no_privilege_escalation(sec_client, seeded_db):
    client, settings = sec_client
    admin_hdr = owner_headers(settings)
    viewer = create_user(client, admin_hdr, "viewer@example.com", "VIEWER")
    researcher = create_user(client, admin_hdr, "research@example.com", "RESEARCHER")
    admin = create_user(client, admin_hdr, "admin@example.com", "ADMIN")
    v_hdr = login_headers(client, "viewer@example.com")
    r_hdr = login_headers(client, "research@example.com")
    a_hdr = login_headers(client, "admin@example.com")

    # Viewer: read shared dashboard, manage own watchlist; no admin/research writes.
    assert client.get("/api/overview").status_code == 200
    assert client.post("/api/watchlists", json={"name": "Mine"}, headers=v_hdr).status_code == 201
    assert client.get("/api/audit", headers=v_hdr).status_code == 403
    with SessionLocal() as session:
        denied = session.scalars(
            select(AuditLog).where(AuditLog.action == "auth.permission_denied", AuditLog.outcome == "DENIED")
        ).all()
        assert denied and any(row.correlation_id for row in denied)
        assert all("password" not in str(row.detail).lower() for row in denied)
    assert client.get("/api/auth/users", headers=v_hdr).status_code == 403
    assert client.patch(f"/api/auth/users/{viewer['id']}", json={"role": "OWNER"}, headers=v_hdr).status_code == 403
    from app.models.sources import Source
    source = seeded_db.scalar(select(Source))
    assert client.post(f"/api/sources/{source.id}/run", headers=v_hdr).status_code == 403

    # Researcher: can manage research, cannot manage users/sources/audit.
    assert client.post("/api/watchlists", json={"name": "Research"}, headers=r_hdr).status_code == 201
    assert client.get("/api/audit", headers=r_hdr).status_code == 403
    assert client.get("/api/auth/users", headers=r_hdr).status_code == 403
    assert client.post(f"/api/sources/{source.id}/run", headers=r_hdr).status_code == 403
    assert client.post("/api/backtests", json={"horizon_days": 3}, headers=r_hdr).status_code != 403

    # Admin: user + source management, but cannot grant OWNER or modify OWNER.
    assert client.get("/api/audit", headers=a_hdr).status_code == 200
    assert client.get("/api/auth/users", headers=a_hdr).status_code == 200
    assert client.post("/api/auth/users", json={
        "email": "owner2@example.com", "display_name": "O2", "password": PASSWORD, "role": "OWNER"
    }, headers=a_hdr).status_code == 403
    with SessionLocal() as session:
        owner = ensure_bootstrap_owner(session)
        owner_id = owner.id
    assert client.patch(f"/api/auth/users/{owner_id}", json={"is_active": False}, headers=a_hdr).status_code == 403
    assert client.patch(f"/api/auth/users/{admin['id']}", json={"role": "OWNER"}, headers=a_hdr).status_code == 403
    assert client.patch(f"/api/auth/users/{admin['id']}", json={"is_active": False}, headers=a_hdr).status_code == 400

    # VIEWERs may create their own API keys, but a key's effective
    # permissions are capped at its owner's role (an 'admin'-scoped viewer
    # key still cannot administer users or read the audit log).
    viewer_key = client.post("/api/auth/api-keys", json={"name": "viewer-key", "scopes": ["admin"]}, headers=v_hdr)
    assert viewer_key.status_code == 201, viewer_key.text
    v_key_hdr = {"X-API-Key": viewer_key.json()["token"]}
    assert client.get("/api/overview", headers=v_key_hdr).status_code == 200
    assert client.get("/api/audit", headers=v_key_hdr).status_code == 403
    assert client.get("/api/auth/users", headers=v_key_hdr).status_code == 403
    key = client.post("/api/auth/api-keys", json={"name": "research-key", "scopes": ["admin"]}, headers=r_hdr)
    assert key.status_code == 201, key.text
    key_hdr = {"X-API-Key": key.json()["token"]}
    assert client.get("/api/overview", headers=key_hdr).status_code == 200
    assert client.get("/api/audit", headers=key_hdr).status_code == 403


def test_watchlist_notification_settings_and_saved_research_isolation(sec_client, seeded_db):
    client, settings = sec_client
    admin_hdr = owner_headers(settings)
    create_user(client, admin_hdr, "alice@example.com", "VIEWER")
    create_user(client, admin_hdr, "bob@example.com", "VIEWER")
    alice = login_headers(client, "alice@example.com")
    bob = login_headers(client, "bob@example.com")

    created = client.post("/api/watchlists", json={"name": "Alice private"}, headers=alice)
    assert created.status_code == 201, created.text
    wl_id = created.json()["id"]
    assert client.get("/api/watchlists", headers=bob).json() == []
    assert client.patch(f"/api/watchlists/{wl_id}", json={"name": "Hijack"}, headers=bob).status_code == 404
    assert client.delete(f"/api/watchlists/{wl_id}", headers=bob).status_code == 404
    assert client.post(f"/api/watchlists/{wl_id}/items", json={"instrument_id": "nonexistent"}, headers=bob).status_code == 404
    assert client.delete(f"/api/watchlists/{wl_id}/items/whatever", headers=bob).status_code == 404

    # Notifications created explicitly for each user remain isolated.
    with SessionLocal() as session:
        alice_id = session.scalar(select(User).where(User.email == "alice@example.com")).id
        bob_id = session.scalar(select(User).where(User.email == "bob@example.com")).id
        session.add(Notification(user_id=alice_id, title="Alice only", body="secret", priority="HIGH",
                                 channel="dashboard", status="sent", dedup_key=f"{alice_id}:test:1", metadata={}))
        session.add(Notification(user_id=bob_id, title="Bob only", body="other", priority="HIGH",
                                 channel="dashboard", status="sent", dedup_key=f"{bob_id}:test:1", metadata={}))
        session.commit()
        alice_notif = session.scalar(select(Notification).where(Notification.user_id == alice_id))
        notif_id = alice_notif.id
    bob_list = client.get("/api/notifications", headers=bob).json()
    assert [n["title"] for n in bob_list["items"]] == ["Bob only"]
    assert client.post(f"/api/notifications/{notif_id}/read", headers=bob).status_code == 404

    # Per-user settings and saved research are scoped.
    assert client.put("/api/settings/ui", json={"value": {"theme": "dark"}}, headers=alice).status_code == 200
    assert client.get("/api/settings", headers=bob).json() == []
    saved = client.post("/api/research/saved", json={
        "resource_type": "prediction", "resource_id": new_uuid(), "title": "Alice note"
    }, headers=alice)
    assert saved.status_code == 201, saved.text
    assert client.get("/api/research/saved", headers=bob).json() == []
    assert client.delete(f"/api/research/saved/{saved.json()['id']}", headers=bob).status_code == 404


def test_experiments_are_scoped_to_owner(sec_client, db):
    from app.models.ai import ExperimentRun

    client, settings = sec_client
    admin_hdr = owner_headers(settings)
    create_user(client, admin_hdr, "expa@example.com", "RESEARCHER")
    create_user(client, admin_hdr, "expb@example.com", "RESEARCHER")
    with SessionLocal() as session:
        a_id = session.scalar(select(User).where(User.email == "expa@example.com")).id
        b_id = session.scalar(select(User).where(User.email == "expb@example.com")).id
        a_run = ExperimentRun(id=new_uuid(), name="A experiment", status="completed",
                              owner_user_id=a_id, params={}, metrics={}, artifacts={})
        b_run = ExperimentRun(id=new_uuid(), name="B experiment", status="completed",
                              owner_user_id=b_id, params={}, metrics={}, artifacts={})
        session.add_all([a_run, b_run])
        session.commit()
        a_id_str, b_id_str = a_run.id, b_run.id
    a_hdr = login_headers(client, "expa@example.com")
    b_hdr = login_headers(client, "expb@example.com")
    a_list = client.get("/api/ml/experiments", headers=a_hdr).json()
    assert [r["id"] for r in a_list] == [a_id_str]
    assert client.get(f"/api/ml/experiments/{b_id_str}", headers=a_hdr).status_code == 404
    assert client.get(f"/api/ml/experiments/compare?ids={a_id_str}&ids={b_id_str}", headers=a_hdr).status_code == 404
    assert len(client.get("/api/ml/experiments", headers=owner_headers(settings)).json()) == 2


def test_cookie_auth_requires_csrf_for_mutations(sec_client, seeded_db):
    client, _ = sec_client
    resp = client.post("/api/auth/register", json={
        "email": "csrf@example.com", "display_name": "C", "password": PASSWORD
    })
    assert resp.status_code == 201
    assert client.post("/api/watchlists", json={"name": "No CSRF"}).status_code == 403
    csrf = resp.json()["csrf_token"]
    ok = client.post("/api/watchlists", json={"name": "With CSRF"}, headers={"X-CSRF-Token": csrf})
    assert ok.status_code == 201, ok.text
    wrong_origin = client.post(
        "/api/watchlists", json={"name": "Bad origin"},
        headers={"X-CSRF-Token": csrf, "Origin": "https://evil.example"},
    )
    assert wrong_origin.status_code == 403
