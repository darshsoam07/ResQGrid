import asyncio
from sqlalchemy import select
from .auth import hash_password
from .config import get_settings
from .database import AsyncSessionLocal, init_db
from .models import Shelter, AlertBroadcast, User
from .redis_client import redis_wrapper

SHELTERS = [
    {"name":"Central School Shelter","latitude":20.59,"longitude":78.96,"capacity":500,"occupancy":120,"resources":["food","water","medical"],"needs_supported":["food","medical"],"region":"central"},
    {"name":"Riverside Community Hall","latitude":19.07,"longitude":72.87,"capacity":300,"occupancy":50,"resources":["food","water"],"needs_supported":["food"],"region":"west"},
    {"name":"Hilltop Stadium Shelter","latitude":28.61,"longitude":77.20,"capacity":1000,"occupancy":200,"resources":["food","water","beds"],"needs_supported":["food"],"region":"north"},
    {"name":"Coastal Relief Camp","latitude":13.08,"longitude":80.27,"capacity":400,"occupancy":80,"resources":["food","medical"],"needs_supported":["food","medical"],"region":"south"},
]

# Demo accounts for local development ONLY. Passwords are env-overridable
# (DEMO_RESPONDER_PASSWORD / DEMO_ADMIN_PASSWORD) and must never be used
# as production credentials.
DEMO_USERS = [
    {"email": "responder@resqgrid.local", "name": "Demo Responder", "role": "RESPONDER", "password_env": "demo_responder_password"},
    {"email": "admin@resqgrid.local", "name": "Demo Admin", "role": "ADMIN", "password_env": "demo_admin_password"},
    {"email": "citizen@resqgrid.local", "name": "Demo Citizen", "role": "CITIZEN", "password_env": "demo_responder_password"},
]


async def seed():
    await init_db()
    await redis_wrapper.connect()
    settings = get_settings()
    async with AsyncSessionLocal() as db:
        for demo in DEMO_USERS:
            res = await db.execute(select(User).where(User.email == demo["email"]))
            if not res.scalar_one_or_none():
                password = getattr(settings, demo["password_env"])
                db.add(User(email=demo["email"], name=demo["name"], role=demo["role"], hashed_password=hash_password(password)))
        existing = await db.execute(select(Shelter))
        if existing.scalars().first():
            await db.commit()
            print("Already seeded (demo users ensured)")
            return
        for s in SHELTERS:
            db.add(Shelter(**s))
        db.add(AlertBroadcast(title="Monsoon Watch", message="Heavy rainfall expected. Stay alert.", category="Flood", severity="high", region="central", latitude=20.59, longitude=78.96, radius_km=50))
        await db.commit()
        print("Seeded shelters, alerts and demo users")

if __name__ == "__main__":
    asyncio.run(seed())
