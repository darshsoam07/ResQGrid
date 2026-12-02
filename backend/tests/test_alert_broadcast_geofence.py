import pytest
from app.services import in_geofence, haversine_km
def test_haversine():
    assert haversine_km(0,0,0,0)==0
    assert haversine_km(20.59,78.96,19.07,72.87)>500
def test_geofence():
    assert in_geofence(20.59,78.96,50,20.6,78.97)==True
    assert in_geofence(20.59,78.96,5,28.61,77.20)==False
    assert in_geofence(None,None,10,0,0)==True
@pytest.mark.asyncio
async def test_broadcast(client):
    r=await client.post("/api/v1/alerts/broadcast", json={"title":"Flood Warning","message":"Evacuate low areas","category":"Flood","severity":"critical","region":"central","latitude":20.59,"longitude":78.96,"radius_km":50})
    assert r.status_code==201
    r2=await client.get("/api/v1/alerts")
    assert r2.status_code==200
    assert len(r2.json())>=1
    r3=await client.get("/api/v1/alerts/for-location?lat=20.6&lon=78.97")
    assert r3.status_code==200
    assert len(r3.json())>=1
