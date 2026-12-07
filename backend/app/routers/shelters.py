import json

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import cast, or_, select, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_responder
from ..database import get_db
from ..errors import ApiError
from ..models import AuditLog, Shelter, User
from ..schemas import OccupancyUpdate, ShelterCreate, ShelterOut
from ..services import shelters_with_distance

router = APIRouter(prefix="/api/v1/shelters", tags=["shelters"])


@router.post("", response_model=ShelterOut, status_code=201)
async def create_shelter(
    payload: ShelterCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User | None = Depends(require_responder),
):
    data = payload.model_dump()
    if not data.get("needs_supported") and data.get("resources"):
        data["needs_supported"] = [r for r in data["resources"] if r in ("medical", "food", "power")]
    s = Shelter(**data)
    db.add(s)
    await db.flush()
    db.add(
        AuditLog(
            actor=user.email if user else "system",
            action="shelter_created",
            entity="shelter",
            entity_id=s.id,
            detail=json.dumps({"name": s.name, "region": s.region, "capacity": s.capacity}),
            actor_id=user.id if user else None,
            request_id=getattr(request.state, "request_id", None),
        )
    )
    await db.commit()
    await db.refresh(s)
    return s


@router.get("", response_model=list[ShelterOut])
async def list_shelters(
    region: str = None, has_capacity: bool = None, need: str = None,
    limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    q = select(Shelter)
    if region: q = q.where(Shelter.region == region)
    if has_capacity is True: q = q.where(Shelter.occupancy < Shelter.capacity)
    if has_capacity is False: q = q.where(Shelter.occupancy >= Shelter.capacity)
    if need:
        if db.get_bind().dialect.name == "postgresql":
            q = q.where(
                or_(
                    cast(Shelter.needs_supported, JSONB).contains([need]),
                    cast(Shelter.resources, JSONB).contains([need]),
                )
            )
        else:
            q = q.where(
                or_(
                    text("EXISTS (SELECT 1 FROM json_each(shelters.needs_supported) WHERE json_each.value = :need)").bindparams(need=need),
                    text("EXISTS (SELECT 1 FROM json_each(shelters.resources) WHERE json_each.value = :need)").bindparams(need=need),
                )
            )
    q = q.order_by(Shelter.created_at.asc(), Shelter.id.asc()).limit(limit).offset(offset)
    res = await db.execute(q)
    return list(res.scalars().all())


@router.get("/nearest", response_model=list[ShelterOut])
async def nearest_shelters(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180), limit: int = Query(5, ge=1, le=100), db: AsyncSession = Depends(get_db)):
    pairs = await shelters_with_distance(db, lat, lon)
    return [s for s, _ in pairs[:limit]]


@router.get("/{shelter_id}", response_model=ShelterOut)
async def get_shelter(shelter_id: str, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(Shelter).where(Shelter.id == shelter_id))
    s = res.scalar_one_or_none()
    if not s: raise ApiError(404, "not_found", "Shelter not found")
    return s


@router.patch("/{shelter_id}/occupancy", response_model=ShelterOut)
async def update_occupancy(
    shelter_id: str, payload: OccupancyUpdate, request: Request,
    db: AsyncSession = Depends(get_db), user: User | None = Depends(require_responder),
):
    """Atomic conditional occupancy update: the WHERE clause guarantees
    occupancy never leaves [0, capacity], even under concurrency. On
    PostgreSQL the same statement takes the row lock for its duration."""
    stmt = (
        update(Shelter)
        .where(
            Shelter.id == shelter_id,
            Shelter.occupancy + payload.delta >= 0,
            Shelter.occupancy + payload.delta <= Shelter.capacity,
        )
        .values(occupancy=Shelter.occupancy + payload.delta)
    )
    result = await db.execute(stmt)
    if result.rowcount == 0:
        await db.rollback()
        res = await db.execute(select(Shelter).where(Shelter.id == shelter_id))
        s = res.scalar_one_or_none()
        if not s: raise ApiError(404, "not_found", "Shelter not found")
        raise ApiError(409, "capacity_conflict", "Occupancy update would exceed shelter capacity or go below zero",
                       {"capacity": s.capacity, "occupancy": s.occupancy, "delta": payload.delta})
    res = await db.execute(select(Shelter).where(Shelter.id == shelter_id))
    updated = res.scalar_one()
    db.add(
        AuditLog(
            actor=user.email if user else "system",
            action="shelter_occupancy_updated",
            entity="shelter",
            entity_id=shelter_id,
            detail=json.dumps({
                "occupancy": updated.occupancy,
                "capacity": updated.capacity,
                "delta": payload.delta,
            }),
            actor_id=user.id if user else None,
            request_id=getattr(request.state, "request_id", None),
        )
    )
    await db.commit()
    return updated


@router.delete("/{shelter_id}", status_code=204)
async def delete_shelter(shelter_id: str, db: AsyncSession = Depends(get_db), user: User | None = Depends(require_responder)):
    res = await db.execute(select(Shelter).where(Shelter.id == shelter_id))
    s = res.scalar_one_or_none()
    if not s: raise ApiError(404, "not_found", "Shelter not found")
    await db.delete(s); await db.commit(); return None
