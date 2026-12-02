import pytest
from sqlalchemy import select
from app.database import AsyncSessionLocal
from app.models import AuditLog
@pytest.mark.asyncio
async def test_lifecycle(client):
    r = await client.post("/api/v1/sos", json={"latitude":10,"longitude":10,"category":"Medical","headcount":2})
    assert r.status_code==201
    tid=r.json()["id"]
    r2=await client.patch(f"/api/v1/sos/{tid}/status", json={"status":"acknowledged","actor":"officer1"})
    assert r2.status_code==200
    assert r2.json()["status"]=="acknowledged"
    r3=await client.get(f"/api/v1/sos/{tid}")
    assert r3.status_code==200
    # audit check
    async with AsyncSessionLocal() as db:
        res=await db.execute(select(AuditLog).where(AuditLog.entity_id==tid))
        logs=res.scalars().all()
        assert len(logs)>=1
@pytest.mark.asyncio
async def test_list_filter(client):
    r=await client.get("/api/v1/sos?status=acknowledged")
    assert r.status_code==200
    assert isinstance(r.json(), list)
