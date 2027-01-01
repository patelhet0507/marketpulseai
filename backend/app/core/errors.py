"""Domain errors and FastAPI exception handlers.

Error response contract (additive, backwards-compatible at the ``detail`` key):

    {
      "success": false,
      "error": {
        "code": "STABLE_MACHINE_CODE",
        "message": "Safe human-readable message",
        "details": null | {...} | [...],
        "request_id": "correlation id"
      },
      "detail": "<same safe message, or the original validation array>",
      "request_id": "..."
    }

Legacy clients that only read ``detail`` keep working. The legacy top-level
``error`` string code is preserved as ``code``. Stack traces, SQL and internal
paths are never sent to clients.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger

logger = get_logger(__name__)

STATUS_CODES: dict[int, str] = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    502: "BAD_GATEWAY",
    503: "SERVICE_UNAVAILABLE",
    504: "GATEWAY_TIMEOUT",
}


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


def _request_id(request: Request) -> str | None:
    correlation = getattr(request.state, "correlation_id", None)
    if correlation:
        return str(correlation)
    return request.headers.get("x-request-id") or request.headers.get("x-correlation-id")


def _envelope(
    *,
    code: str,
    message: str,
    status_code: int,
    request_id: str | None,
    details: object = None,
    legacy_detail: object | None = None,
    legacy_error: str | None = None,
) -> JSONResponse:
    content: dict[str, object] = {
        "success": False,
        "error": {
            "code": code,
            "message": message,
            "details": details,
            "request_id": request_id,
        },
        # Backwards-compatible fields.
        "detail": legacy_detail if legacy_detail is not None else message,
        "code": legacy_error or code.lower(),
        "request_id": request_id,
    }
    if request_id:
        content["correlation_id"] = request_id
    return JSONResponse(status_code=status_code, content=content)


def _safe_validation_errors(errors: list[dict]) -> list[dict]:
    """Strip submitted values (may contain secrets) from validation errors."""
    safe: list[dict] = []
    for err in errors:
        safe.append({
            "field": ".".join(str(p) for p in err.get("loc", []) if p not in {"body", "query", "path"}),
            "message": err.get("msg", "Invalid value"),
            "type": err.get("type", "value_error"),
        })
    return safe


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(MarketPulseError)
    async def handle_domain_error(request: Request, exc: MarketPulseError):
        request_id = _request_id(request)
        return _envelope(
            code=exc.code.upper(),
            message=exc.message,
            status_code=exc.status_code,
            request_id=request_id,
            details=exc.detail or None,
            legacy_detail=exc.message,
            legacy_error=exc.code,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        request_id = _request_id(request)
        errors = exc.errors()
        safe = _safe_validation_errors(errors)
        # Keep the original FastAPI error array under detail for existing clients,
        # but the standardized error.details carries secret-free field errors.
        return _envelope(
            code="VALIDATION_ERROR",
            message="Request validation failed. Check the highlighted fields and try again.",
            status_code=422,
            request_id=request_id,
            details={"fields": safe},
            legacy_detail=errors,
            legacy_error="validation_error",
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException):
        request_id = _request_id(request)
        detail = exc.detail
        if isinstance(detail, str):
            message = detail
            details = None
        else:
            # Structured detail (dict/list): preserve it, use a generic message.
            message = STATUS_CODES.get(exc.status_code, "Request could not be completed.")
            details = detail
        return _envelope(
            code=STATUS_CODES.get(exc.status_code, "HTTP_ERROR"),
            message=message,
            status_code=exc.status_code,
            request_id=request_id,
            details=details,
            legacy_detail=detail,
            legacy_error=STATUS_CODES.get(exc.status_code, "http_error").lower(),
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):
        # Never return stack traces or exception internals to clients.
        correlation = _request_id(request)
        logger.error("Unhandled error (correlation=%s): %s: %s", correlation, type(exc).__name__, exc)
        return _envelope(
            code="INTERNAL_ERROR",
            message="Internal server error",
            status_code=500,
            request_id=correlation,
            details=None,
            legacy_detail="Internal server error",
            legacy_error="internal_error",
        )
