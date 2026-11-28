"""Event bus backends (Redis tested against fakeredis's protocol-level fake)."""

import asyncio

import pytest

from aegis.services.bus import MemoryBus, RedisBus


async def _roundtrip(bus):
    q = await bus.subscribe("sim:x")
    await bus.publish("sim:x", {"type": "frame", "frame": {"t": 1}})
    await bus.publish("sim:other", {"type": "frame", "frame": {"t": 99}})
    msg = await asyncio.wait_for(q.get(), timeout=3)
    await bus.unsubscribe("sim:x", q)
    assert await bus.ping()
    return msg


def test_memory_bus():
    msg = asyncio.run(_roundtrip(MemoryBus()))
    assert msg["frame"]["t"] == 1


def test_redis_bus_with_fakeredis():
    fakeredis = pytest.importorskip("fakeredis")

    async def go():
        bus = RedisBus(client=fakeredis.FakeAsyncRedis(decode_responses=True))
        try:
            return await _roundtrip(bus)
        finally:
            await bus.close()
    msg = asyncio.run(go())
    assert msg == {"type": "frame", "frame": {"t": 1}}
