import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_responder
from ..config import get_settings
from ..database import get_db
from ..errors import ApiError
from ..models import AlertBroadcast, AuditLog, User
from ..schemas import AlertCreate, AlertOut, SeverityLiteral
from ..services import in_geofence
from ..ws import publish_event

router = APIRouter(prefix="/api/v1/alerts", tags=["alerts"])


def check_command_key(x_command_key: str = Header(default=None)):
    # Legacy guard retained for compatibility; broadcast also passes
    # through require_responder (a matching command key counts as admin).
    settings = get_settings()
    if settings.command_key and x_command_key != settings.command_key:
        raise ApiError(403, "forbidden", "Invalid command key")
    return True


async def _resolve_since_cutoff(db: AsyncSession, since: str) -> datetime:
    """Resolve ?since= to a UTC cutoff datetime via SQL lookup or ISO-8601 parse."""
    res = await db.execute(select(AlertBroadcast.created_at).where(AlertBroadcast.id == since))
    row_ts = res.scalar_one_or_none()
    if row_ts is not None:
        return row_ts if row_ts.tzinfo is not None else row_ts.replace(tzinfo=timezone.utc)
    raw = since.strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        raise ApiError(422, "validation_error", "since must be an ISO timestamp or an alert id", {"since": since})


@router.post("/broadcast", response_model=AlertOut, status_code=201)
async def broadcast(
    payload: AlertCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    _=Depends(check_command_key),
    user: User | None = Depends(require_responder),
):
    alert = AlertBroadcast(**payload.model_dump())
    db.add(alert)
    await db.flush()
    db.add(
        AuditLog(
            actor=user.email if user else (payload.created_by or "command"),
            actor_id=user.id if user else None,
            action="alert_broadcast",
            entity="alert",
            entity_id=alert.id,
            detail=json.dumps({"title": payload.title, "severity": payload.severity, "region": payload.region}),
            request_id=getattr(request.state, "request_id", None),
        )
    )
    await db.commit()
    await db.refresh(alert)
    await publish_event({"type": "alert", **AlertOut.model_validate(alert).model_dump(mode="json")})
    return alert


@router.get("", response_model=list[AlertOut])
async def list_alerts(
    region: str | None = None,
    severity: SeverityLiteral | None = None,
    since: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    q = select(AlertBroadcast)
    if since:
        cutoff = await _resolve_since_cutoff(db, since)
        if db.get_bind().dialect.name == "sqlite":
            cutoff = cutoff.astimezone(timezone.utc).replace(tzinfo=None)
        q = q.where(AlertBroadcast.created_at > cutoff)
    if region:
        q = q.where(AlertBroadcast.region == region)
    if severity:
        q = q.where(AlertBroadcast.severity == severity)
    q = q.order_by(AlertBroadcast.created_at.desc(), AlertBroadcast.id.desc()).limit(limit).offset(offset)
    res = await db.execute(q)
    return list(res.scalars().all())


@router.get("/for-location", response_model=list[AlertOut])
async def alerts_for_location(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180), db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(AlertBroadcast))
    alerts = res.scalars().all()
    return [a for a in alerts if in_geofence(a.latitude, a.longitude, a.radius_km, lat, lon)]
