"""Explicit role-based access control and route permission policy.

Permissions are the single backend authority. Roles grant fixed permission sets;
roles and permissions are never accepted as arbitrary strings from clients and
are never derived from frontend state.
"""

from __future__ import annotations

from enum import Enum

from fastapi import HTTPException, status


class Role(str, Enum):
    SUPERADMIN = "SUPERADMIN"
    OWNER = "OWNER"
    ADMIN = "ADMIN"
    RESEARCHER = "RESEARCHER"
    VIEWER = "VIEWER"


class Permission(str, Enum):
    # User management
    USERS_READ = "users:read"
    USERS_MANAGE = "users:manage"
    # Event / market management
    EVENTS_READ = "events:read"
    EVENTS_MANAGE = "events:manage"
    # Predictions
    PREDICTIONS_READ = "predictions:read"
    PREDICTIONS_CREATE = "predictions:create"
    # Research experiments
    EXPERIMENTS_READ = "experiments:read"
    EXPERIMENTS_MANAGE = "experiments:manage"
    SAVED_RESEARCH_MANAGE = "saved_research:manage"
    # Personal resources
    WATCHLISTS_MANAGE = "watchlists:manage"
    NOTIFICATIONS_MANAGE = "notifications:manage"
    SETTINGS_MANAGE_OWN = "settings:manage_own"
    # Administrative
    SOURCES_READ = "sources:read"
    SOURCES_MANAGE = "sources:manage"
    API_KEYS_MANAGE = "api_keys:manage"
    SETTINGS_MANAGE = "settings:manage"
    AUDIT_READ = "audit:read"


ROLE_RANK: dict[Role, int] = {
    Role.VIEWER: 0,
    Role.RESEARCHER: 1,
    Role.ADMIN: 2,
    Role.OWNER: 3,
    Role.SUPERADMIN: 4,
}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.VIEWER: frozenset({
        Permission.EVENTS_READ,
        Permission.PREDICTIONS_READ,
        Permission.EXPERIMENTS_READ,
        Permission.SAVED_RESEARCH_MANAGE,
        Permission.WATCHLISTS_MANAGE,
        Permission.NOTIFICATIONS_MANAGE,
        Permission.SETTINGS_MANAGE_OWN,
        Permission.SOURCES_READ,
        # Own personal API keys only; effective key permissions remain
        # limited to the key's scopes intersected with the role's.
        Permission.API_KEYS_MANAGE,
    }),
    Role.RESEARCHER: frozenset({
        Permission.EVENTS_READ,
        Permission.PREDICTIONS_READ,
        Permission.PREDICTIONS_CREATE,
        Permission.EXPERIMENTS_READ,
        Permission.EXPERIMENTS_MANAGE,
        Permission.SAVED_RESEARCH_MANAGE,
        Permission.WATCHLISTS_MANAGE,
        Permission.NOTIFICATIONS_MANAGE,
        Permission.SETTINGS_MANAGE_OWN,
        Permission.SOURCES_READ,
        Permission.API_KEYS_MANAGE,
    }),
    Role.ADMIN: frozenset({
        Permission.USERS_READ,
        Permission.USERS_MANAGE,
        Permission.EVENTS_READ,
        Permission.EVENTS_MANAGE,
        Permission.PREDICTIONS_READ,
        Permission.PREDICTIONS_CREATE,
        Permission.EXPERIMENTS_READ,
        Permission.EXPERIMENTS_MANAGE,
        Permission.SAVED_RESEARCH_MANAGE,
        Permission.WATCHLISTS_MANAGE,
        Permission.NOTIFICATIONS_MANAGE,
        Permission.SETTINGS_MANAGE_OWN,
        Permission.SOURCES_READ,
        Permission.SOURCES_MANAGE,
        Permission.API_KEYS_MANAGE,
        Permission.SETTINGS_MANAGE,
        Permission.AUDIT_READ,
    }),
    Role.OWNER: frozenset(Permission),
    # Platform superadmin: every permission (the is_platform_owner flag is
    # the additional permanent-owner designation layered on top).
    Role.SUPERADMIN: frozenset(Permission),
}

# Scope strings for hashed personal API keys (a strict subset of permissions).
API_KEY_SCOPES: dict[str, frozenset[Permission]] = {
    "read": frozenset({
        Permission.EVENTS_READ,
        Permission.PREDICTIONS_READ,
        Permission.EXPERIMENTS_READ,
        Permission.SOURCES_READ,
    }),
    "research": frozenset({
        Permission.EVENTS_READ,
        Permission.PREDICTIONS_READ,
        Permission.PREDICTIONS_CREATE,
        Permission.EXPERIMENTS_READ,
        Permission.EXPERIMENTS_MANAGE,
        Permission.SAVED_RESEARCH_MANAGE,
        Permission.SOURCES_READ,
    }),
    "app:read": frozenset({
        Permission.EVENTS_READ,
        Permission.PREDICTIONS_READ,
        Permission.EXPERIMENTS_READ,
        Permission.SAVED_RESEARCH_MANAGE,
        Permission.WATCHLISTS_MANAGE,
        Permission.NOTIFICATIONS_MANAGE,
        Permission.SETTINGS_MANAGE_OWN,
        Permission.SOURCES_READ,
    }),
    "app:write": frozenset({
        Permission.EVENTS_READ,
        Permission.PREDICTIONS_READ,
        Permission.PREDICTIONS_CREATE,
        Permission.EXPERIMENTS_READ,
        Permission.EXPERIMENTS_MANAGE,
        Permission.SAVED_RESEARCH_MANAGE,
        Permission.WATCHLISTS_MANAGE,
        Permission.NOTIFICATIONS_MANAGE,
        Permission.SETTINGS_MANAGE_OWN,
        Permission.SOURCES_READ,
    }),
    "admin": ROLE_PERMISSIONS[Role.ADMIN],
}


