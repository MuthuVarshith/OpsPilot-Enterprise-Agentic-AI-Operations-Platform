from __future__ import annotations

import time

from redis.asyncio import Redis

from app.core.errors import RateLimitedError


class RateLimiter:
    """Fixed one-minute windows, counted in Redis so that all API processes share them."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def hit(self, bucket: str, limit: int, window: int = 60) -> None:
        now = int(time.time())
        key = f"rate:{bucket}:{now // window}"
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, window * 2)
            count, _ = await pipe.execute()
        if count > limit:
            raise RateLimitedError(
                "Too many requests. Wait a moment and try again",
                details={"retry_after": window - now % window},
            )
