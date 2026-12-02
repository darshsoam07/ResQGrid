from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from ..database import get_db
from ..models import SOSTicket, AuditLog
from ..schemas import SOSCreate, SOSOut, SOSStatusUpdate
from ..services import compute_severity
from ..rate_limit import check_rate_limit
from ..redis_client import redis_wrapper
import json

router = APIRouter(prefix="/api/v1/sos", tags=["sos"])

@router.post("", response_model=SOSOut, status_code=201)
async def create_sos(payload: SOSCreate, request: Request, db: AsyncSession = Depends(get_db)):
    await check_rate_limit(request)
    severity = compute_severity(payload.category, payload.headcount)
    ticket = SOSTicket(latitude=payload.latitude, longitude=payload.longitude, category=payload.category, headcount=payload.headcount, severity=severity, contact=payload.contact, notes=payload.notes, region=payload.region or "default")
    db.add(ticket)
    db.add(AuditLog(actor="citizen", action="sos_created", entity="sos_ticket", entity_id=ticket.id, detail=f"severity={severity}"))
    await db.commit()
    await db.refresh(ticket)
    try:
        await redis_wrapper.publish("alerts", json.dumps({"type":"sos_created","id":ticket.id,"severity":severity}))
    except Exception:
        pass
    return ticket

@router.get("", response_model=list[SOSOut])
async def list_sos(severity: str = None, status: str = None, region: str = None, min_lat: float = None, max_lat: float = None, min_lon: float = None, max_lon: float = None, limit: int = Query(100, le=500), db: AsyncSession = Depends(get_db)):
    q = select(SOSTicket).order_by(SOSTicket.created_at.desc())
    if severity: q = q.where(SOSTicket.severity==severity)
    if status: q = q.where(SOSTicket.status==status)
    if region: q = q.where(SOSTicket.region==region)
    if min_lat is not None: q = q.where(SOSTicket.latitude>=min_lat)
    if max_lat is not None: q = q.where(SOSTicket.latitude<=max_lat)
    if min_lon is not None: q = q.where(SOSTicket.longitude>=min_lon)
    if max_lon is not None: q = q.where(SOSTicket.longitude<=max_lon)
    q = q.limit(limit)
    res = await db.execute(q)
    return res.scalars().all()

@router.get("/{ticket_id}", response_model=SOSOut)
async def get_sos(ticket_id: str, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(SOSTicket).where(SOSTicket.id==ticket_id))
    t = res.scalar_one_or_none()
    if not t: raise HTTPException(404, "Not found")
    return t

@router.patch("/{ticket_id}/status", response_model=SOSOut)
async def update_status(ticket_id: str, payload: SOSStatusUpdate, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(SOSTicket).where(SOSTicket.id==ticket_id))
    t = res.scalar_one_or_none()
    if not t: raise HTTPException(404, "Not found")
    t.status = payload.status
    db.add(AuditLog(actor=payload.actor or "command", action="sos_status_changed", entity="sos_ticket", entity_id=t.id, detail=f"status={payload.status}"))
    await db.commit()
    await db.refresh(t)
    return t
