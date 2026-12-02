import pytest
@pytest.mark.asyncio
async def test_health(client):
    r = await client.get("/health")
    assert r.status_code==200
    assert r.json()["status"]=="ok"
@pytest.mark.asyncio
async def test_ready(client):
    r = await client.get("/ready")
    assert r.status_code==200
    assert r.json()["database"]==True
@pytest.mark.asyncio
async def test_metrics(client):
    r = await client.get("/metrics")
    assert r.status_code==200
