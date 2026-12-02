import asyncio
from sqlalchemy import select
from .database import AsyncSessionLocal, init_db
from .models import Shelter, AlertBroadcast
from .redis_client import redis_wrapper

SHELTERS = [
    {"name":"Central School Shelter","latitude":20.59,"longitude":78.96,"capacity":500,"occupancy":120,"resources":["food","water","medical"],"region":"central"},
    {"name":"Riverside Community Hall","latitude":19.07,"longitude":72.87,"capacity":300,"occupancy":50,"resources":["food","water"],"region":"west"},
    {"name":"Hilltop Stadium Shelter","latitude":28.61,"longitude":77.20,"capacity":1000,"occupancy":200,"resources":["food","water","beds"],"region":"north"},
    {"name":"Coastal Relief Camp","latitude":13.08,"longitude":80.27,"capacity":400,"occupancy":80,"resources":["food","medical"],"region":"south"},
]

async def seed():
    await init_db()
    await redis_wrapper.connect()
    async with AsyncSessionLocal() as db:
        existing = await db.execute(select(Shelter))
        if existing.scalars().first():
            print("Already seeded")
            return
        for s in SHELTERS:
            db.add(Shelter(**s))
        db.add(AlertBroadcast(title="Monsoon Watch", message="Heavy rainfall expected. Stay alert.", category="Flood", severity="high", region="central", latitude=20.59, longitude=78.96, radius_km=50))
        await db.commit()
        print("Seeded shelters and alerts")

if __name__ == "__main__":
    asyncio.run(seed())
