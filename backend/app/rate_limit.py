"""Small in-process sliding-window limiter for abuse- and cost-sensitive routes.

This is a single-process guard for the local/self-hosted MVP, not a distributed
rate limiter. A reverse proxy or shared store would replace it in a multi-worker
deployment. Keys are client host + route path; credentials are never logged or
stored here.
"""

from __future__ import annotations

import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .config import Settings
from .errors import error_body

LIMITED_PATHS: frozenset[str] = frozenset(
    {
        "/api/v1/auth/login",
        "/api/v1/auth/password-reset/request",
        "/api/v1/auth/password-reset/confirm",
        "/api/v1/prompts/refine",
        "/api/v1/admin/email/test",
    }
)


class SlidingWindowRateLimiter:
    """Allow at most ``max_requests`` per ``window_seconds`` for a key."""

    def __init__(
        self,
        *,
        max_requests: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_requests = max(1, int(max_requests))
        self.window_seconds = max(0.001, float(window_seconds))
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> float | None:
        """Record one hit; return seconds to wait when the key is limited."""
        now = self._clock()
        cutoff = now - self.window_seconds
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.max_requests:
                return max(0.0, hits[0] + self.window_seconds - now)
            hits.append(now)
            if not hits:
                self._hits.pop(key, None)
            return None

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def install_rate_limit_middleware(app: FastAPI, settings: Settings) -> SlidingWindowRateLimiter:
    limiter = SlidingWindowRateLimiter(
        max_requests=settings.rate_limit_max_requests,
        window_seconds=settings.rate_limit_window_seconds,
    )
    app.state.rate_limiter = limiter

    @app.middleware("http")
    async def _rate_limit(request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.method == "POST" and request.url.path in LIMITED_PATHS:
            host = request.client.host if request.client else "unknown"
            retry_after = limiter.check(f"{host}:{request.url.path}")
            if retry_after is not None:
                seconds = max(1, math.ceil(retry_after))
                return JSONResponse(
                    status_code=429,
                    content=error_body(
                        "RATE_LIMITED",
                        "Too many requests; wait a moment and try again.",
                        {"retry_after_seconds": seconds},
                    ),
                    headers={"Retry-After": str(seconds)},
                )
        return await call_next(request)

    return limiter


__all__ = ["LIMITED_PATHS", "SlidingWindowRateLimiter", "install_rate_limit_middleware"]