def permissions_for_role(role: Role) -> frozenset[str]:
    return frozenset(p.value for p in ROLE_PERMISSIONS[role])


def permissions_for_scopes(scopes: list[str] | None) -> frozenset[str]:
    result: set[str] = set()
    for scope in scopes or []:
        result.update(p.value for p in API_KEY_SCOPES.get(scope, ()))
    return frozenset(result)


def can_manage_role(actor_role: Role, target_role: Role, *, actor_id: str | None = None, target_id: str | None = None) -> bool:
    """Hierarchy guard: nobody can grant or modify a role at or above their own."""
    if actor_role in (Role.OWNER, Role.SUPERADMIN):
        return True
    if target_role == Role.OWNER:
        return False
    if actor_role == Role.ADMIN and ROLE_RANK[target_role] < ROLE_RANK[Role.ADMIN]:
        if actor_id is not None and actor_id == target_id:
            # Prevent an admin from escalating their own role.
            return False
        return True
    return False


def require_permission(principal, permission: Permission | str) -> None:
    """Enforce a permission on the resolved principal; raises 403 on denial."""
    needed = permission.value if isinstance(permission, Permission) else permission
    if needed not in principal.permissions:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing required permission: {needed}",
        )


def route_required_permission(method: str, path: str) -> Permission | None:
    """Central backend permission policy for existing application routes.

    ``path`` is the application route path (without the /api prefix). Read-only
    dashboard traffic is intentionally not throttled by write permissions.
    """
    if not path:
        return None
    write = method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
    if not write:
        if path.startswith("/audit"):
            return Permission.AUDIT_READ
        if path.startswith("/auth/users"):
            return Permission.USERS_READ
        return None

    if path.startswith("/auth/") or path.startswith("/alerts") or path.startswith("/jobs/executions"):
        # These routers enforce their own explicit permission dependencies.
        return None
    if path.startswith("/settings/public"):
        return None
    if path.startswith("/notifications/dispatch-pending"):
        return Permission.SETTINGS_MANAGE
    if path.startswith("/settings/") or path.startswith("/settings"):
        return Permission.SETTINGS_MANAGE_OWN
    if path.startswith("/credentials"):
        # Per-account provider credentials: own-account management only
        # (ownership is additionally enforced by user_id scoping in routes).
        return Permission.SETTINGS_MANAGE_OWN
    if path.startswith("/telegram"):
        # Per-account telegram management (links, prefs, own bot token);
        # the webhook receiver does not pass through require_api_key.
        return Permission.SETTINGS_MANAGE_OWN
    if path.startswith("/research/saved"):
        return Permission.SAVED_RESEARCH_MANAGE
    if path.startswith("/watchlists"):
        return Permission.WATCHLISTS_MANAGE
    if path.startswith("/scalper/fundamentals/import"):
        return Permission.SETTINGS_MANAGE
    if path.startswith("/scalper"):
        return Permission.WATCHLISTS_MANAGE
    if path.startswith("/signals/constituents/import"):
        return Permission.SETTINGS_MANAGE
    if path.startswith("/signals"):
        # Feed/overview are read-only market-data endpoints; no write
        # permission required beyond authentication (enforced by
        # require_api_key at the router level).
        return None
    if path.startswith("/notifications"):
        return Permission.NOTIFICATIONS_MANAGE
    if path.startswith("/sources") or path.startswith("/ingestion"):
        return Permission.SOURCES_MANAGE
    if path.startswith("/review"):
        return Permission.EVENTS_MANAGE
    if path.startswith("/data-quality"):
        return Permission.SOURCES_MANAGE
    if path.startswith("/markets/instruments/import") or "/prices/import" in path or "/prices/fetch" in path:
        return Permission.SOURCES_MANAGE
    if path.startswith("/events/") and path.endswith("/predict"):
        return Permission.PREDICTIONS_CREATE
    if path.startswith("/predictions"):
        return Permission.PREDICTIONS_CREATE
    if path.startswith("/backtests"):
        return Permission.EXPERIMENTS_MANAGE
    if path.startswith("/ml/jobs") or path.startswith("/ml/experiments"):
        return Permission.EXPERIMENTS_MANAGE
    if path.startswith("/ml/models"):
        return Permission.EXPERIMENTS_MANAGE
    return Permission.SETTINGS_MANAGE
