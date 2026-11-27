"""Fixed-window rate limits in Redis. Fails CLOSED for auth routes if Redis is down (no unlimited brute force)."""
from __future__ import annotations

import time

import redis
from fastapi import HTTPException

from app.core.config import get_settings

_client: redis.Redis | None = None


def client() -> redis.Redis:
    global _client
    if _client is None:
        s = get_settings()
        _client = redis.Redis(host=s.redis_host, port=s.redis_port,
                              password=s.redis_password.get_secret_value() or None,
                              socket_timeout=2, socket_connect_timeout=2)
    return _client


def hit(bucket: str, key: str, limit: int, window_s: int) -> None:
    """Count one hit; raise 429 when over `limit` per `window_s`."""
    window = int(time.time() // window_s)
    k = f"{get_settings().rate_limit_prefix}{bucket}:{key}:{window}"
    try:
        pipe = client().pipeline()
        pipe.incr(k)
        pipe.expire(k, window_s + 5)
        count = pipe.execute()[0]
    except redis.RedisError:
        raise HTTPException(503, "Temporarily unavailable, try again shortly.")
    if count > limit:
        retry = window_s - int(time.time() % window_s)
        raise HTTPException(429, "Too many requests. Try again later.", headers={"Retry-After": str(retry)})
