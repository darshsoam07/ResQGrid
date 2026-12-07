"""Wave 1A regression tests: persistent sessions, refresh rotation,
reuse detection, concurrency, logout revocation, and legacy Wave 0 tokens."""
import asyncio
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import jwt as pyjwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from app.auth import hash_jti, hash_password
from app.config import get_settings
from app.database import AsyncSessionLocal
from app.main import _ws_authorized, app
from app.models import AuthSession, RefreshToken, User


async def _ensure_user(email: str, password: str, role: str = "CITIZEN") -> User:
    async with AsyncSessionLocal() as db:
        res = await db.execute(select(User).where(User.email == email))
        user = res.scalar_one_or_none()
        if not user:
            user = User(email=email, name="W1A", role=role, hashed_password=hash_password(password))
            db.add(user)
            await db.commit()
            await db.refresh(user)
        return user


def _decode_unverified_claims(token: str) -> dict:
    settings = get_settings()
    return pyjwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])


@pytest.mark.asyncio
async def test_login_and_register_create_session_families_and_no_raw_jwts(client):
    # Registration creates a session family and stores only hashed JTI
    email = f"w1a-reg-{uuid.uuid4().hex[:8]}@resqgrid.local"
    reg = await client.post("/api/v1/auth/register", json={"email": email, "password": "password123", "name": "Reg"})
    assert reg.status_code == 201, reg.text
    r_data = reg.json()
    r_claims = _decode_unverified_claims(r_data["refresh_token"])
    a_claims = _decode_unverified_claims(r_data["access_token"])
    assert r_claims["sid"] == a_claims["sid"]
    assert r_claims["jti"] and a_claims["jti"] and r_claims["jti"] != a_claims["jti"]

    async with AsyncSessionLocal() as db:
        sess = (await db.execute(select(AuthSession).where(AuthSession.id == r_claims["sid"]))).scalar_one()
        tok = (await db.execute(select(RefreshToken).where(RefreshToken.session_id == sess.id))).scalar_one()
        assert tok.token_jti_hash == hashlib.sha256(r_claims["jti"].encode()).hexdigest()
        assert r_data["refresh_token"] not in tok.token_jti_hash
        assert r_claims["jti"] != tok.token_jti_hash

    # Login creates a separate session family for the same user
    log = await client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})
    assert log.status_code == 200, log.text
    l_claims = _decode_unverified_claims(log.json()["refresh_token"])
    assert l_claims["sid"] != r_claims["sid"]


@pytest.mark.asyncio
async def test_refresh_rotation_reuse_revokes_family_but_keeps_other_session(client):
    email = f"w1a-rot-{uuid.uuid4().hex[:8]}@resqgrid.local"
    await _ensure_user(email, "password123", "RESPONDER")

    s1 = (await client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})).json()
    s2 = (await client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})).json()

    r1 = s1["refresh_token"]
    a1 = s1["access_token"]

    # Rotate R1 -> R2, A2
    rot = await client.post("/api/v1/auth/refresh", json={"refresh_token": r1})
    assert rot.status_code == 200, rot.text
    r2 = rot.json()["refresh_token"]
    a2 = rot.json()["access_token"]
    assert r2 != r1 and a2 != a1

    # Reusing already-consumed R1 revokes the entire session family
    reuse = await client.post("/api/v1/auth/refresh", json={"refresh_token": r1})
    assert reuse.status_code == 401
    assert reuse.json()["error"]["code"] == "token_reused"

    # Successor R2 is also unusable after family revocation
    r2_after = await client.post("/api/v1/auth/refresh", json={"refresh_token": r2})
    assert r2_after.status_code == 401

    # Access tokens A1 and A2 from that family are immediately rejected
    me_a1 = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {a1}"})
    me_a2 = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {a2}"})
    assert me_a1.status_code == 401 and me_a2.status_code == 401

    # Unrelated session S2 for the same user stays completely functional
    me_s2 = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {s2['access_token']}"})
    assert me_s2.status_code == 200
    rot_s2 = await client.post("/api/v1/auth/refresh", json={"refresh_token": s2["refresh_token"]})
    assert rot_s2.status_code == 200


