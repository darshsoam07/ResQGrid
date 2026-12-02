import pytest
@pytest.mark.asyncio
async def test_telemetry(client):
    r=await client.get("/api/v1/telemetry")
    assert r.status_code==200
    d=r.json()
    assert "pod_count" in d
    assert "p95_latency_ms" in d
    assert "queue_depth" in d
    assert "uptime_s" in d
@pytest.mark.asyncio
async def test_simulate_surge(client):
    r=await client.post("/api/v1/telemetry/simulate-surge", json={"virtual_users":10,"duration_s":2})
    assert r.status_code==200
    d=r.json()
    assert d["status"]=="surge_started"
    assert d["virtual_users"]==10
