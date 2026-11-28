"""Event bus for WebSocket streaming: in-process (default) or Redis pub/sub."""

import asyncio
import json


class MemoryBus:
    backend = "memory"

    def __init__(self):
        self._subs = {}

    async def publish(self, channel, message):
        for q in list(self._subs.get(channel, ())):
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                pass  # slow consumer: it will resync from stored frames via ?since=

    async def subscribe(self, channel):
        q = asyncio.Queue(maxsize=2000)
        self._subs.setdefault(channel, set()).add(q)
        return q

    async def unsubscribe(self, channel, q):
        self._subs.get(channel, set()).discard(q)

    async def ping(self):
        return True

    async def close(self):
        self._subs.clear()


class RedisBus:
    """Redis pub/sub fan-out (multi-worker deployments)."""
    backend = "redis"

    def __init__(self, url=None, client=None):
        if client is None:
            import redis.asyncio as aioredis
            client = aioredis.from_url(url, decode_responses=True)
        self.r = client
        self._tasks = {}

    async def publish(self, channel, message):
        await self.r.publish(channel, json.dumps(message))

    async def subscribe(self, channel):
        q = asyncio.Queue(maxsize=2000)
        ps = self.r.pubsub()
        await ps.subscribe(channel)

        async def pump():
            try:
                async for m in ps.listen():
                    if m.get("type") == "message":
                        try:
                            q.put_nowait(json.loads(m["data"]))
                        except asyncio.QueueFull:
                            pass
            except asyncio.CancelledError:
                pass
            finally:
                await ps.unsubscribe(channel)
                await ps.aclose()
        task = asyncio.create_task(pump())
        self._tasks[id(q)] = task
        await asyncio.sleep(0)
        return q

    async def unsubscribe(self, channel, q):
        task = self._tasks.pop(id(q), None)
        if task:
            task.cancel()

    async def ping(self):
        return bool(await self.r.ping())

    async def close(self):
        for t in self._tasks.values():
            t.cancel()
        await self.r.aclose()


def make_bus(redis_url):
    return RedisBus(redis_url) if redis_url else MemoryBus()
