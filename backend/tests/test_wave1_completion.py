import asyncio
import json
import uuid

import pytest
from sqlalchemy import select
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.auth import hash_password
from app.config import get_settings
from app.database import AsyncSessionLocal
from app.main import app
from app.models import User
from app.redis_client import redis_wrapper
from app.ws import manager as ws_manager


async def _ensure_user(email: str, password: str, role: str) -> User:
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
        if user is None:
            user = User(email=email, name=role.title(), hashed_password=hash_password(password), role=role)
            db.add(user)
            await db.commit()
            await db.refresh(user)
        return user


async def _register_and_login_citizen(client, email: str, password: str = "StrongPass123!"):
    r = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "name": "Citizen User"},
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _login(client, email: str, password: str):
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password})


@pytest.mark.asyncio
async def test_auth_rate_limiting_and_dummy_password_check(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "auth_rate_limit_requests", 2)
    monkeypatch.setattr(settings, "auth_rate_limit_window_s", 60)
    redis_wrapper.fallback.counters.clear()

    # Unknown email still goes through Argon2 verification and returns 401 before 429 on 3rd attempt
    for _ in range(2):
        r = await _login(client, f"missing-{uuid.uuid4()}@resqgrid.local", "WrongPass123!")
        assert r.status_code == 401
        assert r.json()["error"]["code"] == "invalid_credentials"

    r3 = await _login(client, f"missing-{uuid.uuid4()}@resqgrid.local", "WrongPass123!")
    assert r3.status_code == 429
    body = r3.json()
    assert body["error"]["code"] == "rate_limited"
    assert body["error"]["details"]["retry_after_s"] == 60
    assert body["error"]["request_id"]

    # Register rate limit
    redis_wrapper.fallback.counters.clear()
    for i in range(2):
        r = await client.post(
            "/api/v1/auth/register",
            json={"email": f"rl-reg-{i}-{uuid.uuid4()}@resqgrid.local", "password": "StrongPass123!", "name": "RL"},
        )
        assert r.status_code == 201
    r_reg_3 = await client.post(
        "/api/v1/auth/register",
        json={"email": f"rl-reg-3-{uuid.uuid4()}@resqgrid.local", "password": "StrongPass123!", "name": "RL"},
    )
    assert r_reg_3.status_code == 429
    assert r_reg_3.json()["error"]["code"] == "rate_limited"

    # Refresh rate limit by session id
    redis_wrapper.fallback.counters.clear()
    tokens = await _register_and_login_citizen(client, f"rl-ref-{uuid.uuid4()}@resqgrid.local")
    ref = tokens["refresh_token"]
    r_ref1 = await client.post("/api/v1/auth/refresh", json={"refresh_token": ref})
    assert r_ref1.status_code == 200
    r_ref2 = await client.post("/api/v1/auth/refresh", json={"refresh_token": r_ref1.json()["refresh_token"]})
    assert r_ref2.status_code == 200
    r_ref3 = await client.post("/api/v1/auth/refresh", json={"refresh_token": r_ref2.json()["refresh_token"]})
    assert r_ref3.status_code == 429
    assert r_ref3.json()["error"]["code"] == "rate_limited"


