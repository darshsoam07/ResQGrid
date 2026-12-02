import pytest, os
from app.services import compute_severity
def test_severity_scoring():
    assert compute_severity("Trapped", 30)=="critical"
    assert compute_severity("Flood", 1) in ("low","medium")
    assert compute_severity("Fire", 5) in ("medium","high")
@pytest.mark.asyncio
async def test_rate_limit_disabled_in_tests(client):
    # RATE_LIMIT_ENABLED=false in conftest, so many requests succeed
    for _ in range(5):
        r=await client.post("/api/v1/sos", json={"latitude":10,"longitude":10,"category":"Flood","headcount":1})
        assert r.status_code==201
def test_rate_limit_logic():
    from app.redis_client import InMemoryRedis
    import asyncio
    async def run():
        r=InMemoryRedis()
        for i in range(3):
            c=await r.incr_rate("ip1",60)
        assert c==3
    asyncio.run(run())
