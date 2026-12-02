from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_responder
from ..config import get_settings
from ..database import get_db
from ..errors import ApiError
from ..models import AlertBroadcast, AuditLog, User
from ..schemas import AlertCreate, AlertOut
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


def _parse_since(since: str, alerts: list[AlertBroadcast]):
    """Resolve ?since= to a cutoff datetime. Accepts an ISO timestamp or
    the id of the last alert the client saw."""
    for a in alerts:
        if a.id == since:
            return a.created_at
    raw = since.strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        raise ApiError(422, "validation_error", "since must be an ISO timestamp or an alert id", {"since": since})


@router.post("/broadcast", response_model=AlertOut, status_code=201)
async def broadcast(payload: AlertCreate, db: AsyncSession = Depends(get_db), _=Depends(check_command_key), user: User | None = Depends(require_responder)):
    alert = AlertBroadcast(**payload.model_dump())
    db.add(alert)
    db.add(AuditLog(actor=user.email if user else (payload.created_by or "command"), actor_id=user.id if user else None,
                    action="alert_broadcast", entity="alert", entity_id=alert.id, detail=payload.title))
    await db.commit(); await db.refresh(alert)
    await publish_event({"type": "alert", "id": alert.id, "title": alert.title})
    return alert


@router.get("", response_model=list[AlertOut])
async def list_alerts(
    region: str = None, severity: str = None, since: str = None,
    limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    q = select(AlertBroadcast).order_by(AlertBroadcast.created_at.desc())
    if region: q = q.where(AlertBroadcast.region == region)
    if severity: q = q.where(AlertBroadcast.severity == severity)
    res = await db.execute(q)
    alerts = list(res.scalars().all())
    if since:
        cutoff = _parse_since(since, alerts)
        def _after(a):
            if not a.created_at:
                return False
            ts = a.created_at
            # SQLite returns naive datetimes; treat stored values as UTC.
            if ts.tzinfo is None and cutoff.tzinfo is not None:
                ts = ts.replace(tzinfo=timezone.utc)
            if ts.tzinfo is not None and cutoff.tzinfo is None:
                ts = ts.replace(tzinfo=None)
            return ts > cutoff
        alerts = [a for a in alerts if _after(a)]
    return alerts[offset:offset + limit]


@router.get("/for-location", response_model=list[AlertOut])
async def alerts_for_location(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180), db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(AlertBroadcast))
    alerts = res.scalars().all()
    return [a for a in alerts if in_geofence(a.latitude, a.longitude, a.radius_km, lat, lon)]
