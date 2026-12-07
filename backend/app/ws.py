"""WebSocket broadcast manager with Redis Pub/Sub fan-out.

- When Redis is live, every event is published to the ``resqgrid:alerts``
  channel with this process's origin id; a dedicated subscriber task
  forwards events from *other* workers to this worker's local clients.
- When Redis is unavailable, the manager degrades to the local in-memory
  broadcaster (single-process fan-out). The active mode is exposed via
  ``broadcast_mode`` and surfaced in /api/v1/telemetry.
- Heartbeats: the server sends ``{"type":"ping"}`` every
  HEARTBEAT_INTERVAL_S seconds and evicts clients that do not answer with
  a ``pong`` (the web client does; protocol-level pings from other clients
  also count as liveness when received as messages).
"""
import asyncio
import json
import time
import uuid

from fastapi import WebSocket

from .redis_client import redis_wrapper

CHANNEL = "resqgrid:alerts"
HEARTBEAT_INTERVAL_S = 20
HEARTBEAT_TIMEOUT_S = 60


class BroadcastManager:
    def __init__(self):
        self.connections: dict[WebSocket, float] = {}  # ws -> last-seen monotonic
        self.sse_subscribers: set[asyncio.Queue] = set()
        self.origin = str(uuid.uuid4())
        self._subscriber_task: asyncio.Task | None = None
        self._heartbeat_task: asyncio.Task | None = None

    @property
    def broadcast_mode(self) -> str:
        return "memory" if getattr(redis_wrapper, "use_fallback", True) else "redis"

    @property
    def client_count(self) -> int:
        return len(self.connections)

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.connections[ws] = time.monotonic()

    def disconnect(self, ws: WebSocket):
        self.connections.pop(ws, None)

    def touch(self, ws: WebSocket):
        if ws in self.connections:
            self.connections[ws] = time.monotonic()

    def subscribe_sse(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self.sse_subscribers.add(q)
        return q

    def unsubscribe_sse(self, q: asyncio.Queue) -> None:
        self.sse_subscribers.discard(q)

    def _fanout_sse(self, event: dict) -> None:
        for q in list(self.sse_subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except Exception:
                    pass

    async def _send_local(self, message: str):
        dead = []
        for ws in list(self.connections):
            try:
                await ws.send_text(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)

    async def broadcast(self, event: dict):
        """Deliver an event to local clients and, when Redis is live,
        publish it for other workers."""
        message = json.dumps(event)
        await self._send_local(message)
        self._fanout_sse(event)
        if self.broadcast_mode == "redis":
            try:
                await redis_wrapper.publish(CHANNEL, json.dumps({"origin": self.origin, "event": event}))
            except Exception:
                pass
        else:
            try:
                await redis_wrapper.publish("alerts", message)
            except Exception:
                pass

    async def _subscriber_loop(self):
        while True:
            try:
                if self.broadcast_mode != "redis":
                    await asyncio.sleep(2)
                    continue
                import redis.asyncio as aioredis
                client = aioredis.from_url(redis_wrapper.url, socket_connect_timeout=2, decode_responses=True)
                pubsub = client.pubsub()
                await pubsub.subscribe(CHANNEL)
                async for msg in pubsub.listen():
                    if msg.get("type") != "message":
                        continue
                    try:
                        payload = json.loads(msg["data"])
                    except Exception:
                        continue
                    if payload.get("origin") == self.origin:
                        continue  # already delivered locally
                    event = payload.get("event")
                    if isinstance(event, dict):
                        await self._send_local(json.dumps(event))
                        self._fanout_sse(event)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(2)

    async def _heartbeat_loop(self):
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL_S)
            now = time.monotonic()
            dead = [ws for ws, seen in self.connections.items() if now - seen > HEARTBEAT_TIMEOUT_S]
            for ws in dead:
                try:
                    await ws.close(code=1001)
                except Exception:
                    pass
                self.disconnect(ws)
            if self.connections:
                await self._send_local(json.dumps({"type": "ping"}))

    async def start(self):
        if self._subscriber_task is None:
            self._subscriber_task = asyncio.create_task(self._subscriber_loop())
        if self._heartbeat_task is None:
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

    async def stop(self):
        for task in (self._subscriber_task, self._heartbeat_task):
            if task is not None:
                task.cancel()
        self._subscriber_task = None
        self._heartbeat_task = None


manager = BroadcastManager()


async def publish_event(event: dict):
    """Fire-and-forget helper used by routers (never raises)."""
    try:
        await manager.broadcast(event)
    except Exception:
        pass
