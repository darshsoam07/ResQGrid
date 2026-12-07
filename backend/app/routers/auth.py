import json

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import (
    _bearer_token,
    _user_from_claims,
    as_utc,
    build_token_pair,
    compute_refresh_expiry,
    decode_token,
    get_current_user,
    hash_jti,
    hash_password,
    issue_session_tokens,
    new_jti,
    revoke_session_family,
    verify_password,
)
from ..database import AsyncSessionLocal, get_db
from ..errors import ApiError
from ..models import AuditLog, AuthSession, RefreshToken, User, UserRole, utcnow
from ..rate_limit import check_auth_rate_limit
from ..schemas import LoginRequest, LogoutRequest, RefreshRequest, RegisterRequest, TokenOut, UserOut

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
_DUMMY_PASSWORD_HASH = hash_password("resqgrid-dummy-password-verification-only")


@router.post("/register", response_model=TokenOut, status_code=201)
async def register(payload: RegisterRequest, request: Request, db: AsyncSession = Depends(get_db)):
    await check_auth_rate_limit(request, scope="register")
    email = payload.email.strip().lower()
    res = await db.execute(select(User).where(User.email == email))
    if res.scalar_one_or_none():
        raise ApiError(409, "email_taken", "An account with this email already exists")
    role = UserRole.CITIZEN.value
    user = User(email=email, name=payload.name, hashed_password=hash_password(payload.password), role=role)
    db.add(user)
    await db.flush()
    db.add(
        AuditLog(
            actor=email,
            actor_id=user.id,
            action="user_registered",
            entity="user",
            entity_id=user.id,
            detail=f"role={role}",
            request_id=getattr(request.state, "request_id", None),
        )
    )
    try:
        pair = await issue_session_tokens(db, user)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    await db.refresh(user)
    pair["user"] = UserOut.model_validate(user)
    return pair


