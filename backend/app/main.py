import asyncio
import json
import os
from collections import deque
from contextlib import asynccontextmanager

from datetime import timezone

from fastapi import FastAPI, Header, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select, text

from .auth import RESPONDER_ROLES, _auth_required, _user_from_claims, decode_token
from .config import get_settings
from .database import AsyncSessionLocal, engine, init_db
from .errors import register_error_handlers
from .middleware import RequestContextMiddleware
from .models import AlertBroadcast
from .redis_client import redis_wrapper
from .routers import alerts, auth, audit, shelters, sos, telemetry
from .schemas import AlertOut
from .ws import manager as ws_manager

latency_buffer = deque(maxlen=500)
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_settings()
    await init_db()
    await redis_wrapper.connect()
    await ws_manager.start()
    yield
    await ws_manager.stop()


app = FastAPI(title="ResQGrid", version="1.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)
app.add_middleware(RequestContextMiddleware, latency_buffer=latency_buffer)
register_error_handlers(app)

try:
    from prometheus_fastapi_instrumentator import Instrumentator
    Instrumentator().instrument(app).expose(app, endpoint="/metrics")
except Exception as e:
    @app.get("/metrics")
    async def metrics_fallback():
        return {"detail": "metrics unavailable", "error": str(e)}

app.include_router(auth.router)
app.include_router(sos.router)
app.include_router(shelters.router)
app.include_router(alerts.router)
app.include_router(audit.router)
app.include_router(telemetry.router)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "resqgrid-backend"}


@app.get("/ready")
async def ready():
    db_ok = False
    redis_ok = False
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    try:
        redis_ok = await redis_wrapper.ping()
    except Exception:
        redis_ok = False
    # Degraded-aware: ready if DB ok (Redis fallback is acceptable)
    status_code = 200 if db_ok else 503
    return JSONResponse(status_code=status_code, content={"status": "ready" if db_ok else "not_ready", "database": db_ok, "redis": bool(redis_ok), "redis_mode": "fallback" if getattr(redis_wrapper, "use_fallback", True) else "redis"})


@app.get("/")
async def root():
    return {"service": "ResQGrid", "docs": "/docs"}


async def _ws_authorize_code(ws: WebSocket) -> int | None:
    """Return None when authorized, else WebSocket close code (4401 or 4403)."""
    scope = ws.query_params.get("scope")
    token = ws.query_params.get("token")
    if token:
        try:
            claims = decode_token(token, "access")
            async with AsyncSessionLocal() as db:
                user = await _user_from_claims(db, claims)
            if scope == "responder" and user.role not in RESPONDER_ROLES:
                return 4403
            return None
        except Exception:
            return 4401
    if _auth_required() and scope == "responder":
        return 4401
    return None


async def _ws_authorized(ws: WebSocket) -> bool:
    """Boolean wrapper around _ws_authorize_code for compatibility."""
    return (await _ws_authorize_code(ws)) is None


@app.websocket("/ws/alerts")
async def ws_alerts(ws: WebSocket):
    close_code = await _ws_authorize_code(ws)
    if close_code is not None:
        await ws.close(code=close_code)
        return
    await ws_manager.connect(ws)
    try:
        while True:
            raw = await ws.receive_text()
            ws_manager.touch(ws)
            if raw.strip() == "pong":
                continue
            try:
                data = json.loads(raw)
            except Exception:
                continue
            if isinstance(data, dict) and data.get("type") == "pong":
                continue
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)
    except Exception:
        ws_manager.disconnect(ws)


@app.get("/api/v1/alerts/stream")
async def sse_stream(
    request: Request,
    since: str | None = None,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
):
    cursor = last_event_id or since
    queue = ws_manager.subscribe_sse()

    async def gen():
        seen_ids: set[str] = set()
        try:
            yield 'event: connected\ndata: {"type":"connected"}\n\n'
            if cursor:
                try:
                    async with AsyncSessionLocal() as db:
                        cutoff = await alerts._resolve_since_cutoff(db, cursor)
                        if db.get_bind().dialect.name == "sqlite":
                            cutoff = cutoff.astimezone(timezone.utc).replace(tzinfo=None)
                        res = await db.execute(
                            select(AlertBroadcast)
                            .where(AlertBroadcast.created_at > cutoff)
                            .order_by(AlertBroadcast.created_at.asc(), AlertBroadcast.id.asc())
                        )
                        for a in res.scalars().all():
                            seen_ids.add(a.id)
                            payload = {
                                "type": "alert",
                                **AlertOut.model_validate(a).model_dump(mode="json"),
                            }
                            yield f"id: {a.id}\nevent: alert\ndata: {json.dumps(payload)}\n\n"
                except Exception:
                    pass

            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield 'event: heartbeat\ndata: {"type":"heartbeat"}\n\n'
                    continue
                if not isinstance(event, dict) or event.get("type") != "alert":
                    continue
                event_id = event.get("id")
                if event_id and event_id in seen_ids:
                    continue
                if event_id:
                    seen_ids.add(event_id)
                prefix = f"id: {event_id}\n" if event_id else ""
                yield f"{prefix}event: alert\ndata: {json.dumps(event)}\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            ws_manager.unsubscribe_sse(queue)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
