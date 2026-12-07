"""Wave 1 + Wave 2 production-base tests.

Covers: error envelope + X-Request-ID, JWT auth/RBAC, idempotency replay,
state machine 409s, atomic shelter capacity, pagination/bounds, alert
catch-up, spatial-temporal clustering, unit assignment and needs-aware
shelter recommendations, broadcast mode telemetry.
"""
import os
import uuid

import pytest
from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import AuditLog, User
from app.auth import hash_password

RESP = {"email": "resp-test@resqgrid.local", "password": "resp-pass-12345", "name": "Resp", "role": "RESPONDER"}
CIT = {"email": "cit-test@resqgrid.local", "password": "cit-pass-12345", "name": "Cit", "role": "CITIZEN"}


async def _ensure_user(payload):
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(User).where(User.email == payload["email"]))
        if not res.scalar_one_or_none():
            db.add(User(email=payload["email"], name=payload["name"], role=payload["role"],
                        hashed_password=hash_password(payload["password"])))
            await db.commit()


async def _login(client, payload):
    await _ensure_user(payload)
    r = await client.post("/api/v1/auth/login", json={"email": payload["email"], "password": payload["password"]})
    assert r.status_code == 200, r.text
    return r.json()


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_error_envelope_and_request_id(client):
    rid = str(uuid.uuid4())
    r = await client.get("/api/v1/sos/does-not-exist", headers={"X-Request-ID": rid})
    assert r.status_code == 404
    assert r.headers.get("x-request-id") == rid
    body = r.json()
    assert body["error"]["code"] == "not_found"
    assert body["error"]["request_id"] == rid
    r2 = await client.get("/health")
    assert r2.status_code == 200
    assert r2.json() == {"status": "ok", "service": "resqgrid-backend"}
    assert r2.headers.get("x-request-id")


@pytest.mark.asyncio
async def test_register_login_me_refresh(client):
    email = f"u-{uuid.uuid4().hex[:8]}@resqgrid.local"
    r = await client.post("/api/v1/auth/register", json={"email": email, "password": "pass-123456", "name": "New"})
    assert r.status_code == 201, r.text
    tokens = r.json()
    assert tokens["user"]["role"] == "CITIZEN"
    me = await client.get("/api/v1/auth/me", headers=_auth(tokens["access_token"]))
    assert me.status_code == 200 and me.json()["email"] == email
    bad = await client.post("/api/v1/auth/login", json={"email": email, "password": "wrong-password"})
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "invalid_credentials"
    ref = await client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert ref.status_code == 200 and ref.json()["access_token"]
    # access token cannot be used as a refresh token
    ref2 = await client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["access_token"]})
    assert ref2.status_code == 401
    unauth = await client.get("/api/v1/auth/me")
    assert unauth.status_code == 401


@pytest.mark.asyncio
async def test_rbac_citizen_forbidden_responder_ok(client, monkeypatch):
    cit = await _login(client, CIT)
    resp = await _login(client, RESP)
    r = await client.post("/api/v1/sos", json={"latitude": 11, "longitude": 11, "category": "Flood", "headcount": 1})
    assert r.status_code == 201
    tid = r.json()["id"]
    forbidden = await client.patch(f"/api/v1/sos/{tid}/status", json={"status": "acknowledged"}, headers=_auth(cit["access_token"]))
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "forbidden"
    ok = await client.patch(f"/api/v1/sos/{tid}/status", json={"status": "acknowledged"}, headers=_auth(resp["access_token"]))
    assert ok.status_code == 200
    bogus = await client.patch(f"/api/v1/sos/{tid}/status", json={"status": "dispatched"}, headers=_auth("not-a-token"))
    assert bogus.status_code == 401
    # AUTH_REQUIRED=true: no token at all -> 401
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    try:
        noauth = await client.patch(f"/api/v1/sos/{tid}/status", json={"status": "dispatched"})
        assert noauth.status_code == 401
    finally:
        monkeypatch.delenv("AUTH_REQUIRED", raising=False)
    # Public SOS creation stays open even with a citizen token attached,
    # and the creation response is sanitized (no citizen_id/contact/notes);
    # verify the citizen_id linkage via the responder representation.
    r2 = await client.post("/api/v1/sos", json={"latitude": 12, "longitude": 12, "category": "Medical", "headcount": 1}, headers=_auth(cit["access_token"]))
    assert r2.status_code == 201
    assert "citizen_id" not in r2.json()
    resp_detail = await client.get(f"/api/v1/sos/{r2.json()['id']}", headers=_auth(resp["access_token"]))
    assert resp_detail.status_code == 200
    assert resp_detail.json()["citizen_id"] == cit["user"]["id"]