@router.post("/login", response_model=TokenOut)
async def login(payload: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    email = payload.email.strip().lower()
    await check_auth_rate_limit(request, scope="login", account_identifier=email)
    req_id = getattr(request.state, "request_id", None)
    res = await db.execute(select(User).where(User.email == email))
    user = res.scalar_one_or_none()
    if not user:
        verify_password(payload.password, _DUMMY_PASSWORD_HASH)
        db.add(
            AuditLog(
                actor="anonymous",
                action="login_failed",
                entity="auth",
                entity_id=None,
                detail=json.dumps({"reason": "invalid_credentials"}),
                actor_id=None,
                request_id=req_id,
            )
        )
        await db.commit()
        raise ApiError(401, "invalid_credentials", "Email or password is incorrect")
    if not user.is_active or not verify_password(payload.password, user.hashed_password):
        db.add(
            AuditLog(
                actor=user.email,
                action="login_failed",
                entity="auth",
                entity_id=user.id,
                detail=json.dumps({"reason": "inactive_user" if not user.is_active else "invalid_credentials"}),
                actor_id=user.id,
                request_id=req_id,
            )
        )
        await db.commit()
        raise ApiError(401, "invalid_credentials", "Email or password is incorrect")
    db.add(
        AuditLog(
            actor=user.email,
            action="login_succeeded",
            entity="auth",
            entity_id=user.id,
            detail=json.dumps({"role": user.role}),
            actor_id=user.id,
            request_id=req_id,
        )
    )
    try:
        pair = await issue_session_tokens(db, user)
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    pair["user"] = UserOut.model_validate(user)
    return pair


async def _persist_reuse_revocation(session_id: str) -> None:
    """Commit session-family revocation in a clean immediate transaction."""
    async with AsyncSessionLocal() as rev_db:
        is_sqlite = rev_db.get_bind().dialect.name == "sqlite"
        if is_sqlite:
            conn = await rev_db.connection(execution_options={"isolation_level": "AUTOCOMMIT"})
            await conn.exec_driver_sql("BEGIN IMMEDIATE")
            try:
                await revoke_session_family(rev_db, session_id, "refresh_token_reuse")
                await rev_db.flush()
                await conn.exec_driver_sql("COMMIT")
            except Exception:
                await conn.exec_driver_sql("ROLLBACK")
                await rev_db.rollback()
                raise
        else:
            await revoke_session_family(rev_db, session_id, "refresh_token_reuse")
            await rev_db.commit()


@router.post("/refresh", response_model=TokenOut)
async def refresh(payload: RefreshRequest, request: Request, db: AsyncSession = Depends(get_db)):
    await check_auth_rate_limit(request, scope="refresh")
    claims = decode_token(payload.refresh_token, "refresh")
    user_id = claims["sub"]
    session_id = claims["sid"]
    await check_auth_rate_limit(request, scope="refresh", session_id=session_id)
    jti_hash = hash_jti(claims["jti"])
    now = utcnow()

    is_sqlite = db.get_bind().dialect.name == "sqlite"
    sqlite_conn = None
    if is_sqlite:
        # Execute BEGIN IMMEDIATE as the very first DB statement before any SELECT
        # to eliminate SHARED -> RESERVED transaction-upgrade deadlocks.
        sqlite_conn = await db.connection(execution_options={"isolation_level": "AUTOCOMMIT"})
        await sqlite_conn.exec_driver_sql("BEGIN IMMEDIATE")

    async def _finish_commit():
        await db.flush()
        if sqlite_conn is not None:
            await sqlite_conn.exec_driver_sql("COMMIT")
        else:
            await db.commit()

    async def _finish_rollback():
        if sqlite_conn is not None:
            try:
                await sqlite_conn.exec_driver_sql("ROLLBACK")
            except Exception:
                pass
        await db.rollback()

    try:
        tok_q = select(RefreshToken).where(RefreshToken.token_jti_hash == jti_hash)
        sess_q = select(AuthSession).where(AuthSession.id == session_id)
        if not is_sqlite:
            tok_q = tok_q.with_for_update()
            sess_q = sess_q.with_for_update()

        token_row = (await db.execute(tok_q)).scalar_one_or_none()
        if not token_row or token_row.user_id != user_id or token_row.session_id != session_id:
            await _finish_rollback()
            raise ApiError(401, "invalid_token", "Refresh token is not recognized")

        session = (await db.execute(sess_q)).scalar_one_or_none()
        if not session or session.user_id != user_id:
            await _finish_rollback()
            raise ApiError(401, "invalid_token", "Refresh session does not exist")

        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
        if not user or not user.is_active:
            await revoke_session_family(db, session_id, "user_inactive", now=now)
            await _finish_commit()
            raise ApiError(401, "invalid_token", "Refresh token subject is not an active user")

        if session.revoked_at is not None:
            await _finish_rollback()
            raise ApiError(401, "session_revoked", "Session has been revoked")

        if token_row.consumed_at is not None:
            # Strict reuse detection: revoke the entire session family and commit it.
            await revoke_session_family(db, session_id, "refresh_token_reuse", now=now)
            db.add(
                AuditLog(
                    actor=str(claims.get("sub") or "system"),
                    action="refresh_token_reuse_revoked",
                    entity="auth_session",
                    entity_id=session_id,
                    detail=json.dumps({"reason": "refresh_token_reuse"}),
                    actor_id=claims.get("sub"),
                    request_id=getattr(request.state, "request_id", None),
                )
            )
            await _finish_commit()
            raise ApiError(401, "token_reused", "Refresh token reuse detected; session revoked")

        if token_row.revoked_at is not None:
            await _finish_rollback()
            raise ApiError(401, "invalid_token", "Refresh token has been revoked")

        if as_utc(token_row.expires_at) <= now or as_utc(session.expires_at) <= now:
            await _finish_rollback()
            raise ApiError(401, "token_expired", "Refresh token or session has expired")

        if session.absolute_expires_at is not None and as_utc(session.absolute_expires_at) <= now:
            await _finish_rollback()
            raise ApiError(401, "token_expired", "Session has reached its maximum lifetime")

        next_jti = new_jti()
        next_jti_hash = hash_jti(next_jti)
        next_exp = compute_refresh_expiry(now, absolute_expires_at=session.absolute_expires_at)

        consume_res = await db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.id == token_row.id,
                RefreshToken.consumed_at.is_(None),
                RefreshToken.revoked_at.is_(None),
            )
            .values(consumed_at=now, replaced_by_jti_hash=next_jti_hash)
        )
        if consume_res.rowcount != 1:
            await _finish_rollback()
            await _persist_reuse_revocation(session_id)
            raise ApiError(401, "token_reused", "Refresh token reuse detected; session revoked")

        session.expires_at = next_exp
        next_token = RefreshToken(
            token_jti_hash=next_jti_hash,
            user_id=user.id,
            session_id=session.id,
            issued_at=now,
            expires_at=next_exp,
        )
        db.add(next_token)
        await _finish_commit()
    except ApiError:
        raise
    except Exception:
        await _finish_rollback()
        raise

    pair = build_token_pair(
        user,
        session_id=session.id,
        refresh_jti=next_jti,
        refresh_expires_at=next_exp,
    )
    pair["user"] = UserOut.model_validate(user)
    return pair


@router.post("/logout")
async def logout(
    request: Request,
    payload: LogoutRequest | None = Body(default=None),
    db: AsyncSession = Depends(get_db),
):
    session_id = None
    actor_id = None
    token = _bearer_token(request)
    if token:
        try:
            claims = decode_token(token, "access")
            await _user_from_claims(db, claims)
            session_id = claims["sid"]
            actor_id = claims.get("sub")
        except ApiError:
            if not (payload and payload.refresh_token):
                raise

    if session_id is None and payload and payload.refresh_token:
        r_claims = decode_token(payload.refresh_token, "refresh")
        jti_hash = hash_jti(r_claims["jti"])
        row = (
            await db.execute(select(RefreshToken).where(RefreshToken.token_jti_hash == jti_hash))
        ).scalar_one_or_none()
        if not row or row.user_id != r_claims["sub"] or row.session_id != r_claims["sid"]:
            raise ApiError(401, "invalid_token", "Refresh token is not recognized")
        session_id = r_claims["sid"]
        actor_id = r_claims.get("sub")

    if session_id is None:
        raise ApiError(401, "unauthorized", "Authentication required")

    await revoke_session_family(db, session_id, "logout")
    db.add(
        AuditLog(
            actor=str(actor_id or "system"),
            action="session_logout",
            entity="auth_session",
            entity_id=session_id,
            detail=json.dumps({"reason": "logout"}),
            actor_id=actor_id,
            request_id=getattr(request.state, "request_id", None),
        )
    )
    await db.commit()
    return {"status": "logged_out"}


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return user
