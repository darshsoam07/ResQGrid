"""JWT authentication and RBAC dependencies.

Passwords are hashed with Argon2 (argon2-cffi). Access tokens are short
lived; refresh tokens are longer lived and carry ``type=refresh`` so they
cannot be used as access tokens.

Enforcement semantics (see README): a supplied Bearer token is ALWAYS
verified — invalid token 401, CITIZEN role on a responder endpoint 403.
When no token is supplied, responder endpoints are open only while
``AUTH_REQUIRED`` is false (local/test default, preserves the original
open command-centre behaviour and the pre-existing test suite); with
``AUTH_REQUIRED=true`` a missing token is a 401. A legacy ``X-Command-Key``
matching ``COMMAND_KEY`` also counts as ADMIN for broadcast compatibility.
"""
import os
from datetime import datetime, timedelta, timezone

import jwt as pyjwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .database import get_db
from .errors import ApiError
from .models import User

_hasher = PasswordHasher()

RESPONDER_ROLES = ("RESPONDER", "ADMIN")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, password)
    except (VerifyMismatchError, Exception):
        return False


def _auth_required() -> bool:
    # Read the env var dynamically so tests/deployments can toggle it
    # without rebuilding settings; fall back to the configured setting.
    env = os.getenv("AUTH_REQUIRED")
    if env is not None and env != "":
        return env.strip().lower() in ("1", "true", "yes", "on")
    return bool(get_settings().auth_required)


def create_token(user: User, token_type: str) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    if token_type == "access":
        exp = now + timedelta(minutes=settings.access_token_ttl_min)
    else:
        exp = now + timedelta(days=settings.refresh_token_ttl_days)
    payload = {"sub": user.id, "email": user.email, "role": user.role, "type": token_type, "iat": now, "exp": exp}
    return pyjwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def create_token_pair(user: User) -> dict:
    settings = get_settings()
    return {
        "access_token": create_token(user, "access"),
        "refresh_token": create_token(user, "refresh"),
        "token_type": "bearer",
        "expires_in": settings.access_token_ttl_min * 60,
    }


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
    return claims


async def _user_from_claims(db: AsyncSession, claims: dict) -> User:
    res = await db.execute(select(User).where(User.id == claims.get("sub")))
    user = res.scalar_one_or_none()
    if not user or not user.is_active:
        raise ApiError(401, "invalid_token", "Token subject is not an active user")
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
