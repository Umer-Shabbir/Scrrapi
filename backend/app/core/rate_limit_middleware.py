"""Redis-backed fixed-window API rate limiting middleware with bounded in-memory fallback.

Applies tiered per-IP request limits:
- `/api/auth/*`: stricter limit (`rate_limit_auth_per_min`, default 30/min)
- Expensive mutating endpoints (`/api/exports`, `/api/proxies/bulk`,
  `/api/webhook-deliveries/*/replay-failed`, `/api/marketing/social-accounts`,
  `/api/social-accounts`): `rate_limit_expensive_per_min` (default 20/min)
- All other `/api/*` HTTP routes: `rate_limit_default_per_min` (default 240/min)

Skips WebSocket upgrades, `/api/health`, and `/api/version`.
When Redis is unavailable, falls back to a bounded in-memory OrderedDict store
capped at `_MAX_MEMORY_KEYS` entries so memory usage stays strictly bounded.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable

import redis
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_WINDOW_SECONDS = 60
_MAX_MEMORY_KEYS = 10_000
_SKIP_PATHS = frozenset({"/api/health", "/api/version"})
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _classify_route(path: str, method: str) -> tuple[str, int] | None:
    """Return `(bucket_name, max_requests_per_window)` or `None` to skip."""
    if not path.startswith("/api/") or path in _SKIP_PATHS:
        return None

    settings = get_settings()

    normalized = path.rstrip("/") or "/"
    if normalized.startswith("/api/auth"):
        return "auth", settings.rate_limit_auth_per_min

    if method in _MUTATING_METHODS and (
        normalized.startswith("/api/exports")
        or normalized.startswith("/api/proxies/bulk")
        or normalized.endswith("/replay-failed")
        or normalized.startswith("/api/social-accounts")
        or normalized.startswith("/api/marketing/social-accounts")
    ):
        return "expensive", settings.rate_limit_expensive_per_min

    return "default", settings.rate_limit_default_per_min


class _BoundedMemoryCounter:
    """Thread-safe fixed-window counter with LRU/TTL eviction."""

    def __init__(self, max_keys: int = _MAX_MEMORY_KEYS) -> None:
        self._max_keys = max_keys
        self._lock = threading.Lock()
        # key -> (window_bucket, count, expires_at_monotonic)
        self._entries: OrderedDict[str, tuple[int, int, float]] = OrderedDict()

    def incr(self, key: str, window_bucket: int, ttl_s: int) -> int:
        now = time.monotonic()
        expires_at = now + ttl_s
        with self._lock:
            existing = self._entries.get(key)
            if existing is not None and existing[0] == window_bucket and existing[2] > now:
                count = existing[1] + 1
                self._entries[key] = (window_bucket, count, existing[2])
                self._entries.move_to_end(key)
                return count

            # Evict expired entries from the oldest end first, then cap size.
            while self._entries:
                oldest_key, (_, _, oldest_exp) = next(iter(self._entries.items()))
                if oldest_exp <= now or len(self._entries) >= self._max_keys:
                    self._entries.pop(oldest_key, None)
                else:
                    break

            self._entries[key] = (window_bucket, 1, expires_at)
            return 1


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app) -> None:
        super().__init__(app)
        self._settings = get_settings()
        self._memory = _BoundedMemoryCounter()
        self._redis: redis.Redis | None = None
        self._redis_lock = threading.Lock()
        self._redis_retry_after: float = 0.0

    def _get_redis(self) -> redis.Redis | None:
        now = time.monotonic()
        if now < self._redis_retry_after:
            return None
        if self._redis is None:
            with self._redis_lock:
                if self._redis is None:
                    try:
                        self._redis = redis.Redis.from_url(
                            self._settings.redis_url,
                            socket_connect_timeout=0.5,
                            socket_timeout=0.5,
                        )
                    except Exception:  # noqa: BLE001
                        self._redis_retry_after = now + 30.0
                        return None
        return self._redis

    def _check_limit(self, bucket: str, client_ip: str, limit: int) -> tuple[bool, int, int]:
        """Return `(allowed, remaining, retry_after_s)`."""
        now_s = int(time.time())
        window_bucket = now_s // _WINDOW_SECONDS
        retry_after = _WINDOW_SECONDS - (now_s % _WINDOW_SECONDS)
        key = f"rl:{bucket}:{client_ip}:{window_bucket}"

        count: int | None = None
        client = self._get_redis()
        if client is not None:
            try:
                pipe = client.pipeline(transaction=True)
                pipe.incr(key)
                pipe.expire(key, _WINDOW_SECONDS + 5)
                results = pipe.execute()
                count = int(results[0])
            except Exception:  # noqa: BLE001
                logger.debug("Rate limiter Redis unavailable; using bounded memory fallback")
                self._redis_retry_after = time.monotonic() + 30.0

        if count is None:
            count = self._memory.incr(key, window_bucket, _WINDOW_SECONDS + 5)

        remaining = max(0, limit - count)
        return count <= limit, remaining, retry_after

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if not self._settings.rate_limit_enabled or request.scope.get("type") != "http":
            return await call_next(request)

        rule = _classify_route(request.url.path, request.method)
        if rule is None:
            return await call_next(request)

        bucket, limit = rule
        client_ip = request.client.host if request.client else "unknown"
        allowed, remaining, retry_after = await run_in_threadpool(
            self._check_limit, bucket, client_ip, limit
        )

        if not allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Please try again shortly."},
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        return response