@pytest.mark.asyncio
async def test_idempotency_replay(client):
    key = str(uuid.uuid4())
    payload = {"latitude": 30.1, "longitude": 30.1, "category": "Fire", "headcount": 3}
    r1 = await client.post("/api/v1/sos", json=payload, headers={"Idempotency-Key": key})
    assert r1.status_code == 201
    r2 = await client.post("/api/v1/sos", json=payload, headers={"Idempotency-Key": key})
    assert r2.status_code == 200
    assert r2.json()["id"] == r1.json()["id"]
    bad = await client.post("/api/v1/sos", json=payload, headers={"Idempotency-Key": "not-a-uuid"})
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_state_machine_invalid_transitions(client):
    r = await client.post("/api/v1/sos", json={"latitude": 40, "longitude": 40, "category": "Medical", "headcount": 1})
    tid = r.json()["id"]
    same = await client.patch(f"/api/v1/sos/{tid}/status", json={"status": "pending"})
    assert same.status_code == 409
    ok = await client.patch(f"/api/v1/sos/{tid}/status", json={"status": "resolved", "reason": "handled on scene"})
    assert ok.status_code == 200
    back = await client.patch(f"/api/v1/sos/{tid}/status", json={"status": "acknowledged"})
    assert back.status_code == 409
    assert back.json()["error"]["code"] == "invalid_transition"
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(AuditLog).where(AuditLog.entity_id == tid, AuditLog.action == "sos_status_changed"))
        logs = res.scalars().all()
        assert logs and logs[-1].previous_status == "pending" and logs[-1].new_status == "resolved"
        assert logs[-1].reason == "handled on scene"
        assert logs[-1].request_id


@pytest.mark.asyncio
async def test_shelter_capacity_atomic_guard(client):
    r = await client.post("/api/v1/shelters", json={"name": "Cap Guard Shelter", "latitude": 50, "longitude": 50, "capacity": 10, "occupancy": 8, "resources": ["food"], "region": "test"})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    over = await client.patch(f"/api/v1/shelters/{sid}/occupancy", json={"delta": 3})
    assert over.status_code == 409
    assert over.json()["error"]["code"] == "capacity_conflict"
    ok = await client.patch(f"/api/v1/shelters/{sid}/occupancy", json={"delta": 2})
    assert ok.status_code == 200 and ok.json()["occupancy"] == 10
    under = await client.patch(f"/api/v1/shelters/{sid}/occupancy", json={"delta": -11})
    assert under.status_code == 409
    missing = await client.patch("/api/v1/shelters/nope/occupancy", json={"delta": 1})
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_pagination_and_bounds(client):
    for i in range(3):
        rr = await client.post("/api/v1/sos", json={"latitude": 60 + i * 0.01, "longitude": 60, "category": "Flood", "headcount": 1})
        assert rr.status_code == 201
    page = await client.get("/api/v1/sos?limit=2&offset=0")
    assert page.status_code == 200 and len(page.json()) == 2
    capped = await client.get("/api/v1/sos?limit=500")
    assert capped.status_code == 422  # hard cap is 100
    bad_lon = await client.post("/api/v1/sos", json={"latitude": 10, "longitude": 999, "category": "Flood", "headcount": 1})
    assert bad_lon.status_code == 422
    long_contact = await client.post("/api/v1/sos", json={"latitude": 10, "longitude": 10, "category": "Flood", "headcount": 1, "contact": "x" * 201})
    assert long_contact.status_code == 422
    sh = await client.get("/api/v1/shelters?has_capacity=true&limit=100")
    assert sh.status_code == 200
    assert all(s["occupancy"] < s["capacity"] for s in sh.json())


