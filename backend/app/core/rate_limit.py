"""Tiered sliding-window rate limiting with optional Redis backend.

Redis is used when ``REDIS_URL`` is configured and reachable, giving atomic
limits across multiple backend instances. If Redis is unavailable, the service
falls back to an in-process limiter and explicitly reports that status via the
``X-RateLimit-Backend`` response header and a startup/runtime warning.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

EXEMPT_PATHS = frozenset({"/", "/docs", "/redoc", "/openapi.json", "/api/health", "/api/health/live", "/api/health/ready"})
RESEARCH_WRITE_PATHS = frozenset({
    "/api/predictions/evaluate-pending",
    "/api/predictions/maturity/run",
    "/api/research/evaluation",
    "/api/research/model-comparison",
    "/api/backtests",
    "/api/ml/metrics",
    "/api/ingestion/run",
})
AUTH_PATHS = frozenset({"/api/auth/login", "/api/auth/register"})
RECOVERY_PATHS = frozenset({"/api/auth/password-reset/request", "/api/auth/password-reset/confirm"})

REDIS_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry = math.ceil(tonumber(oldest[2]) + window - now)
    if retry < 1 then retry = 1 end
    return {0, retry, 0}
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, math.ceil(window * 2))
return {1, 0, limit - count - 1}
"""


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: int = 60):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, int, int, int]:
        """Return (allowed, retry_after, remaining, reset_seconds)."""
        now = time.monotonic()
        with self._lock:
            bucket = self._hits[key]
            while bucket and now - bucket[0] > self.window:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry_after = max(1, int(self.window - (now - bucket[0])) + 1)
                return False, retry_after, 0, retry_after
            bucket.append(now)
            # Bound memory: drop idle keys occasionally.
            if len(self._hits) > 20000 and len(self._hits) % 100 == 0:
                for idle_key in [k for k, v in self._hits.items() if not v or now - v[-1] > self.window * 5]:
                    self._hits.pop(idle_key, None)
            reset = max(1, int(self.window - (now - bucket[0])) + 1)
            return True, 0, max(0, self.limit - len(bucket)), reset


class RedisSlidingWindowLimiter:
    def __init__(self, redis_url: str):
        import redis

        self.client = redis.Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=1, socket_timeout=1)
        self._script = self.client.register_script(REDIS_LUA)

    def allow(self, key: str, limit: int, window_seconds: int = 60) -> tuple[bool, int, int, int]:
        self.client.ping()
        now_ms = int(time.time() * 1000)
        window_ms = window_seconds * 1000
        member = f"{now_ms}-{threading.get_ident()}-{time.perf_counter_ns()}"
        allowed, retry_ms, remaining = self._script(
            keys=[f"mp:rl:{key}"], args=[now_ms, window_ms, limit, member]
        )
        retry = max(1, int(retry_ms) // 1000 + 1) if retry_ms else 0
        return bool(allowed), retry, int(remaining), retry or window_seconds


class RateLimitService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.backend = "in-memory"
        self.redis: RedisSlidingWindowLimiter | None = None
        self._tiers: dict[str, SlidingWindowLimiter] = {}
        self._lock = threading.Lock()
        if settings.redis_url and settings.rate_limit_enabled:
            try:
                self.redis = RedisSlidingWindowLimiter(settings.redis_url)
                self.redis.client.ping()
                self.backend = "redis"
                logger.info("Rate limiting backend: redis")
            except Exception as exc:  # pragma: no cover - depends on external Redis
                self.redis = None
                self.backend = "in-memory-fallback"
                logger.warning("Redis rate limiter unavailable (%s); using in-memory fallback", type(exc).__name__)

    def tier_config(self, tier: str) -> tuple[int, int]:
        if tier == "auth":
            return self.settings.rate_limit_auth_per_minute, 60
        if tier == "recovery":
            return self.settings.rate_limit_recovery_per_hour, 3600
        if tier == "research":
            return self.settings.rate_limit_research_per_minute, 60
        return self.settings.rate_limit_per_minute, 60

    def allow(self, tier: str, key: str) -> tuple[bool, int, int, int]:
        limit, window = self.tier_config(tier)
        if self.redis is not None:
            try:
                return self.redis.allow(f"{tier}:{key}", limit, window)
            except Exception as exc:  # pragma: no cover - depends on external Redis
                logger.warning("Redis rate limiter failed (%s); switching to in-memory fallback", type(exc).__name__)
                self.redis = None
                self.backend = "in-memory-fallback"
        with self._lock:
            limiter = self._tiers.get(tier)
            if limiter is None or limiter.limit != limit or limiter.window != window:
                limiter = SlidingWindowLimiter(limit, window)
                self._tiers[tier] = limiter
        return limiter.allow(f"{tier}:{key}")


def client_key(request: Request, *, trust_proxy: bool = False) -> str:
    if trust_proxy:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else "unknown"


def tier_for_request(request: Request) -> str:
    path = request.url.path
    if path in AUTH_PATHS:
        return "auth"
    if path in RECOVERY_PATHS:
        return "recovery"
    if path.startswith("/api/research/") or path in RESEARCH_WRITE_PATHS:
        return "research"
    if path.startswith("/api/sources/") and path.endswith("/run"):
        return "research"
    return "default"


def make_rate_limit_middleware(limit_or_settings: int | Settings = 240, service: RateLimitService | None = None):
    settings = limit_or_settings if isinstance(limit_or_settings, Settings) else get_settings()
    if settings.rate_limit_enabled and not isinstance(limit_or_settings, Settings):
        settings = settings.model_copy(update={"rate_limit_per_minute": limit_or_settings})
    rate_service = service or RateLimitService(settings)

    async def middleware(request: Request, call_next):
        path = request.url.path
        if path in EXEMPT_PATHS or path.startswith("/docs"):
            return await call_next(request)
        tier = tier_for_request(request)
        key = client_key(request, trust_proxy=settings.trust_proxy_headers)
        allowed, retry_after, remaining, reset = rate_service.allow(tier, key)
        limit, _ = rate_service.tier_config(tier)
        headers = {
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(reset),
            "X-RateLimit-Backend": rate_service.backend,
        }
        if not allowed:
            headers["Retry-After"] = str(retry_after)
            return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded"}, headers=headers)
        response = await call_next(request)
        for name, value in headers.items():
            response.headers[name] = value
        return response

    middleware.rate_service = rate_service  # type: ignore[attr-defined]
    return middleware
