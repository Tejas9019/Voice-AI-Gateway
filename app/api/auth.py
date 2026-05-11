"""
Auth endpoints:
  POST /auth/register  – create a new user account
  POST /auth/token     – issue a JWT access token
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password, verify_password
from app.db.database import db_session_dep
from app.db.user_repo import UserRepository
from app.models.schemas import RegisterRequest, TokenRequest, TokenResponse, UserResponse

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user",
)
async def register(
    body: RegisterRequest,
    db: AsyncSession = Depends(db_session_dep),
):
    repo = UserRepository(db)

    if await repo.exists(username=body.username, email=body.email):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username or email already registered",
        )

    hashed = hash_password(body.password)
    user = await repo.create(
        username=body.username,
        email=body.email,
        hashed_password=hashed,
    )
    return user


@router.post(
    "/token",
    response_model=TokenResponse,
    summary="Obtain a JWT access token",
)
async def issue_token(
    body: TokenRequest,
    db: AsyncSession = Depends(db_session_dep),
):
    repo = UserRepository(db)
    user = await repo.get_by_username(body.username)

    if not user or not verify_password(body.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is deactivated",
        )

    s = get_settings()
    token = create_access_token(user.id, user.username)
    return TokenResponse(
        access_token=token,
        expires_in=s.jwt_access_token_expire_minutes * 60,
    )
