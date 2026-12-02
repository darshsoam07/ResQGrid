from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from ..database import get_db
from ..models import Shelter
from ..schemas import ShelterCreate, ShelterOut
from ..services import haversine_km

router = APIRouter(prefix="/api/v1/shelters", tags=["shelters"])

@router.post("", response_model=ShelterOut, status_code=201)
async def create_shelter(payload: ShelterCreate, db: AsyncSession = Depends(get_db)):
    s = Shelter(**payload.model_dump())
    db.add(s); await db.commit(); await db.refresh(s); return s

@router.get("", response_model=list[ShelterOut])
async def list_shelters(region: str = None, db: AsyncSession = Depends(get_db)):
    q = select(Shelter)
    if region: q = q.where(Shelter.region==region)
    res = await db.execute(q); return res.scalars().all()

@router.get("/nearest", response_model=list[ShelterOut])
async def nearest_shelters(lat: float = Query(...), lon: float = Query(...), limit: int = 5, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(Shelter))
    shelters = list(res.scalars().all())
    shelters.sort(key=lambda s: haversine_km(lat, lon, s.latitude, s.longitude))
    return shelters[:limit]

@router.get("/{shelter_id}", response_model=ShelterOut)
async def get_shelter(shelter_id: str, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(Shelter).where(Shelter.id==shelter_id))
    s = res.scalar_one_or_none()
    if not s: raise HTTPException(404, "Not found")
    return s

@router.delete("/{shelter_id}", status_code=204)
async def delete_shelter(shelter_id: str, db: AsyncSession = Depends(get_db)):
    res = await db.execute(select(Shelter).where(Shelter.id==shelter_id))
    s = res.scalar_one_or_none()
    if not s: raise HTTPException(404, "Not found")
    await db.delete(s); await db.commit(); return None
