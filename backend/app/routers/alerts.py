from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from ..database import get_db
from ..models import AlertBroadcast, AuditLog, SOSTicket
from ..schemas import AlertCreate, AlertOut
from ..services import in_geofence
from ..redis_client import redis_wrapper
from ..config import get_settings
import json

router = APIRouter(prefix="/api/v1/alerts", tags=["alerts"])

def check_command_key(x_command_key: str = Header(default=None)):
    settings = get_settings()
    if settings.command_key and x_command_key != settings.command_key:
        raise HTTPException(403, "Invalid command key")
    return True

@router.post("/broadcast", response_model=AlertOut, status_code=201)
async def broadcast(payload: AlertCreate, db: AsyncSession = Depends(get_db), _=Depends(check_command_key)):
    alert = AlertBroadcast(**payload.model_dump())
    db.add(alert)
    db.add(AuditLog(actor=payload.created_by or "command", action="alert_broadcast", entity="alert", entity_id=alert.id, detail=payload.title))
    await db.commit(); await db.refresh(alert)
    try:
        await redis_wrapper.publish("alerts", json.dumps({"type":"alert","id":alert.id,"title":alert.title}))
    except Exception:
        pass
    return alert

@router.get("", response_model=list[AlertOut])
async def list_alerts(region: str = None, db: AsyncSession = Depends(get_db)):
    q = select(AlertBroadcast).order_by(AlertBroadcast.created_at.desc())
    if region: q = q.where(AlertBroadcast.region==region)
    res = await db.execute(q); return res.scalars().all()

@router.get("/for-location", response_model=list[AlertOut])
async def alerts_for_location(lat: float, lon: float, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(AlertBroadcast))
    alerts = res.scalars().all()
    return [a for a in alerts if in_geofence(a.latitude, a.longitude, a.radius_km, lat, lon)]