@pytest.mark.asyncio
async def test_sql_pagination_and_query_validation(client):
    resp_email = f"w1-sql-{uuid.uuid4().hex[:8]}@resqgrid.local"
    await _ensure_user(resp_email, "ResponderPass123!", "RESPONDER")
    resp = await _login(client, resp_email, "ResponderPass123!")
    assert resp.status_code == 200
    r_headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}

    tag = uuid.uuid4().hex[:8]
    for i in range(2):
        r = await client.post(
            "/api/v1/shelters",
            json={
                "name": f"FoodOnly-{tag}-{i}",
                "latitude": 20.1 + i * 0.01,
                "longitude": 78.1,
                "capacity": 50,
                "occupancy": 0,
                "resources": ["food"],
                "needs_supported": ["food"],
                "region": f"reg-{tag}",
            },
            headers=r_headers,
        )
        assert r.status_code == 201
    for i in range(3):
        r = await client.post(
            "/api/v1/shelters",
            json={
                "name": f"MedHub-{tag}-{i}",
                "latitude": 20.2 + i * 0.01,
                "longitude": 78.2,
                "capacity": 50,
                "occupancy": 0,
                "resources": ["medical"],
                "needs_supported": ["medical"],
                "region": f"reg-{tag}",
            },
            headers=r_headers,
        )
        assert r.status_code == 201

    page1 = await client.get(f"/api/v1/shelters?region=reg-{tag}&need=medical&limit=2&offset=0")
    assert page1.status_code == 200
    assert [s["name"] for s in page1.json()] == [f"MedHub-{tag}-0", f"MedHub-{tag}-1"]

    page2 = await client.get(f"/api/v1/shelters?region=reg-{tag}&need=medical&limit=2&offset=2")
    assert page2.status_code == 200
    assert [s["name"] for s in page2.json()] == [f"MedHub-{tag}-2"]

    bad_lat = await client.get("/api/v1/sos?min_lat=30&max_lat=10")
    assert bad_lat.status_code == 422
    bad_lon = await client.get("/api/v1/sos?min_lon=80&max_lon=70")
    assert bad_lon.status_code == 422
    bad_sev = await client.get("/api/v1/sos?severity=bogus")
    assert bad_sev.status_code == 422
    bad_status = await client.get("/api/v1/sos?status=bogus")
    assert bad_status.status_code == 422


@pytest.mark.asyncio
async def test_sse_alert_stream_catchup_live_and_cleanup(client):
    resp_email = f"w1-sse-{uuid.uuid4().hex[:8]}@resqgrid.local"
    await _ensure_user(resp_email, "ResponderPass123!", "RESPONDER")
    resp = await _login(client, resp_email, "ResponderPass123!")
    assert resp.status_code == 200
    r_headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}

    a1 = await client.post(
        "/api/v1/alerts/broadcast",
        json={
            "title": "SSE Cursor Alert",
            "message": "Initial alert",
            "category": "Flood",
            "severity": "high",
            "latitude": 20.5,
            "longitude": 78.9,
            "radius_km": 10,
            "region": "sse-test",
        },
        headers=r_headers,
    )
    assert a1.status_code == 201
    cursor_id = a1.json()["id"]

    a2 = await client.post(
        "/api/v1/alerts/broadcast",
        json={
            "title": "SSE Catchup Alert",
            "message": "Missed while offline",
            "category": "Flood",
            "severity": "critical",
            "latitude": 20.5,
            "longitude": 78.9,
            "radius_km": 10,
            "region": "sse-test",
        },
        headers=r_headers,
    )
    assert a2.status_code == 201
    catchup_id = a2.json()["id"]

    initial_subs = len(ws_manager.sse_subscribers)
    from app.main import sse_stream

    class _DummyRequest:
        pass

    stream_resp = await sse_stream(_DummyRequest(), since=None, last_event_id=cursor_id)
    assert stream_resp.status_code == 200
    assert len(ws_manager.sse_subscribers) == initial_subs + 1

    received = []
    it = stream_resp.body_iterator
    try:
        # 1st chunk: connected, 2nd chunk: catch-up alert a2
        chunk1 = await asyncio.wait_for(it.__anext__(), timeout=2.0)
        assert "event: connected" in chunk1
        chunk2 = await asyncio.wait_for(it.__anext__(), timeout=2.0)
        for line in chunk2.splitlines():
            if line.startswith("data: "):
                received.append(json.loads(line[6:]))

        # Broadcast live alert while stream is active
        a3 = await client.post(
            "/api/v1/alerts/broadcast",
            json={
                "title": "SSE Live Alert",
                "message": "Live fan-out",
                "category": "Fire",
                "severity": "high",
                "latitude": 20.5,
                "longitude": 78.9,
                "radius_km": 10,
                "region": "sse-test",
            },
            headers=r_headers,
        )
        assert a3.status_code == 201
        chunk3 = await asyncio.wait_for(it.__anext__(), timeout=2.0)
        for line in chunk3.splitlines():
            if line.startswith("data: "):
                received.append(json.loads(line[6:]))
    finally:
        await it.aclose()

    assert received[0]["id"] == catchup_id
    assert received[1]["title"] == "SSE Live Alert"
    assert len(ws_manager.sse_subscribers) == initial_subs


