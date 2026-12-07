import asyncio
import json
import os
from collections import deque
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import text

from .auth import _auth_required, _user_from_claims, decode_token
from .config import get_settings
from .database import AsyncSessionLocal, engine, init_db
from .errors import register_error_handlers
from .middleware import RequestContextMiddleware
from .redis_client import redis_wrapper
from .routers import alerts, auth, shelters, sos, telemetry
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


async def _ws_authorized(ws: WebSocket) -> bool:
    """Public alert streaming stays open. When AUTH_REQUIRED is on, a
    ``?token=`` query param must be a valid access token for an active
    session in the responder event scope; plain public clients still connect
    but supplied tokens are always verified against session revocation."""
    token = ws.query_params.get("token")
    if token:
        try:
            claims = decode_token(token, "access")
            async with AsyncSessionLocal() as db:
                await _user_from_claims(db, claims)
            return True
        except Exception:
            return False
    if _auth_required() and ws.query_params.get("scope") == "responder":
        return False
    return True


@app.websocket("/ws/alerts")
async def ws_alerts(ws: WebSocket):
    if not await _ws_authorized(ws):
        await ws.close(code=4401)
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
async def sse_stream():
    async def gen():
        yield "data: {\"type\":\"connected\"}\n\n"
        for i in range(3):
            await asyncio.sleep(0.1)
            yield "data: {\"type\":\"heartbeat\"}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")
