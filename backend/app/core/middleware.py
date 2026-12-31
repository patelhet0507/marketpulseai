"""Security headers, request correlation IDs, and request-size limits."""

from __future__ import annotations

import re
import secrets
import time
import logging as _log_module

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings
from app.core.logging import component_var, correlation_var, duration_ms_var, status_var

_RENDER_HOST_PATTERN = re.compile(r"^[a-z][a-z0-9-]*\.onrender\.com$")


class RenderHostValidationMiddleware:
    """Middleware that allows Render project hostnames while preserving
    Starlette TrustedHostMiddleware security for all other hosts.

    This runs as the outermost middleware: if the Host header matches the
    Render project pattern (<slug>.onrender.com), the request is allowed
    through and downstream security middleware still apply. For all other
    hosts, the TrustedHostMiddleware validation is preserved.
    """

    def __init__(self, app: ASGIApp, trusted_host_list: list[str]):
        self._app = app
        self._trusted_host_list = trusted_host_list
        self._logger = _log_module.getLogger(__name__)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        # Extract Host header
        host_header = None
        for name, value in scope.get("headers", []):
            if name.lower() == b"host":
                try:
                    host_header = value.decode() if isinstance(value, bytes) else value
                except Exception:
                    host_header = None
                break

        if host_header:
            host_lower = host_header.lower()
            # Allow Render project hostnames: <slug>.onrender.com
            if _RENDER_HOST_PATTERN.match(host_lower):
                self._logger.warning(
                    f"Render host allowed via pattern: {host_lower}",
                    extra={"host_header": host_lower},
                )
                # Allow the request; downstream middleware (TrustedHostMiddleware,
                # SecurityMiddleware, etc.) still apply their checks.
                await self._app(scope, receive, send)
                return

        # For non-Render hosts, pass through to the next middleware.
        # The existing TrustedHostMiddleware will validate against
        # the trusted_host_list, rejecting arbitrary/untrusted hosts.
        await self._app(scope, receive, send)
        return

_TOO_LARGE = b'{"detail":"Request body too large"}'
_TOO_LARGE_HEADERS = [
    (b"content-type", b"application/json"),
    (b"content-length", str(len(_TOO_LARGE)).encode()),
]


class _BodyTooLarge(Exception):
    pass


class SecurityMiddleware:
    """Pure ASGI middleware: correlation ID, security headers, body-size cap."""

    def __init__(self, app: ASGIApp, settings: Settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        # Log Host header for diagnostic purposes - never logs secrets
        host_header = None
        for name, value in scope.get("headers", []):
            if name.lower() == b"host":
                try:
                    host_header = value.decode() if isinstance(value, bytes) else value
                except Exception:
                    host_header = None
                break
        if host_header:
            import logging as _log
            _logger = _log.getLogger(__name__)
            _logger.warning(
                f"SecurityMiddleware Host header: {host_header} | path: {path}",
                extra={"host_header": host_header, "path": path},
            )
        correlation = secrets.token_hex(12)
        scope.setdefault("state", {})["correlation_id"] = correlation
        tokens = [correlation_var.set(correlation), component_var.set("http")]
        started = time.monotonic()
        response_status: list[int] = []

        async def tracked_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                response_status.append(int(message.get("status", 0)))
            await send(message)

        try:
            await self._handle(scope, receive, tracked_send, path, correlation)
        finally:
            dur_token = duration_ms_var.set(int((time.monotonic() - started) * 1000))
            status_token = status_var.set(
                "success" if 200 <= (response_status[0] if response_status else 0) < 400 else "failure"
            )
            for var, tok in reversed([
                (correlation_var, tokens[0]), (component_var, tokens[1]),
                (duration_ms_var, dur_token), (status_var, status_token),
            ]):
                var.reset(tok)

    async def _handle(self, scope: Scope, receive: Receive, send: Send, path: str, correlation: str) -> None:
        content_length = 0
        for name, value in scope.get("headers", []):
            if name.lower() == b"content-length":
                try:
                    content_length = int(value)
                except ValueError:
                    content_length = 0
                break

        async def limited_receive() -> Message:
            message = await receive()
            if message["type"] == "http.request":
                body = message.get("body", b"")
                if len(body) > self.settings.max_request_body_bytes:
                    raise _BodyTooLarge()
            return message

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}
                response_headers: dict[bytes, bytes] = {b"x-correlation-id": correlation.encode()}
                if self.settings.security_headers_enabled:
                    response_headers.update({
                        b"x-content-type-options": b"nosniff",
                        b"x-frame-options": b"DENY",
                        b"referrer-policy": b"no-referrer",
                        b"permissions-policy": b"geolocation=(), microphone=(), camera=()",
                        b"content-security-policy": b"default-src 'none'; frame-ancestors 'none'",
                        b"cache-control": b"no-store" if path.startswith("/api/auth/") else b"no-cache",
                    })
                    if self.settings.is_production:
                        response_headers[b"strict-transport-security"] = (
                            f"max-age={self.settings.hsts_max_age_seconds}; includeSubDomains".encode()
                        )
                headers.extend((k, v) for k, v in response_headers.items() if k not in existing)
                message = {**message, "headers": headers}
            await send(message)

        async def reject_large() -> None:
            await send_with_headers({"type": "http.response.start", "status": 413, "headers": _TOO_LARGE_HEADERS})
            await send_with_headers({"type": "http.response.body", "body": _TOO_LARGE})

        if content_length > self.settings.max_request_body_bytes:
            await reject_large()
            return

        try:
            await self.app(scope, limited_receive, send_with_headers)
        except _BodyTooLarge:
            await reject_large()
