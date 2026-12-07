"""JWT authentication, session-family tracking, and RBAC dependencies.

Passwords are hashed with Argon2 (argon2-cffi). Access tokens are short
lived and bound to an active ``AuthSession`` (`sid`); refresh tokens carry
``type=refresh`` plus a cryptographically random `jti` stored only as a
SHA-256 hash in `refresh_tokens`.

Enforcement semantics (see README): a supplied Bearer token is ALWAYS
verified — invalid, expired, legacy (no sid/jti), or revoked-session tokens
receive 401; CITIZEN role on a responder endpoint receives 403.
When no token is supplied, responder endpoints are open only while
``AUTH_REQUIRED`` is false (legacy local/test compatibility); with
``AUTH_REQUIRED=true`` (fail-closed default) a missing token is 401.
"""
import hashlib
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt as pyjwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, Header, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .database import get_db
from .errors import ApiError
from .models import AuthSession, RefreshToken, User, utcnow

_hasher = PasswordHasher()

RESPONDER_ROLES = ("RESPONDER", "ADMIN")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, password)
    except (VerifyMismatchError, Exception):
        return False


def new_jti() -> str:
    return secrets.token_urlsafe(32)


def hash_jti(jti: str) -> str:
    return hashlib.sha256(jti.encode("utf-8")).hexdigest()


def as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _auth_required() -> bool:
    # Read the env var dynamically so tests/deployments can toggle it
    # without rebuilding settings; fall back to the configured setting.
    env = os.getenv("AUTH_REQUIRED")
    if env is not None and env != "":
        return env.strip().lower() in ("1", "true", "yes", "on")
    return bool(get_settings().auth_required)


def compute_refresh_expiry(now: datetime, *, absolute_expires_at: datetime | None = None) -> datetime:
    settings = get_settings()
    exp = now + timedelta(days=settings.refresh_token_ttl_days)
    if absolute_expires_at is not None:
        abs_utc = as_utc(absolute_expires_at)
        if abs_utc < exp:
            return abs_utc
    return exp


def create_token(
    user: User,
    token_type: str,
    *,
    session_id: str,
    jti: str | None = None,
    expires_at: datetime | None = None,
) -> tuple[str, str, datetime]:
    settings = get_settings()
    now = utcnow()
    token_jti = jti or new_jti()
    if expires_at is not None:
        exp = expires_at
    elif token_type == "access":
        exp = now + timedelta(minutes=settings.access_token_ttl_min)
    else:
        exp = now + timedelta(days=settings.refresh_token_ttl_days)
    payload = {
        "sub": user.id,
        "email": user.email,
        "role": user.role,
        "type": token_type,
        "jti": token_jti,
        "sid": session_id,
        "iat": now,
        "exp": exp,
    }
    encoded = pyjwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return encoded, token_jti, exp


def build_token_pair(
    user: User,
    *,
    session_id: str,
    refresh_jti: str,
    refresh_expires_at: datetime,
) -> dict:
    settings = get_settings()
    access_token, _, _ = create_token(user, "access", session_id=session_id)
    refresh_token, _, _ = create_token(
        user,
        "refresh",
        session_id=session_id,
        jti=refresh_jti,
        expires_at=refresh_expires_at,
    )
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": settings.access_token_ttl_min * 60,
    }


async def issue_session_tokens(db: AsyncSession, user: User) -> dict:
    """Create a new AuthSession family and persist its initial hashed refresh JTI."""
    settings = get_settings()
    now = utcnow()
    session_id = str(uuid.uuid4())
    abs_exp = (
        now + timedelta(days=settings.session_max_lifetime_days)
        if settings.session_max_lifetime_days > 0
        else None
    )
    refresh_exp = compute_refresh_expiry(now, absolute_expires_at=abs_exp)
    refresh_jti = new_jti()

    session = AuthSession(
        id=session_id,
        user_id=user.id,
        created_at=now,
        expires_at=refresh_exp,
        absolute_expires_at=abs_exp,
    )
    token_row = RefreshToken(
        token_jti_hash=hash_jti(refresh_jti),
        user_id=user.id,
        session_id=session_id,
        issued_at=now,
        expires_at=refresh_exp,
    )
    db.add(session)
    db.add(token_row)
    await db.flush()
    return build_token_pair(
        user,
        session_id=session_id,
        refresh_jti=refresh_jti,
        refresh_expires_at=refresh_exp,
    )