@pytest.mark.asyncio
async def test_ws_responder_scope_rbac(client, monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    resp_email = f"w1-ws-{uuid.uuid4().hex[:8]}@resqgrid.local"
    await _ensure_user(resp_email, "ResponderPass123!", "RESPONDER")

    cit_tokens = await _register_and_login_citizen(client, f"ws-cit-{uuid.uuid4()}@resqgrid.local")
    cit_token = cit_tokens["access_token"]
    resp_login = await _login(client, resp_email, "ResponderPass123!")
    assert resp_login.status_code == 200
    resp_token = resp_login.json()["access_token"]

    def _run_ws_checks():
        with TestClient(app) as sync_client:
            with pytest.raises(WebSocketDisconnect) as exc_unauth:
                with sync_client.websocket_connect("/ws/alerts?scope=responder"):
                    pass
            assert exc_unauth.value.code == 4401

            with pytest.raises(WebSocketDisconnect) as exc_cit:
                with sync_client.websocket_connect(f"/ws/alerts?scope=responder&token={cit_token}"):
                    pass
            assert exc_cit.value.code == 4403

            with sync_client.websocket_connect(f"/ws/alerts?scope=responder&token={resp_token}") as ws:
                ws.send_text("pong")

    await asyncio.to_thread(_run_ws_checks)


@pytest.mark.asyncio
async def test_audit_api_rbac_filters_and_lifecycle_entries(client, monkeypatch):
    monkeypatch.setenv("AUTH_REQUIRED", "true")
    resp_email = f"w1-aud-{uuid.uuid4().hex[:8]}@resqgrid.local"
    await _ensure_user(resp_email, "ResponderPass123!", "RESPONDER")

    cit_tokens = await _register_and_login_citizen(client, f"audit-cit-{uuid.uuid4()}@resqgrid.local")
    cit_headers = {"Authorization": f"Bearer {cit_tokens['access_token']}"}

    assert (await client.get("/api/v1/audit")).status_code == 401
    assert (await client.get("/api/v1/audit", headers=cit_headers)).status_code == 403

    await _login(client, "nonexistent-audit@resqgrid.local", "WrongPass123!")
    await client.post("/api/v1/auth/logout", headers=cit_headers)

    resp = await _login(client, resp_email, "ResponderPass123!")
    assert resp.status_code == 200
    r_headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}

    sh = await client.post(
        "/api/v1/shelters",
        json={
            "name": "Audit Shelter",
            "latitude": 20.5,
            "longitude": 78.9,
            "capacity": 20,
            "occupancy": 2,
            "resources": ["food"],
            "region": "audit-reg",
        },
        headers=r_headers,
    )
    assert sh.status_code == 201
    sh_id = sh.json()["id"]
    occ = await client.patch(f"/api/v1/shelters/{sh_id}/occupancy", json={"delta": 3}, headers=r_headers)
    assert occ.status_code == 200

    audit_all = await client.get("/api/v1/audit?limit=50", headers=r_headers)
    assert audit_all.status_code == 200
    entries = audit_all.json()
    actions = {e["action"] for e in entries}
    assert {"login_succeeded", "login_failed", "session_logout", "shelter_created", "shelter_occupancy_updated"} <= actions
    serialized = json.dumps(entries)
    assert "StrongPass123!" not in serialized
    assert cit_tokens["refresh_token"] not in serialized

    shelter_only = await client.get("/api/v1/audit?entity=shelter&action=shelter_occupancy_updated", headers=r_headers)
    assert shelter_only.status_code == 200
    assert any(e["entity_id"] == sh_id and e["request_id"] for e in shelter_only.json())
