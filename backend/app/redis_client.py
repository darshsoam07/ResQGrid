import time, asyncio, json
from collections import defaultdict

class InMemoryRedis:
    """Fallback with same interface when Redis unavailable."""
    def __init__(self):
        self.store = {}
        self.counters = {}
        self.subscribers = []
        self.geo = {}
    async def ping(self):
        return True
    async def publish(self, channel, message):
        for q in self.subscribers:
            await q.put(message)
        return len(self.subscribers)
    async def subscribe(self, channel):
        q = asyncio.Queue()
        self.subscribers.append(q)
        return q
    async def set_geo(self, key, value):
        self.geo[key] = value
    async def get_geo(self, key):
        return self.geo.get(key)
    async def incr_rate(self, key, window_s=60):
        now = time.time()
        entry = self.counters.get(key)
        if not entry or now - entry[1] > window_s:
            self.counters[key] = (1, now)
            return 1
        count, start = entry
        self.counters[key] = (count+1, start)
        return count+1
    async def queue_depth(self):
        return 0

class RedisWrapper:
    def __init__(self, url):
        self.url = url
        self._client = None
        self.fallback = InMemoryRedis()
        self.use_fallback = False
    async def connect(self):
        try:
            import redis.asyncio as aioredis
            self._client = aioredis.from_url(self.url, socket_connect_timeout=2, decode_responses=True)
            await self._client.ping()
            self.use_fallback = False
        except Exception:
            self.use_fallback = True
            self._client = None
    async def ping(self):
        if self.use_fallback or self._client is None:
            return True
        try:
            await self._client.ping()
            return True
        except Exception:
            return False
    async def is_healthy(self):
        # In fallback mode we report degraded but functional
        return not self.use_fallback
    async def publish(self, channel, message):
        if self.use_fallback or self._client is None:
            return await self.fallback.publish(channel, message)
        try:
            return await self._client.publish(channel, message if isinstance(message, str) else json.dumps(message))
        except Exception:
            return await self.fallback.publish(channel, message)
    async def incr_rate(self, key, window_s=60):
        if self.use_fallback or self._client is None:
            return await self.fallback.incr_rate(key, window_s)
        try:
            count = await self._client.incr(key)
            if count == 1:
                await self._client.expire(key, window_s)
            return count
        except Exception:
            return await self.fallback.incr_rate(key, window_s)

from .config import get_settings
redis_wrapper = RedisWrapper(get_settings().redis_url)
