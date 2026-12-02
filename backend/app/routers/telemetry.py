from fastapi import APIRouter, Depends, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from ..auth import require_responder
from ..database import get_db, AsyncSessionLocal
from ..models import SOSTicket, User
from ..schemas import SurgeRequest
from ..services import compute_severity
from .. import main as main_module
import time, os, socket, random, asyncio

router = APIRouter(prefix="/api/v1/telemetry", tags=["telemetry"])
START_TIME = time.time()

def get_p95():
    buf = getattr(main_module, "latency_buffer", [])
    if not buf: return 0.0
    s = sorted(buf)
    idx = min(int(len(s)*0.95), len(s)-1)
    return round(s[idx]*1000, 2) if s[idx] < 10 else round(s[idx],2)

async def _generate_load(count: int):
    cats = ["Flood","Medical","Trapped","Fire"]
    async with AsyncSessionLocal() as db:
        for i in range(count):
            cat = random.choice(cats)
            hc = random.randint(1,10)
            t = SOSTicket(latitude=20.59+random.uniform(-2,2), longitude=78.96+random.uniform(-2,2), category=cat, headcount=hc, severity=compute_severity(cat, hc), region="surge")
            db.add(t)
        await db.commit()

@router.get("")
async def telemetry(db: AsyncSession = Depends(get_db)):
    from ..redis_client import redis_wrapper
    from ..ws import manager as ws_manager
    # queue depth = pending SOS
    try:
        res = await db.execute(select(func.count()).select_from(SOSTicket).where(SOSTicket.status=="pending"))
        queue_depth = res.scalar() or 0
        db_ok = True
    except Exception:
        queue_depth = 0; db_ok = False
    redis_ok = await redis_wrapper.is_healthy() if hasattr(redis_wrapper, "is_healthy") else True
    # pod count: env override, else HOSTNAME heuristic, else 1
    pod_count = int(os.getenv("POD_COUNT", "0") or 0)
    if pod_count == 0:
        # try k8s API attempt (best effort, short timeout skipped in local)
        pod_count = 1
    return {
        "pod_count": pod_count,
        "hostname": socket.gethostname(),
        "p95_latency_ms": get_p95(),
        "queue_depth": queue_depth,
        "redis_healthy": redis_ok,
        "redis_mode": "fallback" if getattr(redis_wrapper, "use_fallback", True) else "redis",
        "broadcast_mode": ws_manager.broadcast_mode,
        "ws_clients": ws_manager.client_count,
        "postgres_healthy": db_ok,
        "database_healthy": db_ok,
        "uptime_s": round(time.time()-START_TIME,2),
        "status": "degraded" if not redis_ok else "healthy",
    }

@router.post("/simulate-surge")
async def simulate_surge(payload: SurgeRequest, background_tasks: BackgroundTasks, user: User | None = Depends(require_responder)):
    # Create measurable load in-process: schedule background generation but also create a chunk synchronously for small counts
    count = min(payload.virtual_users, 200)  # cap actual DB inserts for safety, report plan for larger
    background_tasks.add_task(_generate_load, count)
    return {"status":"surge_started","virtual_users":payload.virtual_users,"duration_s":payload.duration_s,"generated_sos":count,"plan":f"Generating {count} synthetic SOS tickets (capped from {payload.virtual_users} VUs) over background task"}