@pytest.mark.asyncio
async def test_alert_catch_up(client):
    r = await client.post("/api/v1/alerts/broadcast", json={"title": "CatchUp One", "message": "first", "category": "Flood", "severity": "high", "region": "catchup", "latitude": 20.59, "longitude": 78.96, "radius_km": 50})
    assert r.status_code == 201, r.text
    first_id = r.json()["id"]
    r2 = await client.post("/api/v1/alerts/broadcast", json={"title": "CatchUp Two", "message": "second", "category": "Flood", "severity": "high", "region": "catchup", "latitude": 20.59, "longitude": 78.96, "radius_km": 50})
    assert r2.status_code == 201
    missed = await client.get(f"/api/v1/alerts?since={first_id}")
    assert missed.status_code == 200
    ids = [a["id"] for a in missed.json()]
    assert r2.json()["id"] in ids and first_id not in ids
    since_ts = await client.get("/api/v1/alerts?since=2999-01-01T00:00:00Z")
    assert since_ts.status_code == 200 and since_ts.json() == []
    bad = await client.get("/api/v1/alerts?since=not-a-date-or-id")
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_clustering_and_recommendations(client):
    # Parent incident
    r = await client.post("/api/v1/sos", json={"latitude": 15.0, "longitude": 15.0, "category": "Trapped", "headcount": 2, "required_needs": ["medical", "food"]})
    assert r.status_code == 201
    parent = r.json()
    assert parent["is_duplicate"] is False
    # ~55 m away, same category, within 15 min -> duplicate
    r2 = await client.post("/api/v1/sos", json={"latitude": 15.0005, "longitude": 15.0, "category": "Trapped", "headcount": 1, "required_needs": ["medical", "food"]})
    dup = r2.json()
    assert dup["parent_incident_id"] == parent["id"]
    assert dup["is_duplicate"] is True
    got = await client.get(f"/api/v1/sos/{parent['id']}")
    assert got.json()["duplicate_count"] == 1
    # Different category at the same spot is NOT a duplicate
    r3 = await client.post("/api/v1/sos", json={"latitude": 15.0, "longitude": 15.0, "category": "Fire", "headcount": 1})
    assert r3.json()["parent_incident_id"] is None
    # Shelters: one matching all needs with capacity, one full, one missing a need
    s1 = await client.post("/api/v1/shelters", json={"name": "Match Shelter", "latitude": 15.01, "longitude": 15.0, "capacity": 50, "occupancy": 10, "resources": [], "needs_supported": ["medical", "food", "power"], "region": "cluster"})
    assert s1.status_code == 201, s1.text
    await client.post("/api/v1/shelters", json={"name": "Full Shelter", "latitude": 15.001, "longitude": 15.0, "capacity": 10, "occupancy": 10, "resources": [], "needs_supported": ["medical", "food"], "region": "cluster"})
    await client.post("/api/v1/shelters", json={"name": "Food Only Shelter", "latitude": 15.002, "longitude": 15.0, "capacity": 50, "occupancy": 0, "resources": [], "needs_supported": ["food"], "region": "cluster"})
    recs = await client.get(f"/api/v1/sos/{parent['id']}/recommendations")
    assert recs.status_code == 200
    names = [x["name"] for x in recs.json()]
    assert "Match Shelter" in names
    assert "Full Shelter" not in names and "Food Only Shelter" not in names
    match = [x for x in recs.json() if x["name"] == "Match Shelter"][0]
    assert match["distance_km"] > 0 and match["eta_minutes"] > 0
    assert match["available_capacity"] == 40


@pytest.mark.asyncio
async def test_assign_unit_and_telemetry_broadcast_mode(client):
    resp = await _login(client, RESP)
    r = await client.post("/api/v1/sos", json={"latitude": 70, "longitude": 70, "category": "Fire", "headcount": 1})
    tid = r.json()["id"]
    a = await client.patch(f"/api/v1/sos/{tid}/assign", json={"assigned_unit": "Unit-7"}, headers=_auth(resp["access_token"]))
    assert a.status_code == 200 and a.json()["assigned_unit"] == "Unit-7"
    t = await client.get("/api/v1/telemetry")
    assert t.status_code == 200
    assert t.json()["broadcast_mode"] in ("redis", "memory")
    assert "pod_count" in t.json() and "queue_depth" in t.json()
