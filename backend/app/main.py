from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from contextlib import asynccontextmanager
import time, asyncio, json
from collections import deque
from sqlalchemy import text
from .config import get_settings
from .database import init_db, engine
from .redis_client import redis_wrapper
from .routers import sos, shelters, alerts, telemetry

latency_buffer = deque(maxlen=500)
settings = get_settings()

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    await redis_wrapper.connect()
    yield

app = FastAPI(title="ResQGrid", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.middleware("http")
async def latency_middleware(request: Request, call_next):
    start = time.time()
    response = await call_next(request)
    elapsed = time.time()-start
    latency_buffer.append(elapsed)
    return response

try:
    from prometheus_fastapi_instrumentator import Instrumentator
    Instrumentator().instrument(app).expose(app, endpoint="/metrics")
except Exception as e:
    @app.get("/metrics")
    async def metrics_fallback():
        return {"detail": "metrics unavailable", "error": str(e)}

app.include_router(sos.router)
app.include_router(shelters.router)
app.include_router(alerts.router)
app.include_router(telemetry.router)

@app.get("/health")
async def health():
    return {"status":"ok","service":"resqgrid-backend"}

@app.get("/ready")
async def ready():
    db_ok=False; redis_ok=False
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        db_ok=True
    except Exception:
        db_ok=False
    try:
        redis_ok = await redis_wrapper.ping()
    except Exception:
        redis_ok=False
    # Degraded-aware: ready if DB ok (Redis fallback is acceptable)
    status_code = 200 if db_ok else 503
    return JSONResponse(status_code=status_code, content={"status":"ready" if db_ok else "not_ready","database":db_ok,"redis":bool(redis_ok),"redis_mode":"fallback" if getattr(redis_wrapper,"use_fallback",True) else "redis"})

@app.get("/")
async def root():
    return {"service":"ResQGrid","docs":"/docs"}

# WebSocket
connections = set()
@app.websocket("/ws/alerts")
async def ws_alerts(ws: WebSocket):
    await ws.accept()
    connections.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        connections.discard(ws)
    except Exception:
        connections.discard(ws)

@app.get("/api/v1/alerts/stream")
async def sse_stream():
    async def gen():
        yield "data: {\"type\":\"connected\"}\n\n"
        for i in range(3):
            await asyncio.sleep(0.1)
            yield "data: {\"type\":\"heartbeat\"}\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")
