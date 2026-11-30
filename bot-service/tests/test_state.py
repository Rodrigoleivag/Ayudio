"""RedisStore semantics (via fakeredis, which emulates the Redis protocol incl. Lua for locks)."""

import asyncio

import fakeredis
import pytest

from bot.state import MemoryStore, RedisStore


@pytest.fixture(params=["memory", "redis"])
def store(request):
    if request.param == "memory":
        return MemoryStore()
    s = RedisStore.__new__(RedisStore)
    s._r = fakeredis.FakeAsyncRedis(decode_responses=True)
    return s


async def test_get_set_roundtrip(store):
    await store.set("k", {"history": [{"role": "user", "content": "hola ñ"}]}, 60)
    assert (await store.get("k"))["history"][0]["content"] == "hola ñ"
    assert await store.get("missing") is None


async def test_first_seen_dedup(store):
    assert await store.first_seen("dedup:1", 60) is True
    assert await store.first_seen("dedup:1", 60) is False


async def test_rate_counter(store):
    assert [await store.hit("rate:u", 60) for _ in range(3)] == [1, 2, 3]


async def test_lock_serialises_same_conversation(store):
    order = []

    async def worker(name):
        async with store.lock("conv:x", timeout_seconds=5):
            order.append(f"{name}-in")
            await asyncio.sleep(0.05)
            order.append(f"{name}-out")

    await asyncio.gather(worker("a"), worker("b"))
    assert order in (["a-in", "a-out", "b-in", "b-out"], ["b-in", "b-out", "a-in", "a-out"])