@pytest.mark.asyncio
async def test_logout_revokes_only_current_session_and_supports_expired_access_token(client):
    email = f"w1a-out-{uuid.uuid4().hex[:8]}@resqgrid.local"
    user = await _ensure_user(email, "password123", "CITIZEN")

    s1 = (await client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})).json()
    s2 = (await client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})).json()

    # Logout S1 using Bearer access token
    out1 = await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {s1['access_token']}"},
    )
    assert out1.status_code == 200
    assert (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {s1['access_token']}"})).status_code == 401
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": s1["refresh_token"]})).status_code == 401

    # S2 remains active; test graceful logout with expired access token + refresh_token fallback
    s2_claims = _decode_unverified_claims(s2["access_token"])
    settings = get_settings()
    expired_access = pyjwt.encode(
        {
            "sub": user.id,
            "email": user.email,
            "role": user.role,
            "type": "access",
            "jti": "expired-jti",
            "sid": s2_claims["sid"],
            "iat": datetime.now(timezone.utc) - timedelta(hours=2),
            "exp": datetime.now(timezone.utc) - timedelta(hours=1),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    out2 = await client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": s2["refresh_token"]},
        headers={"Authorization": f"Bearer {expired_access}"},
    )
    assert out2.status_code == 200
    assert (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {s2['access_token']}"})).status_code == 401
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": s2["refresh_token"]})).status_code == 401


@pytest.mark.asyncio
async def test_rejected_invalid_expired_revoked_wrong_type_and_legacy_tokens(client):
    email = f"w1a-rej-{uuid.uuid4().hex[:8]}@resqgrid.local"
    user = await _ensure_user(email, "password123", "CITIZEN")
    settings = get_settings()

    tokens = (await client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})).json()
    claims = _decode_unverified_claims(tokens["refresh_token"])

    # Wrong token type: access token passed to /refresh
    wrong_type = await client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["access_token"]})
    assert wrong_type.status_code == 401

    # Expired refresh token
    exp_refresh = pyjwt.encode(
        {
            "sub": user.id,
            "email": user.email,
            "role": user.role,
            "type": "refresh",
            "jti": claims["jti"],
            "sid": claims["sid"],
            "iat": datetime.now(timezone.utc) - timedelta(days=10),
            "exp": datetime.now(timezone.utc) - timedelta(days=1),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": exp_refresh})).status_code == 401

    # Legacy Wave 0 tokens without jti/sid claims
    legacy_access = pyjwt.encode(
        {
            "sub": user.id,
            "email": user.email,
            "role": user.role,
            "type": "access",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    legacy_refresh = pyjwt.encode(
        {
            "sub": user.id,
            "email": user.email,
            "role": user.role,
            "type": "refresh",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(days=7),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )
    assert (await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {legacy_access}"})).status_code == 401
    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": legacy_refresh})).status_code == 401

    # Explicitly revoked refresh token record
    async with AsyncSessionLocal() as db:
        row = (
            await db.execute(select(RefreshToken).where(RefreshToken.token_jti_hash == hash_jti(claims["jti"])))
        ).scalar_one()
        row.revoked_at = datetime.now(timezone.utc)
        await db.commit()

    assert (await client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})).status_code == 401

    # Existing user can still sign in fresh afterward
    relogin = await client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})
    assert relogin.status_code == 200


@pytest.mark.asyncio
async def test_concurrent_refresh_attempts_with_separate_sessions_and_strict_revocation():
    email = f"w1a-conc-{uuid.uuid4().hex[:8]}@resqgrid.local"
    await _ensure_user(email, "password123", "RESPONDER")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c_init:
        login_res = await c_init.post("/api/v1/auth/login", json={"email": email, "password": "password123"})
        assert login_res.status_code == 200
        r1 = login_res.json()["refresh_token"]
        sid = _decode_unverified_claims(r1)["sid"]

    async def hit_refresh():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            return await c.post("/api/v1/auth/refresh", json={"refresh_token": r1})

    responses = await asyncio.gather(*(hit_refresh() for _ in range(4)))
    ok_res = [r for r in responses if r.status_code == 200]
    fail_res = [r for r in responses if r.status_code == 401]
    assert len(ok_res) == 1
    assert len(fail_res) == 3

    # Because concurrent duplicates attempted to reuse R1, the session family is now revoked:
    r2 = ok_res[0].json()["refresh_token"]
    a2 = ok_res[0].json()["access_token"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c_after:
        assert (await c_after.post("/api/v1/auth/refresh", json={"refresh_token": r2})).status_code == 401
        assert (await c_after.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {a2}"})).status_code == 401

    # Verify exactly 2 token rows exist in DB (R1 consumed, R2 minted once) and both are revoked
    async with AsyncSessionLocal() as db:
        sess = (await db.execute(select(AuthSession).where(AuthSession.id == sid))).scalar_one()
        assert sess.revoked_at is not None
        assert sess.revoked_reason == "refresh_token_reuse"
        toks = (await db.execute(select(RefreshToken).where(RefreshToken.session_id == sid))).scalars().all()
        assert len(toks) == 2
        assert all(t.revoked_at is not None for t in toks)


@pytest.mark.asyncio
async def test_failed_registration_leaves_no_orphaned_sessions_or_tokens(client, monkeypatch):
    email = f"w1a-orphan-{uuid.uuid4().hex[:8]}@resqgrid.local"

    # First register succeeds
    ok = await client.post("/api/v1/auth/register", json={"email": email, "password": "password123"})
    assert ok.status_code == 201
    user_id = ok.json()["user"]["id"]

    # Duplicate email fails (409) without creating extra sessions/tokens
    dup = await client.post("/api/v1/auth/register", json={"email": email, "password": "password123"})
    assert dup.status_code == 409

    # Simulate DB failure during token issuance on a fresh email -> rolls back User & tokens
    bad_email = f"w1a-boom-{uuid.uuid4().hex[:8]}@resqgrid.local"
    from app.routers import auth as auth_router

    async def boom(*_args, **_kwargs):
        raise RuntimeError("simulated DB failure")

    monkeypatch.setattr(auth_router, "issue_session_tokens", boom)
    with pytest.raises(RuntimeError, match="simulated DB failure"):
        await client.post("/api/v1/auth/register", json={"email": bad_email, "password": "password123"})

    async with AsyncSessionLocal() as db:
        assert (await db.execute(select(User).where(User.email == bad_email))).scalar_one_or_none() is None
        sessions = (await db.execute(select(AuthSession).where(AuthSession.user_id == user_id))).scalars().all()
        tokens = (await db.execute(select(RefreshToken).where(RefreshToken.user_id == user_id))).scalars().all()
        assert len(sessions) == 1 and len(tokens) == 1


@pytest.mark.asyncio
async def test_ws_rejects_revoked_session_token(client):
    email = f"w1a-ws-{uuid.uuid4().hex[:8]}@resqgrid.local"
    await _ensure_user(email, "password123", "RESPONDER")
    login = (await client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})).json()

    class DummyWS:
        def __init__(self, tok):
            self.query_params = {"token": tok}

    assert await _ws_authorized(DummyWS(login["access_token"])) is True
    await client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {login['access_token']}"})
    assert await _ws_authorized(DummyWS(login["access_token"])) is False