async def revoke_session_family(
    db: AsyncSession,
    session_id: str,
    reason: str,
    *,
    now: datetime | None = None,
) -> None:
    ts = now or utcnow()
    await db.execute(
        update(AuthSession)
        .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=ts, revoked_reason=reason)
    )
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.session_id == session_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=ts)
    )


def decode_token(token: str, expected_type: str = "access") -> dict:
    settings = get_settings()
    try:
        claims = pyjwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except pyjwt.ExpiredSignatureError:
        raise ApiError(401, "token_expired", "Token has expired")
    except pyjwt.InvalidTokenError:
        raise ApiError(401, "invalid_token", "Invalid authentication token")
    if claims.get("type") != expected_type:
        raise ApiError(401, "invalid_token", f"Expected a {expected_type} token")
    if not claims.get("sub") or not claims.get("jti") or not claims.get("sid"):
        raise ApiError(401, "invalid_token", "Token missing required session claims")
    return claims


async def validate_active_session(db: AsyncSession, *, session_id: str, user_id: str) -> AuthSession:
    res = await db.execute(
        select(AuthSession).where(
            AuthSession.id == session_id,
            AuthSession.user_id == user_id,
        )
    )
    session = res.scalar_one_or_none()
    if not session or session.revoked_at is not None:
        raise ApiError(401, "session_revoked", "Session has been revoked")
    now = utcnow()
    if as_utc(session.expires_at) <= now:
        raise ApiError(401, "token_expired", "Session has expired")
    if session.absolute_expires_at is not None and as_utc(session.absolute_expires_at) <= now:
        raise ApiError(401, "token_expired", "Session has reached its maximum lifetime")
    return session


async def _user_from_claims(db: AsyncSession, claims: dict) -> User:
    res = await db.execute(select(User).where(User.id == claims.get("sub")))
    user = res.scalar_one_or_none()
    if not user or not user.is_active:
        raise ApiError(401, "invalid_token", "Token subject is not an active user")
    await validate_active_session(db, session_id=claims["sid"], user_id=user.id)
    return user


def _bearer_token(request: Request) -> str | None:
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


async def get_optional_user(request: Request, db: AsyncSession = Depends(get_db)) -> User | None:
    """Return the authenticated user if a token is present (verifying it),
    else None. Used on public endpoints like POST /sos."""
    token = _bearer_token(request)
    if not token:
        return None
    claims = decode_token(token, "access")
    return await _user_from_claims(db, claims)


async def get_current_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    token = _bearer_token(request)
    if not token:
        raise ApiError(401, "unauthorized", "Authentication required")
    claims = decode_token(token, "access")
    return await _user_from_claims(db, claims)


async def require_responder(
    request: Request,
    db: AsyncSession = Depends(get_db),
    x_command_key: str = Header(default=None),
) -> User | None:
    """Gate for responder/admin operations.

    Returns the acting User, or None in legacy open mode (no token and
    AUTH_REQUIRED off). Raises 401/403 per the semantics in the module
    docstring.
    """
    settings = get_settings()
    if settings.command_key and x_command_key and x_command_key == settings.command_key:
        return None  # legacy command key counts as an admin operator
    token = _bearer_token(request)
    if token:
        claims = decode_token(token, "access")
        user = await _user_from_claims(db, claims)
        if user.role not in RESPONDER_ROLES:
            raise ApiError(403, "forbidden", "Responder or admin role required", {"role": user.role})
        return user
    if _auth_required():
        raise ApiError(401, "unauthorized", "Authentication required")
    return None


def actor_label(user: User | None, fallback: str = "command") -> str:
    return user.email if user else fallback
