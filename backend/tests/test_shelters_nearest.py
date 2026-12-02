import pytest
@pytest.mark.asyncio
async def test_shelter_crud_and_nearest(client):
    r=await client.post("/api/v1/shelters", json={"name":"Test Shelter A","latitude":20.6,"longitude":78.97,"capacity":100,"occupancy":10,"resources":["food"],"region":"central"})
    assert r.status_code==201
    r2=await client.post("/api/v1/shelters", json={"name":"Far Shelter","latitude":28.6,"longitude":77.2,"capacity":100,"occupancy":0,"resources":[],"region":"north"})
    assert r2.status_code==201
    r3=await client.get("/api/v1/shelters/nearest?lat=20.59&lon=78.96")
    assert r3.status_code==200
    data=r3.json()
    assert len(data)>=1
    assert data[0]["name"]=="Test Shelter A"
