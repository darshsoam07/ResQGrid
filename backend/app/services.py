import math

def compute_severity(category: str, headcount: int) -> str:
    score = 0
    weights = {"Trapped": 40, "Fire": 35, "Medical": 30, "Flood": 20}
    score += weights.get(category, 10)
    score += min(headcount * 2, 40)
    if headcount >= 20:
        score += 20
    if score >= 70:
        return "critical"
    if score >= 50:
        return "high"
    if score >= 30:
        return "medium"
    return "low"

def haversine_km(lat1, lon1, lat2, lon2) -> float:
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2-lat1)
    dl = math.radians(lon2-lon1)
    a = math.sin(dphi/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*R*math.asin(math.sqrt(a))

def in_geofence(alert_lat, alert_lon, radius_km, point_lat, point_lon) -> bool:
    if alert_lat is None or alert_lon is None:
        return True
    return haversine_km(alert_lat, alert_lon, point_lat, point_lon) <= (radius_km or 10)
