from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_responder
from ..database import get_db
from ..errors import ApiError
from ..models import Shelter, User
from ..schemas import OccupancyUpdate, ShelterCreate, ShelterOut
from ..services import shelters_with_distance

router = APIRouter(prefix="/api/v1/shelters", tags=["shelters"])


@router.post("", response_model=ShelterOut, status_code=201)
async def create_shelter(payload: ShelterCreate, db: AsyncSession = Depends(get_db), user: User | None = Depends(require_responder)):
    data = payload.model_dump()
    if not data.get("needs_supported") and data.get("resources"):
        data["needs_supported"] = [r for r in data["resources"] if r in ("medical", "food", "power")]
    s = Shelter(**data)
    db.add(s); await db.commit(); await db.refresh(s); return s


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
    q = q.order_by(Shelter.created_at.asc()).limit(limit).offset(offset)
    res = await db.execute(q)
    shelters = list(res.scalars().all())
    if need:
        shelters = [s for s in shelters if need in (s.needs_supported or []) or need in (s.resources or [])]
    return shelters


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
    await db.commit()
    res = await db.execute(select(Shelter).where(Shelter.id == shelter_id))
    return res.scalar_one()


@router.delete("/{shelter_id}", status_code=204)
async def delete_shelter(shelter_id: str, db: AsyncSession = Depends(get_db), user: User | None = Depends(require_responder)):
    res = await db.execute(select(Shelter).where(Shelter.id == shelter_id))
    s = res.scalar_one_or_none()
    if not s: raise ApiError(404, "not_found", "Shelter not found")
    await db.delete(s); await db.commit(); return None
