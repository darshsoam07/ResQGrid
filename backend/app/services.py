"""Domain services: severity, geospatial queries, clustering, dispatch.

Geospatial strategy (dual-engine):
- PostgreSQL + PostGIS: distances and radius filters run in SQL with
  ``ST_DWithin`` / ``ST_Distance`` over geography points (the 0002 migration
  adds a geography column + GiST index when PostGIS is available; the SQL
  here builds geography points from the lat/lon columns so it also works
  before that column is populated).
- Everything else (SQLite, or Postgres without PostGIS): the verified
  Haversine formula in Python. Detection is per-call and any PostGIS
  failure falls back to Haversine — callers never see the difference
  beyond speed.
"""
import hashlib
import json
import math
from datetime import timedelta

from sqlalchemy import select, text

from .models import Shelter, SOSTicket, utcnow

# Urban emergency-response planning speed used for ETA estimates.
RESPONSE_SPEED_KMH = 30.0
CLUSTER_RADIUS_KM = 0.2          # 200 m
CLUSTER_WINDOW_MINUTES = 15
TERMINAL_STATUSES = ("resolved", "false_alarm")
# Stored status values are the original lowercase ones. Forward-only flow:
# pending -> acknowledged -> dispatched -> resolved | false_alarm, with
# forward skips allowed (e.g. pending -> dispatched from the Command
# Center) and false_alarm reachable from any non-terminal state.
_STATUS_ORDER = {"pending": 0, "acknowledged": 1, "dispatched": 2, "resolved": 3, "false_alarm": 3}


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
    dphi = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def in_geofence(alert_lat, alert_lon, radius_km, point_lat, point_lon) -> bool:
    if alert_lat is None or alert_lon is None:
        return True
    return haversine_km(alert_lat, alert_lon, point_lat, point_lon) <= (radius_km or 10)


def transition_allowed(current: str, target: str) -> bool:
    if current in TERMINAL_STATUSES:
        return False
    if current == target:
        return False
    if target == "false_alarm":
        return True
    return _STATUS_ORDER.get(target, -1) > _STATUS_ORDER.get(current, 99)


def compute_sos_payload_hash(
    *,
    latitude: float,
    longitude: float,
    category: str,
    headcount: int,
    contact: str | None,
    notes: str | None,
    region: str | None,
    required_needs: list[str] | None,
) -> str:
    """Compute a deterministic SHA-256 digest of a canonical SOS creation payload."""
    canonical = {
        "latitude": float(latitude),
        "longitude": float(longitude),
        "category": str(category),
        "headcount": int(headcount),
        "contact": contact,
        "notes": notes,
        "region": region or "default",
        "required_needs": sorted(str(n) for n in (required_needs or [])),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# --- Geospatial layer -------------------------------------------------

async def _postgis_available(db) -> bool:
    bind = db.get_bind()
    dialect = bind.dialect.name if bind is not None else ""
    if dialect != "postgresql":
        return False
    try:
        res = await db.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'postgis'"))
        return res.scalar_one_or_none() is not None
    except Exception:
        return False


async def shelters_with_distance(db, lat: float, lon: float, radius_km: float | None = None):
    """Return [(Shelter, distance_km)] sorted by distance, nearest first.

    Uses PostGIS ST_DWithin/ST_Distance when available, else Haversine.
    """
    if await _postgis_available(db):
        try:
            sql = text(
                "SELECT id, ST_Distance(ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography, "
                "ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography) / 1000.0 AS dist_km "
                "FROM shelters "
                + ("WHERE ST_DWithin(ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography, "
                   "ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, :radius_m) " if radius_km is not None else "")
                + "ORDER BY dist_km ASC"
            )
            params = {"lat": lat, "lon": lon}
            if radius_km is not None:
                params["radius_m"] = radius_km * 1000.0
            rows = (await db.execute(sql, params)).all()
            if rows:
                ids = [r[0] for r in rows]
                dist = {r[0]: float(r[1]) for r in rows}
                res = await db.execute(select(Shelter).where(Shelter.id.in_(ids)))
                by_id = {s.id: s for s in res.scalars().all()}
                return [(by_id[i], dist[i]) for i in ids if i in by_id]
        except Exception:
            await db.rollback()
            # fall through to Haversine
    res = await db.execute(select(Shelter))
    pairs = [(s, haversine_km(lat, lon, s.latitude, s.longitude)) for s in res.scalars().all()]
    if radius_km is not None:
        pairs = [p for p in pairs if p[1] <= radius_km]
    pairs.sort(key=lambda p: p[1])
    return pairs


async def nearest_shelters(db, lat: float, lon: float, limit: int = 5):
    pairs = await shelters_with_distance(db, lat, lon)
    return [s for s, _ in pairs[:limit]]


def eta_minutes(distance_km: float) -> float:
    return round(distance_km / RESPONSE_SPEED_KMH * 60.0, 1)


async def recommend_shelters(db, ticket: SOSTicket, limit: int = 5):
    """Needs-aware shelter matches for an SOS ticket: shelters with free
    capacity that support every required need, nearest ETA first."""
    pairs = await shelters_with_distance(db, ticket.latitude, ticket.longitude)
    needs = set(ticket.required_needs or [])
    out = []
    for shelter, dist in pairs:
        available = shelter.capacity - shelter.occupancy
        if available <= 0:
            continue
        supported = set(shelter.needs_supported or []) | set(shelter.resources or [])
        if not needs.issubset(supported):
            continue
        out.append({
            "shelter_id": shelter.id,
            "name": shelter.name,
            "distance_km": round(dist, 3),
            "eta_minutes": eta_minutes(dist),
            "available_capacity": available,
            "needs_supported": sorted(supported),
        })
        if len(out) >= limit:
            break
    return out


# --- Spatial-temporal clustering --------------------------------------

async def find_cluster_parent(db, *, latitude: float, longitude: float, category: str, exclude_id: str | None = None):
    """Find an active parent incident of the same category within 200 m
    and the last 15 minutes. Category must match: a flood report next to a
    fire is a second incident, not a duplicate."""
    since = utcnow() - timedelta(minutes=CLUSTER_WINDOW_MINUTES)
    q = (
        select(SOSTicket)
        .where(
            SOSTicket.category == category,
            SOSTicket.parent_incident_id.is_(None),
            SOSTicket.status.notin_(TERMINAL_STATUSES),
            SOSTicket.created_at >= since,
        )
        .order_by(SOSTicket.created_at.asc())
    )
    if exclude_id:
        q = q.where(SOSTicket.id != exclude_id)
    candidates = (await db.execute(q)).scalars().all()

    if await _postgis_available(db):
        try:
            rows = (await db.execute(text(
                "SELECT id FROM sos_tickets WHERE id = ANY(:ids) AND "
                "ST_DWithin(ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography, "
                "ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, :radius_m)"
            ), {"ids": [c.id for c in candidates], "lon": longitude, "lat": latitude,
                 "radius_m": CLUSTER_RADIUS_KM * 1000.0})).scalars().all()
            keep = set(rows)
            candidates = [c for c in candidates if c.id in keep]
            return candidates[0] if candidates else None
        except Exception:
            await db.rollback()
    for c in candidates:
        if haversine_km(latitude, longitude, c.latitude, c.longitude) <= CLUSTER_RADIUS_KM:
            return c
    return None
