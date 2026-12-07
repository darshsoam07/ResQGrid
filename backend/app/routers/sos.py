import uuid

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import RESPONDER_ROLES, actor_label, get_optional_user, require_responder
from ..config import get_settings
from ..database import get_db
from ..errors import ApiError
from ..models import AuditLog, SOSTicket, User
from ..rate_limit import check_rate_limit
from ..schemas import (
    SOSAssign,
    SOSCreate,
    SOSPublicOut,
    SOSResponderOut,
    SOSStatusUpdate,
    SeverityLiteral,
    ShelterRecommendation,
    StatusLiteral,
)
from ..services import (
    compute_severity,
    compute_sos_payload_hash,
    find_cluster_parent,
    recommend_shelters,
    transition_allowed,
)
from ..ws import publish_event

router = APIRouter(prefix="/api/v1/sos", tags=["sos"])


def _request_id(request: Request):
    return getattr(request.state, "request_id", None)


async def _is_responder_request(
    request: Request,
    db: AsyncSession,
    x_command_key: str | None,
) -> bool:
    settings = get_settings()
    if settings.command_key and x_command_key and x_command_key == settings.command_key:
        return True
    user = await get_optional_user(request, db)
    return bool(user and user.role in RESPONDER_ROLES)


def _idempotent_replay_or_conflict(
    existing: SOSTicket,
    *,
    current_citizen_id: str | None,
    payload_hash: str,
    request: Request,
) -> JSONResponse:
    existing_hash = existing.idempotency_hash or compute_sos_payload_hash(
        latitude=existing.latitude,
        longitude=existing.longitude,
        category=existing.category,
        headcount=existing.headcount,
        contact=existing.contact,
        notes=existing.notes,
        region=existing.region,
        required_needs=existing.required_needs,
    )
    if (existing.citizen_id or None) != current_citizen_id or existing_hash != payload_hash:
        raise ApiError(
            409,
            "idempotency_conflict",
            "Idempotency-Key was already used with a different payload or caller",
        )
    request.state.idempotent_replay = True
    return JSONResponse(
        status_code=200,
        content=SOSPublicOut.model_validate(existing).model_dump(mode="json"),
    )


@router.post("", response_model=SOSPublicOut, status_code=201)
async def create_sos(
    payload: SOSCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    user: User | None = Depends(get_optional_user),
):
    await check_rate_limit(request)
    current_citizen_id = user.id if user else None
    payload_hash = None
    if idempotency_key:
        try:
            uuid.UUID(idempotency_key)
        except (ValueError, AttributeError, TypeError):
            raise ApiError(422, "validation_error", "Idempotency-Key must be a UUID")
        payload_hash = compute_sos_payload_hash(
            latitude=payload.latitude,
            longitude=payload.longitude,
            category=payload.category,
            headcount=payload.headcount,
            contact=payload.contact,
            notes=payload.notes,
            region=payload.region,
            required_needs=payload.required_needs,
        )
        res = await db.execute(select(SOSTicket).where(SOSTicket.idempotency_key == idempotency_key))
        existing = res.scalar_one_or_none()
        if existing:
            return _idempotent_replay_or_conflict(
                existing,
                current_citizen_id=current_citizen_id,
                payload_hash=payload_hash,
                request=request,
            )

    severity = compute_severity(payload.category, payload.headcount)
    ticket = SOSTicket(
        latitude=payload.latitude,
        longitude=payload.longitude,
        category=payload.category,
        headcount=payload.headcount,
        severity=severity,
        contact=payload.contact,
        notes=payload.notes,
        region=payload.region or "default",
        required_needs=list(payload.required_needs or []),
        idempotency_key=idempotency_key,
        idempotency_hash=payload_hash,
        citizen_id=current_citizen_id,
    )
    # Spatial-temporal clustering: link duplicates to a parent incident.
    parent = await find_cluster_parent(
        db,
        latitude=payload.latitude,
        longitude=payload.longitude,
        category=payload.category,
    )
    db.add(ticket)
    if parent is not None:
        ticket.parent_incident_id = parent.id
        parent.duplicate_count = (parent.duplicate_count or 0) + 1
        db.add(parent)
    db.add(
        AuditLog(
            actor=user.email if user else "citizen",
            actor_id=current_citizen_id,
            action="sos_created",
            entity="sos_ticket",
            entity_id=ticket.id,
            detail=f"severity={severity}" + (f" duplicate_of={parent.id}" if parent is not None else ""),
            new_status="pending",
            request_id=_request_id(request),
        )
    )
    try:
        await db.commit()
    except IntegrityError:
        # Lost an idempotency race: another concurrent request created it first.
        await db.rollback()
        if idempotency_key and payload_hash is not None:
            res = await db.execute(select(SOSTicket).where(SOSTicket.idempotency_key == idempotency_key))
            existing = res.scalar_one_or_none()
            if existing:
                return _idempotent_replay_or_conflict(
                    existing,
                    current_citizen_id=current_citizen_id,
                    payload_hash=payload_hash,
                    request=request,
                )
        raise
    await db.refresh(ticket)
    await publish_event(
        {
            "type": "sos_created",
            "id": ticket.id,
            "severity": severity,
            "parent_incident_id": ticket.parent_incident_id,
            "duplicate_count": ticket.duplicate_count,
        }
    )
    return SOSPublicOut.model_validate(ticket)


