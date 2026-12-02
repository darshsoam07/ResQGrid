import pytest
@pytest.mark.asyncio
async def test_create_sos_trapped_critical(client):
    r = await client.post("/api/v1/sos", json={"latitude":20.5,"longitude":78.9,"category":"Trapped","headcount":25})
    assert r.status_code==201
    data=r.json()
    assert data["severity"] in ("critical","high")
    assert data["status"]=="pending"
@pytest.mark.asyncio
async def test_create_sos_invalid_lat(client):
    r = await client.post("/api/v1/sos", json={"latitude":999,"longitude":0,"category":"Flood","headcount":1})
    assert r.status_code==422
@pytest.mark.asyncio
async def test_create_sos_invalid_headcount(client):
    r = await client.post("/api/v1/sos", json={"latitude":10,"longitude":10,"category":"Flood","headcount":0})
    assert r.status_code==422
@pytest.mark.asyncio
async def test_create_sos_invalid_category(client):
    r = await client.post("/api/v1/sos", json={"latitude":10,"longitude":10,"category":"Alien","headcount":1})
    assert r.status_code==422
