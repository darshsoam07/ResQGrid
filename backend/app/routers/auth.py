from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import create_token_pair, decode_token, get_current_user, hash_password, verify_password
from ..database import get_db
from ..errors import ApiError
from ..models import AuditLog, User, UserRole
from ..schemas import LoginRequest, RefreshRequest, RegisterRequest, TokenOut, UserOut

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _token_out(user: User) -> dict:
    pair = create_token_pair(user)
    pair["user"] = UserOut.model_validate(user)
    return pair


@router.post("/register", response_model=TokenOut, status_code=201)
async def register(payload: RegisterRequest, request: Request, db: AsyncSession = Depends(get_db)):
    email = payload.email.strip().lower()
    res = await db.execute(select(User).where(User.email == email))
    if res.scalar_one_or_none():
        raise ApiError(409, "email_taken", "An account with this email already exists")
    role = UserRole.CITIZEN.value
    user = User(email=email, name=payload.name, hashed_password=hash_password(payload.password), role=role)
    db.add(user)
    db.add(AuditLog(actor=email, actor_id=None, action="user_registered", entity="user", entity_id=user.id,
                    detail=f"role={role}", request_id=getattr(request.state, "request_id", None)))
    await db.commit()
    await db.refresh(user)
    return _token_out(user)


@router.post("/login", response_model=TokenOut)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    email = payload.email.strip().lower()
    res = await db.execute(select(User).where(User.email == email))
    user = res.scalar_one_or_none()
    if not user or not user.is_active or not verify_password(payload.password, user.hashed_password):
        raise ApiError(401, "invalid_credentials", "Email or password is incorrect")
    return _token_out(user)


@router.post("/refresh", response_model=TokenOut)
async def refresh(payload: RefreshRequest, db: AsyncSession = Depends(get_db)):
    claims = decode_token(payload.refresh_token, "refresh")
    res = await db.execute(select(User).where(User.id == claims.get("sub")))
    user = res.scalar_one_or_none()
    if not user or not user.is_active:
        raise ApiError(401, "invalid_token", "Refresh token subject is not an active user")
    return _token_out(user)


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return user
