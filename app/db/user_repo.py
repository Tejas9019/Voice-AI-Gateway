"""
User repository.
All database operations for User and UsageRecord models.
No business logic here – only data access (Repository pattern).
"""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import User, UsageRecord
from app.core.logging import get_logger

logger = get_logger(__name__)


class UserRepository:

    def __init__(self, session: AsyncSession):
        self._session = session

    async def create(self, username: str, email: str, hashed_password: str) -> User:
        user = User(username=username, email=email, hashed_password=hashed_password)
        self._session.add(user)
        await self._session.flush()
        logger.info("user_created", user_id=user.id, username=username)
        return user

    async def get_by_id(self, user_id: int) -> Optional[User]:
        result = await self._session.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def get_by_username(self, username: str) -> Optional[User]:
        result = await self._session.execute(
            select(User).where(User.username == username)
        )
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> Optional[User]:
        result = await self._session.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    async def exists(self, username: str = "", email: str = "") -> bool:
        clauses = []
        if username:
            clauses.append(User.username == username)
        if email:
            clauses.append(User.email == email)
        if not clauses:
            return False
        from sqlalchemy import or_
        result = await self._session.execute(
            select(User.id).where(or_(*clauses)).limit(1)
        )
        return result.scalar_one_or_none() is not None
