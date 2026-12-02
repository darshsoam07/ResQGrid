import uuid

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import actor_label, get_optional_user, require_responder
from ..database import get_db
from ..errors import ApiError
from ..models import AuditLog, SOSTicket, User
from ..rate_limit import check_rate_limit
from ..schemas import SOSAssign, SOSCreate, SOSOut, SOSStatusUpdate, ShelterRecommendation
from ..services import compute_severity, find_cluster_parent, recommend_shelters, transition_allowed
from ..ws import publish_event

router = APIRouter(prefix="/api/v1/sos", tags=["sos"])


def _request_id(request: Request):
    return getattr(request.state, "request_id", None)


@router.post("", response_model=SOSOut, status_code=201)
async def create_sos(
    payload: SOSCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: User | None = Depends(get_optional_user),
):
    await check_rate_limit(request)
    # Idempotent replay: a retry with the same key returns the original.
    if idempotency_key:
        try:
            uuid.UUID(idempotency_key)
        except (ValueError, AttributeError, TypeError):
            raise ApiError(422, "validation_error", "Idempotency-Key must be a UUID")
        res = await db.execute(select(SOSTicket).where(SOSTicket.idempotency_key == idempotency_key))
        existing = res.scalar_one_or_none()
        if existing:
            request.state.idempotent_replay = True
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=200, content=SOSOut.model_validate(existing).model_dump(mode="json"))
    severity = compute_severity(payload.category, payload.headcount)
    ticket = SOSTicket(
        latitude=payload.latitude, longitude=payload.longitude, category=payload.category,
        headcount=payload.headcount, severity=severity, contact=payload.contact, notes=payload.notes,
        region=payload.region or "default", required_needs=list(payload.required_needs or []),
        idempotency_key=idempotency_key, citizen_id=user.id if user else None,
    )
    # Spatial-temporal clustering: link duplicates to a parent incident.
    parent = await find_cluster_parent(db, latitude=payload.latitude, longitude=payload.longitude, category=payload.category)
    db.add(ticket)
    if parent is not None:
        ticket.parent_incident_id = parent.id
        parent.duplicate_count = (parent.duplicate_count or 0) + 1
        db.add(parent)
    db.add(AuditLog(actor=user.email if user else "citizen", actor_id=user.id if user else None,
                    action="sos_created", entity="sos_ticket", entity_id=ticket.id,
                    detail=f"severity={severity}" + (f" duplicate_of={parent.id}" if parent is not None else ""),
                    new_status="pending", request_id=_request_id(request)))
    try:
        await db.commit()
    except IntegrityError:
        # Lost an idempotency race: another request created it first.
        await db.rollback()
        if idempotency_key:
            res = await db.execute(select(SOSTicket).where(SOSTicket.idempotency_key == idempotency_key))
            existing = res.scalar_one_or_none()
            if existing:
                from fastapi.responses import JSONResponse
                return JSONResponse(status_code=200, content=SOSOut.model_validate(existing).model_dump(mode="json"))
        raise
    await db.refresh(ticket)
    await publish_event({"type": "sos_created", "id": ticket.id, "severity": severity,
                         "parent_incident_id": ticket.parent_incident_id, "duplicate_count": ticket.duplicate_count})
    return ticket


@router.get("", response_model=list[SOSOut])
async def list_sos(
    severity: str = None, status: str = None, region: str = None,
    min_lat: float = None, max_lat: float = None, min_lon: float = None, max_lon: float = None,
    limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    q = select(SOSTicket).order_by(SOSTicket.created_at.desc())
    if severity: q = q.where(SOSTicket.severity == severity)
    if status: q = q.where(SOSTicket.status == status)
    if region: q = q.where(SOSTicket.region == region)
    if min_lat is not None: q = q.where(SOSTicket.latitude >= min_lat)
    if max_lat is not None: q = q.where(SOSTicket.latitude <= max_lat)
    if min_lon is not None: q = q.where(SOSTicket.longitude >= min_lon)
    if max_lon is not None: q = q.where(SOSTicket.longitude <= max_lon)
    q = q.limit(limit).offset(offset)
    res = await db.execute(q)
    return res.scalars().all()


@router.get("/{ticket_id}", response_model=SOSOut)
async def get_sos(ticket_id: str, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(SOSTicket).where(SOSTicket.id == ticket_id))
    t = res.scalar_one_or_none()
    if not t: raise ApiError(404, "not_found", "SOS ticket not found")
    return t


@router.get("/{ticket_id}/recommendations", response_model=list[ShelterRecommendation])
async def get_recommendations(ticket_id: str, limit: int = Query(5, ge=1, le=20), db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(SOSTicket).where(SOSTicket.id == ticket_id))
    t = res.scalar_one_or_none()
    if not t: raise ApiError(404, "not_found", "SOS ticket not found")
    recs = await recommend_shelters(db, t, limit=limit)
    return recs


@router.patch("/{ticket_id}/status", response_model=SOSOut)
async def update_status(
    ticket_id: str, payload: SOSStatusUpdate, request: Request,
    db: AsyncSession = Depends(get_db), user: User | None = Depends(require_responder),
):
    q = select(SOSTicket).where(SOSTicket.id == ticket_id)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    res = await db.execute(q)
    t = res.scalar_one_or_none()
    if not t: raise ApiError(404, "not_found", "SOS ticket not found")
    if not transition_allowed(t.status, payload.status):
        raise ApiError(409, "invalid_transition", f"Cannot move SOS from {t.status} to {payload.status}",
                       {"previous_status": t.status, "new_status": payload.status})
    previous = t.status
    t.status = payload.status
    if payload.assigned_unit:
        t.assigned_unit = payload.assigned_unit
    db.add(AuditLog(actor=actor_label(user, payload.actor or "command"), actor_id=user.id if user else None,
                    action="sos_status_changed", entity="sos_ticket", entity_id=t.id,
                    detail=f"status={payload.status}", previous_status=previous, new_status=payload.status,
                    reason=payload.reason, request_id=_request_id(request)))
    await db.commit()
    await db.refresh(t)
    await publish_event({"type": "sos_updated", "id": t.id, "status": t.status, "assigned_unit": t.assigned_unit})
    return t


@router.patch("/{ticket_id}/assign", response_model=SOSOut)
async def assign_unit(
    ticket_id: str, payload: SOSAssign, request: Request,
    db: AsyncSession = Depends(get_db), user: User | None = Depends(require_responder),
):
    q = select(SOSTicket).where(SOSTicket.id == ticket_id)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    res = await db.execute(q)
    t = res.scalar_one_or_none()
    if not t: raise ApiError(404, "not_found", "SOS ticket not found")
    if t.status in ("resolved", "false_alarm"):
        raise ApiError(409, "invalid_transition", f"Cannot assign a unit to a {t.status} SOS", {"status": t.status})
    t.assigned_unit = payload.assigned_unit
    db.add(AuditLog(actor=actor_label(user, payload.actor or "command"), actor_id=user.id if user else None,
                    action="sos_assigned", entity="sos_ticket", entity_id=t.id,
                    detail=f"assigned_unit={payload.assigned_unit}", previous_status=t.status, new_status=t.status,
                    request_id=_request_id(request)))
    await db.commit()
    await db.refresh(t)
    await publish_event({"type": "sos_updated", "id": t.id, "status": t.status, "assigned_unit": t.assigned_unit})
    return t
