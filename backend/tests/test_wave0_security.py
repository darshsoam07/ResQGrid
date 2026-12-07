"""Wave 0 security hardening regression tests (FIX 01 through FIX 05)."""
import asyncio
import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.auth import hash_password
from app.config import INSECURE_DEMO_JWT_SECRET, Settings, get_settings
from app.database import AsyncSessionLocal
from app.models import SOSTicket, User
from app.services import compute_sos_payload_hash


SENSITIVE_PUBLIC_FIELDS = ("contact", "notes", "citizen_id", "idempotency_key", "idempotency_hash")
FORBIDDEN_RESPONDER_FIELDS = ("idempotency_key", "idempotency_hash")


async def _ensure_user(email: str, password: str, role: str) -> User:
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(User).where(User.email == email))
        user = res.scalar_one_or_none()
        if not user:
            user = User(email=email, name=role.title(), role=role, hashed_password=hash_password(password))
            db.add(user)
            await db.commit()
            await db.refresh(user)
        return user


async def _login_headers(client, email: str, password: str, role: str) -> dict:
    await _ensure_user(email, password, role)
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


# --- FIX 01: Registration privilege escalation ---


@pytest.mark.asyncio
async def test_register_defaults_to_citizen_and_rejects_privileged_roles(client):
    # 1. Register without role -> CITIZEN
    e1 = f"cit1-{uuid.uuid4().hex[:8]}@resqgrid.local"
    r1 = await client.post("/api/v1/auth/register", json={"email": e1, "password": "password123", "name": "C1"})
    assert r1.status_code == 201, r1.text
    assert r1.json()["user"]["role"] == "CITIZEN"

    # 2. Register attempting role=ADMIN -> cannot obtain ADMIN
    e2 = f"cit2-{uuid.uuid4().hex[:8]}@resqgrid.local"
    r2 = await client.post(
        "/api/v1/auth/register",
        json={"email": e2, "password": "password123", "name": "C2", "role": "ADMIN"},
    )
    assert r2.status_code == 201, r2.text
    assert r2.json()["user"]["role"] == "CITIZEN"

    # 3. Register attempting role=RESPONDER -> cannot obtain RESPONDER
    e3 = f"cit3-{uuid.uuid4().hex[:8]}@resqgrid.local"
    r3 = await client.post(
        "/api/v1/auth/register",
        json={"email": e3, "password": "password123", "name": "C3", "role": "RESPONDER"},
    )
    assert r3.status_code == 201, r3.text
    assert r3.json()["user"]["role"] == "CITIZEN"

    # 4. /auth/me with returned token confirms CITIZEN, and responder actions stay 403
    token = r2.json()["access_token"]
    me = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["role"] == "CITIZEN"

    sos = await client.post("/api/v1/sos", json={"latitude": 20.5, "longitude": 78.9, "category": "Flood", "headcount": 1})
    assert sos.status_code == 201
    denied = await client.patch(
        f"/api/v1/sos/{sos.json()['id']}/status",
        json={"status": "acknowledged"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert denied.status_code == 403


# --- FIX 02: Reject known JWT secret outside local ---


def test_jwt_secret_validation_by_environment(monkeypatch):
    try:
        # Local + demo secret -> permitted
        monkeypatch.setenv("ENVIRONMENT", "local")
        monkeypatch.setenv("JWT_SECRET", INSECURE_DEMO_JWT_SECRET)
        get_settings.cache_clear()
        s_local = get_settings()
        assert s_local.environment == "local"

        # Non-local + demo secret -> startup/config failure without leaking secret
        monkeypatch.setenv("ENVIRONMENT", "production")
        monkeypatch.setenv("JWT_SECRET", INSECURE_DEMO_JWT_SECRET)
        get_settings.cache_clear()
        with pytest.raises((ValidationError, ValueError)) as exc_info:
            get_settings()
        assert INSECURE_DEMO_JWT_SECRET not in str(exc_info.value)

        # Non-local + strong custom secret -> permitted
        monkeypatch.setenv("JWT_SECRET", "prod-secret-9f8e7d6c5b4a3210-strong-random-value")
        get_settings.cache_clear()
        s_prod = get_settings()
        assert s_prod.environment == "production"
    finally:
        get_settings.cache_clear()


# --- FIX 03: Protect victim information in SOS responses ---


@pytest.mark.asyncio
async def test_sos_victim_pii_sanitized_for_public_and_citizen_but_visible_to_responder(client):
    cit_hdr = await _login_headers(client, "w0-cit@resqgrid.local", "cit-pass-12345", "CITIZEN")
    resp_hdr = await _login_headers(client, "w0-resp@resqgrid.local", "resp-pass-12345", "RESPONDER")

    key = str(uuid.uuid4())
    create_res = await client.post(
        "/api/v1/sos",
        json={
            "latitude": 21.15,
            "longitude": 79.09,
            "category": "Medical",
            "headcount": 2,
            "contact": "+91-9876543210",
            "notes": "Diabetic patient trapped on 3rd floor",
            "region": "w0-pii",
        },
        headers={**cit_hdr, "Idempotency-Key": key},
    )
    assert create_res.status_code == 201, create_res.text
    created = create_res.json()
    tid = created["id"]
    for field in SENSITIVE_PUBLIC_FIELDS:
        assert field not in created

    # Anonymous GET list & detail omit all sensitive fields
    anon_list = await client.get("/api/v1/sos?region=w0-pii")
    assert anon_list.status_code == 200
    assert anon_list.json()
    for item in anon_list.json():
        for field in SENSITIVE_PUBLIC_FIELDS:
            assert field not in item

    anon_detail = await client.get(f"/api/v1/sos/{tid}")
    assert anon_detail.status_code == 200
    for field in SENSITIVE_PUBLIC_FIELDS:
        assert field not in anon_detail.json()

    # Citizen GET list & detail omit sensitive fields
    cit_list = await client.get("/api/v1/sos?region=w0-pii", headers=cit_hdr)
    assert cit_list.status_code == 200
    for item in cit_list.json():
        for field in SENSITIVE_PUBLIC_FIELDS:
            assert field not in item

    cit_detail = await client.get(f"/api/v1/sos/{tid}", headers=cit_hdr)
    assert cit_detail.status_code == 200
    for field in SENSITIVE_PUBLIC_FIELDS:
        assert field not in cit_detail.json()

    # Responder GET detail & list expose victim fields, excluding idempotency_key/hash
    resp_detail = await client.get(f"/api/v1/sos/{tid}", headers=resp_hdr)
    assert resp_detail.status_code == 200
    rdata = resp_detail.json()
    assert rdata["contact"] == "+91-9876543210"
    assert rdata["notes"] == "Diabetic patient trapped on 3rd floor"
    assert rdata["citizen_id"]
    for field in FORBIDDEN_RESPONDER_FIELDS:
        assert field not in rdata

    resp_patch = await client.patch(
        f"/api/v1/sos/{tid}/status",
        json={"status": "acknowledged"},
        headers=resp_hdr,
    )
    assert resp_patch.status_code == 200
    for field in FORBIDDEN_RESPONDER_FIELDS:
        assert field not in resp_patch.json()


# --- FIX 04: Correct idempotency replay behavior ---


@pytest.mark.asyncio
async def test_idempotency_payload_validation_conflicts_and_sanitized_replay(client):
    key1 = str(uuid.uuid4())
    base_payload = {
        "latitude": 22.57,
        "longitude": 88.36,
        "category": "Flood",
        "headcount": 4,
        "contact": "+91-9000011111",
        "notes": "Water rising",
        "required_needs": ["food", "medical"],
    }

    # 1. Initial creation -> 201
    r1 = await client.post("/api/v1/sos", json=base_payload, headers={"Idempotency-Key": key1})
    assert r1.status_code == 201, r1.text
    tid = r1.json()["id"]

    # Same key + equivalent canonical payload (different required_needs order) -> 200 replay, sanitized
    replay_payload = {**base_payload, "required_needs": ["medical", "food"]}
    r_rep = await client.post("/api/v1/sos", json=replay_payload, headers={"Idempotency-Key": key1})
    assert r_rep.status_code == 200, r_rep.text
    assert r_rep.json()["id"] == tid
    for field in SENSITIVE_PUBLIC_FIELDS:
        assert field not in r_rep.json()

    # 2. Same key + different category -> 409 idempotency_conflict
    r_cat = await client.post(
        "/api/v1/sos",
        json={**base_payload, "category": "Fire"},
        headers={"Idempotency-Key": key1},
    )
    assert r_cat.status_code == 409
    assert r_cat.json()["error"]["code"] == "idempotency_conflict"

    # 3. Same key + different coordinates -> 409 idempotency_conflict
    r_coord = await client.post(
        "/api/v1/sos",
        json={**base_payload, "latitude": 22.58},
        headers={"Idempotency-Key": key1},
    )
    assert r_coord.status_code == 409
    assert r_coord.json()["error"]["code"] == "idempotency_conflict"

    # 4. Different key -> independent record
    key2 = str(uuid.uuid4())
    r_diff = await client.post("/api/v1/sos", json=base_payload, headers={"Idempotency-Key": key2})
    assert r_diff.status_code == 201
    assert r_diff.json()["id"] != tid

    # 5. Authenticated citizen scope: another citizen reusing same key gets 409
    cit_a = await _login_headers(client, "w0-ida@resqgrid.local", "pass-a-12345", "CITIZEN")
    cit_b = await _login_headers(client, "w0-idb@resqgrid.local", "pass-b-12345", "CITIZEN")
    key_user = str(uuid.uuid4())
    ra = await client.post("/api/v1/sos", json=base_payload, headers={**cit_a, "Idempotency-Key": key_user})
    assert ra.status_code == 201
    rb = await client.post("/api/v1/sos", json=base_payload, headers={**cit_b, "Idempotency-Key": key_user})
    assert rb.status_code == 409
    assert rb.json()["error"]["code"] == "idempotency_conflict"


@pytest.mark.asyncio
async def test_idempotency_concurrent_duplicates_and_null_hash_fallback(client):
    key = str(uuid.uuid4())
    payload = {"latitude": 23.02, "longitude": 72.57, "category": "Trapped", "headcount": 2}

    results = await asyncio.gather(
        client.post("/api/v1/sos", json=payload, headers={"Idempotency-Key": key}),
        client.post("/api/v1/sos", json=payload, headers={"Idempotency-Key": key}),
    )
    statuses = sorted(r.status_code for r in results)
    assert statuses in ([200, 201], [200, 200])
    ids = {r.json()["id"] for r in results}
    assert len(ids) == 1

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(SOSTicket).where(SOSTicket.idempotency_key == key))).scalars().all()
        assert len(rows) == 1
        # Simulate a legacy pre-0003 row with NULL idempotency_hash
        rows[0].idempotency_hash = None
        await db.commit()

    replay = await client.post("/api/v1/sos", json=payload, headers={"Idempotency-Key": key})
    assert replay.status_code == 200
    assert replay.json()["id"] == next(iter(ids))

    conflict = await client.post(
        "/api/v1/sos",
        json={**payload, "category": "Flood"},
        headers={"Idempotency-Key": key},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"


# --- FIX 05: Harden CORS configuration ---


@pytest.mark.asyncio
async def test_cors_allows_vite_origin_and_rejects_foreign_origin(client):
    ok = await client.options(
        "/api/v1/sos",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert ok.headers.get("access-control-allow-credentials") == "true"

    bad = await client.options(
        "/api/v1/sos",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert "access-control-allow-origin" not in bad.headers


def test_cors_config_rejects_wildcard_and_empty_origins():
    with pytest.raises((ValidationError, ValueError)):
        Settings(_env_file=None, cors_origins="*")
    with pytest.raises((ValidationError, ValueError)):
        Settings(_env_file=None, cors_origins="http://localhost:5173, *")
    with pytest.raises((ValidationError, ValueError)):
        Settings(_env_file=None, cors_origins="   ")

    multi = Settings(_env_file=None, cors_origins="https://app.example.com, https://ops.example.com")
    assert multi.cors_origin_list == ["https://app.example.com", "https://ops.example.com"]
