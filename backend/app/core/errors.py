"""Domain errors and FastAPI exception handlers."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.logging import get_logger

logger = get_logger(__name__)


class MarketPulseError(Exception):
    status_code = 400
    code = "error"

    def __init__(self, message: str, *, detail: dict | None = None):
        super().__init__(message)
        self.message = message
        self.detail = detail or {}


class ConnectorError(MarketPulseError):
    status_code = 502
    code = "connector_error"


class ConnectorUnavailable(ConnectorError):
    status_code = 503
    code = "connector_unavailable"


class ConnectorNotConfigured(ConnectorError):
    status_code = 503
    code = "connector_not_configured"


class ConnectorRateLimited(ConnectorError):
    status_code = 429
    code = "connector_rate_limited"

    def __init__(self, message: str, *, retry_after: int | None = None, detail: dict | None = None):
        super().__init__(message, detail=detail)
        self.retry_after = retry_after


class ConnectorTimeout(ConnectorError):
    status_code = 504
    code = "connector_timeout"


class ConnectorMalformedResponse(ConnectorError):
    status_code = 502
    code = "connector_malformed_response"


class AuthenticationError(MarketPulseError):
    status_code = 401
    code = "authentication_error"


class NotFoundError(MarketPulseError):
    status_code = 404
    code = "not_found"


class ConflictError(MarketPulseError):
    status_code = 409
    code = "conflict"


class ValidationFailure(MarketPulseError):
    status_code = 422
    code = "validation_error"


class ModelUnavailable(MarketPulseError):
    status_code = 503
    code = "model_unavailable"


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(MarketPulseError)
    async def handle_domain_error(_: Request, exc: MarketPulseError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.code, "detail": exc.message, "context": exc.detail},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):
        # Never return stack traces or exception internals to clients.
        correlation = getattr(request.state, "correlation_id", None)
        logger.error("Unhandled error (correlation=%s): %s: %s", correlation, type(exc).__name__, exc)
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "detail": "Internal server error", "correlation_id": correlation},
        )
