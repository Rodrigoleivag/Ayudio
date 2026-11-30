"""Conversation state, per-conversation locks and webhook de-duplication.

Redis in production (shared by all replicas, TTL-based expiry); in-memory for tests/dev."""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from typing import Any, Protocol


class StateStore(Protocol):
    async def get(self, key: str) -> dict[str, Any] | None: ...
    async def set(self, key: str, value: dict[str, Any], ttl_seconds: int) -> None: ...
    async def first_seen(self, key: str, ttl_seconds: int) -> bool: ...
    async def hit(self, key: str, ttl_seconds: int) -> int: ...
    def lock(self, key: str, timeout_seconds: int = 60): ...


class MemoryStore:
    def __init__(self) -> None:
        self._data: dict[str, tuple[float, str]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _alive(self, key: str) -> str | None:
        item = self._data.get(key)
        if not item:
            return None
        exp, val = item
        if exp < time.monotonic():
            self._data.pop(key, None)
            return None
        return val

    async def get(self, key):
        raw = self._alive(key)
        return json.loads(raw) if raw else None

    async def set(self, key, value, ttl_seconds):
        self._data[key] = (time.monotonic() + ttl_seconds, json.dumps(value, default=str))

    async def first_seen(self, key, ttl_seconds):
        if self._alive(key) is not None:
            return False
        self._data[key] = (time.monotonic() + ttl_seconds, "1")
        return True

    async def hit(self, key, ttl_seconds):
        raw = self._alive(key)
        count = int(raw) + 1 if raw else 1
        exp = self._data[key][0] if raw else time.monotonic() + ttl_seconds
        self._data[key] = (exp, str(count))
        return count

    @asynccontextmanager
    async def lock(self, key, timeout_seconds=60):
        lk = self._locks.setdefault(key, asyncio.Lock())
        async with lk:
            yield


class RedisStore:
    def __init__(self, url: str) -> None:
        import redis.asyncio as redis

        self._r = redis.from_url(url, decode_responses=True)

    async def get(self, key):
        raw = await self._r.get(key)
        return json.loads(raw) if raw else None

    async def set(self, key, value, ttl_seconds):
        await self._r.set(key, json.dumps(value, default=str), ex=ttl_seconds)

    async def first_seen(self, key, ttl_seconds):
        return bool(await self._r.set(key, "1", nx=True, ex=ttl_seconds))

    async def hit(self, key, ttl_seconds):
        async with self._r.pipeline(transaction=True) as p:
            count, _ = await p.incr(key).expire(key, ttl_seconds, nx=True).execute()
        return int(count)

    @asynccontextmanager
    async def lock(self, key, timeout_seconds=60):
        async with self._r.lock(f"lock:{key}", timeout=timeout_seconds, blocking_timeout=timeout_seconds):
            yield

    async def aclose(self):
        await self._r.aclose()
