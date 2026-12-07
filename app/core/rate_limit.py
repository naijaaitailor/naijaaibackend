"""Redis-backed fixed-window limits with a development-only local fallback."""
from __future__ import annotations

import hashlib
import logging
import threading
import time
import asyncio
from collections import defaultdict

import redis
from fastapi import HTTPException, Request, status

from app.core.config import settings

logger = logging.getLogger(__name__)
_redis_client: redis.Redis | None = None
_redis_lock = threading.Lock()
_memory_lock = threading.Lock()
_memory_counters: dict[str, tuple[int, int]] = {}
_INCREMENT_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return count
"""


class RateLimitUnavailable(RuntimeError):
    pass


def _client() -> redis.Redis | None:
    global _redis_client
    url = settings.RATE_LIMIT_REDIS_URL or settings.REDIS_URL
    if not url:
        if settings.DEBUG:
            return None
        raise RateLimitUnavailable("Shared rate limiter is not configured.")
    if _redis_client is None:
        with _redis_lock:
            if _redis_client is None:
                _redis_client = redis.Redis.from_url(
                    url,
                    socket_connect_timeout=1.0,
                    socket_timeout=1.0,
                    health_check_interval=30,
                    decode_responses=True,
                )
    return _redis_client


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()


def consume_rate_limit(bucket: str, identity: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
    """Consume a counter and return (allowed, retry_after_seconds).

    Identity values are never stored in Redis; only their SHA-256 fingerprints
    are used in key names. Production fails closed if Redis cannot be reached.
    """
    if limit < 1 or window_seconds < 1:
        raise ValueError("Rate limits and windows must be positive.")
    window = int(time.time()) // window_seconds
    key = f"nat:rl:{bucket}:{_fingerprint(identity)}:{window}"
    ttl = max(1, window_seconds - int(time.time()) % window_seconds)
    try:
        client = _client()
        if client is None:
            with _memory_lock:
                # Opportunistic cleanup keeps the development fallback bounded.
                now = time.monotonic()
                expired = [stored for stored, (_, expires) in _memory_counters.items() if expires <= now]
                for stored in expired:
                    _memory_counters.pop(stored, None)
                count, expires = _memory_counters.get(key, (0, now + ttl))
                count += 1
                _memory_counters[key] = (count, expires)
        else:
            count = int(client.eval(_INCREMENT_SCRIPT, 1, key, ttl))
    except Exception as exc:
        logger.error("Shared rate limiter unavailable; request rejected")
        raise RateLimitUnavailable("Shared rate limiter unavailable.") from exc
    return count <= limit, ttl


def enforce_subject_limit(bucket: str, identity: str, *, limit: int, window_seconds: int) -> None:
    allowed, retry_after = consume_rate_limit(bucket, identity, limit=limit, window_seconds=window_seconds)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts. Please wait and try again.",
            headers={"Retry-After": str(retry_after)},
        )


def _rule(method: str, path: str) -> tuple[str, int, int] | None:
    prefix = settings.API_V1_PREFIX.rstrip("/")
    if path.startswith(prefix):
        path = path[len(prefix):] or "/"
    path = path.rstrip("/") or "/"
    if path == "/auth" or path.startswith("/auth/"):
        return "auth-ip", settings.RATE_LIMIT_AUTH_IP_PER_MINUTE, 60
    if path == "/wallets/webhook":
        return "paystack-webhook-ip", settings.RATE_LIMIT_WEBHOOK_PER_MINUTE, 60
    if path == "/support/messages" and method.upper() == "POST":
        return "support-ip", settings.RATE_LIMIT_SUPPORT_PER_HOUR, 3600
    if path == "/ai-designs/generate" and method.upper() == "POST":
        return "ai-generation", settings.RATE_LIMIT_AI_GENERATION_PER_MINUTE, 60
    if path == "/ai-designs/video/jobs" and method.upper() == "POST":
        return "ai-generation", settings.RATE_LIMIT_AI_GENERATION_PER_MINUTE, 60
    if path == "/ai-designs/shared" or path.startswith("/ai-designs/shared/"):
        return "design-share", settings.RATE_LIMIT_DESIGN_SHARE_PER_MINUTE, 60
    if path.startswith("/ai-designs/history/") and path.endswith("/share-link") and method.upper() == "POST":
        return "design-share-create", settings.RATE_LIMIT_DESIGN_SHARE_PER_MINUTE, 60
    if (
        path.startswith("/wallets/")
        or path.startswith("/commissions/")
        or path.startswith("/provider-finance/")
        or path.startswith("/marketplace/checkout")
        or path.startswith("/orders/")
        or path == "/orders"
        or path.startswith("/tailoring-requests/")
        or path == "/tailoring-requests"
        or path == "/admin"
        or path.startswith("/admin/")
        or path in {"/subscriptions/purchase"}
        or path.startswith("/subscriptions/verify/")
    ):
        return "financial", settings.RATE_LIMIT_FINANCIAL_PER_MINUTE, 60
    return None


async def rate_limit_middleware(request: Request, call_next):
    rule = _rule(request.method, request.url.path)
    if rule is None:
        return await call_next(request)
    bucket, limit, window = rule
    client_ip = request.client.host if request.client else "unknown"
    if settings.RATE_LIMIT_TRUST_PROXY_HEADERS:
        forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
        if forwarded:
            client_ip = forwarded
    identities = [f"ip:{client_ip}"]
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        # Decode only signed access tokens; never trust arbitrary bearer strings
        # as user identity. IP limits still apply to invalid credentials.
        from app.core.security import decode_access_token

        user_id = decode_access_token(authorization[7:].strip())
        if user_id:
            identities.append(f"user:{user_id}")
    try:
        for identity in identities:
            allowed, retry_after = await asyncio.to_thread(
                consume_rate_limit, bucket, identity, limit=limit, window_seconds=window
            )
            if not allowed:
                from fastapi.responses import JSONResponse

                return JSONResponse(
                    status_code=429,
                    content={"detail": "Too many requests. Please wait and try again."},
                    headers={"Retry-After": str(retry_after)},
                )
    except RateLimitUnavailable:
        from fastapi.responses import JSONResponse

        return JSONResponse(
            status_code=503,
            content={"detail": "Request protection is temporarily unavailable."},
            headers={"Cache-Control": "no-store"},
        )
    return await call_next(request)