@router.get("")
async def list_sos(
    request: Request,
    severity: SeverityLiteral | None = None,
    status: StatusLiteral | None = None,
    region: str | None = None,
    min_lat: float | None = Query(default=None, ge=-90, le=90),
    max_lat: float | None = Query(default=None, ge=-90, le=90),
    min_lon: float | None = Query(default=None, ge=-180, le=180),
    max_lon: float | None = Query(default=None, ge=-180, le=180),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    x_command_key: str | None = Header(default=None),
):
    if min_lat is not None and max_lat is not None and min_lat > max_lat:
        raise ApiError(422, "validation_error", "min_lat must be <= max_lat")
    if min_lon is not None and max_lon is not None and min_lon > max_lon:
        raise ApiError(422, "validation_error", "min_lon must be <= max_lon")
    is_responder = await _is_responder_request(request, db, x_command_key)
    q = select(SOSTicket).order_by(SOSTicket.created_at.desc(), SOSTicket.id.desc())
    if severity:
        q = q.where(SOSTicket.severity == severity)
    if status:
        q = q.where(SOSTicket.status == status)
    if region:
        q = q.where(SOSTicket.region == region)
    if min_lat is not None:
        q = q.where(SOSTicket.latitude >= min_lat)
    if max_lat is not None:
        q = q.where(SOSTicket.latitude <= max_lat)
    if min_lon is not None:
        q = q.where(SOSTicket.longitude >= min_lon)
    if max_lon is not None:
        q = q.where(SOSTicket.longitude <= max_lon)
    q = q.limit(limit).offset(offset)
    res = await db.execute(q)
    tickets = res.scalars().all()
    schema = SOSResponderOut if is_responder else SOSPublicOut
    return [schema.model_validate(t) for t in tickets]


@router.get("/{ticket_id}")
async def get_sos(
    ticket_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_command_key: str | None = Header(default=None),
):
    is_responder = await _is_responder_request(request, db, x_command_key)
    res = await db.execute(select(SOSTicket).where(SOSTicket.id == ticket_id))
    t = res.scalar_one_or_none()
    if not t:
        raise ApiError(404, "not_found", "SOS ticket not found")
    schema = SOSResponderOut if is_responder else SOSPublicOut
    return schema.model_validate(t)


@router.get("/{ticket_id}/recommendations", response_model=list[ShelterRecommendation])
async def get_recommendations(ticket_id: str, limit: int = Query(5, ge=1, le=20), db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(SOSTicket).where(SOSTicket.id == ticket_id))
    t = res.scalar_one_or_none()
    if not t:
        raise ApiError(404, "not_found", "SOS ticket not found")
    recs = await recommend_shelters(db, t, limit=limit)
    return recs


@router.patch("/{ticket_id}/status", response_model=SOSResponderOut)
async def update_status(
    ticket_id: str,
    payload: SOSStatusUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User | None = Depends(require_responder),
):
    q = select(SOSTicket).where(SOSTicket.id == ticket_id)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    res = await db.execute(q)
    t = res.scalar_one_or_none()
    if not t:
        raise ApiError(404, "not_found", "SOS ticket not found")
    if not transition_allowed(t.status, payload.status):
        raise ApiError(
            409,
            "invalid_transition",
            f"Cannot move SOS from {t.status} to {payload.status}",
            {"previous_status": t.status, "new_status": payload.status},
        )
    previous = t.status
    t.status = payload.status
    if payload.assigned_unit:
        t.assigned_unit = payload.assigned_unit
    db.add(
        AuditLog(
            actor=actor_label(user, payload.actor or "command"),
            actor_id=user.id if user else None,
            action="sos_status_changed",
            entity="sos_ticket",
            entity_id=t.id,
            detail=f"status={payload.status}",
            previous_status=previous,
            new_status=payload.status,
            reason=payload.reason,
            request_id=_request_id(request),
        )
    )
    await db.commit()
    await db.refresh(t)
    await publish_event({"type": "sos_updated", "id": t.id, "status": t.status, "assigned_unit": t.assigned_unit})
    return SOSResponderOut.model_validate(t)


@router.patch("/{ticket_id}/assign", response_model=SOSResponderOut)
async def assign_unit(
    ticket_id: str,
    payload: SOSAssign,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User | None = Depends(require_responder),
):
    q = select(SOSTicket).where(SOSTicket.id == ticket_id)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    res = await db.execute(q)
    t = res.scalar_one_or_none()
    if not t:
        raise ApiError(404, "not_found", "SOS ticket not found")
    if t.status in ("resolved", "false_alarm"):
        raise ApiError(
            409,
            "invalid_transition",
            f"Cannot assign a unit to a {t.status} SOS",
            {"status": t.status},
        )
    t.assigned_unit = payload.assigned_unit
    db.add(
        AuditLog(
            actor=actor_label(user, payload.actor or "command"),
            actor_id=user.id if user else None,
            action="sos_assigned",
            entity="sos_ticket",
            entity_id=t.id,
            detail=f"assigned_unit={payload.assigned_unit}",
            previous_status=t.status,
            new_status=t.status,
            request_id=_request_id(request),
        )
    )
    await db.commit()
    await db.refresh(t)
    await publish_event({"type": "sos_updated", "id": t.id, "status": t.status, "assigned_unit": t.assigned_unit})
    return SOSResponderOut.model_validate(t)
