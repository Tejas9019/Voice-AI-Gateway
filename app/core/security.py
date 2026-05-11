"""
JWT token utilities.

Responsibilities:
  - Issue access tokens (/token endpoint)
  - Validate Bearer tokens on WebSocket upgrade
"""

from datetime import datetime, timedelta, timezone
from typing import Optional

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.metrics import AUTH_FAILURES, AUTH_SUCCESSES

logger = get_logger(__name__)
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


# ── Token payload schema ──────────────────────────────────────────────────────

class TokenData:
    __slots__ = ("user_id", "username", "expires_at")

    def __init__(self, user_id: int, username: str, expires_at: datetime):
        self.user_id = user_id
        self.username = username
        self.expires_at = expires_at


# ── Password helpers ──────────────────────────────────────────────────────────

def hash_password(plain: str) -> str:
    return pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


# ── Token creation ────────────────────────────────────────────────────────────

def create_access_token(user_id: int, username: str) -> str:
    s = get_settings()
    expire = datetime.now(timezone.utc) + timedelta(minutes=s.jwt_access_token_expire_minutes)
    payload = {
        "sub": str(user_id),
        "username": username,
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    token = jwt.encode(payload, s.jwt_secret_key, algorithm=s.jwt_algorithm)
    logger.debug("jwt_token_created", user_id=user_id, username=username)
    return token


# ── Token validation ──────────────────────────────────────────────────────────

def decode_token(token: str) -> TokenData:
    """
    Decode and validate a JWT.
    Raises ValueError with a descriptive reason on any failure.
    """
    s = get_settings()
    try:
        payload = jwt.decode(token, s.jwt_secret_key, algorithms=[s.jwt_algorithm])
    except jwt.ExpiredSignatureError:
        AUTH_FAILURES.labels(reason="expired").inc()
        logger.warning("jwt_expired")
        raise ValueError("Token has expired")
    except JWTError as exc:
        AUTH_FAILURES.labels(reason="invalid").inc()
        logger.warning("jwt_invalid", error=str(exc))
        raise ValueError(f"Invalid token: {exc}")

    user_id_str: Optional[str] = payload.get("sub")
    username: Optional[str] = payload.get("username")
    exp = payload.get("exp")

    if not user_id_str or not username:
        AUTH_FAILURES.labels(reason="invalid").inc()
        raise ValueError("Token payload missing required fields")

    AUTH_SUCCESSES.inc()
    return TokenData(
        user_id=int(user_id_str),
        username=username,
        expires_at=datetime.fromtimestamp(exp, tz=timezone.utc),
    )
