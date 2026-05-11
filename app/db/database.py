"""
Database engine, session factory, and lifecycle helpers.

Uses SQLAlchemy async engine with aiomysql driver.
Connection pool is sized via Settings to prevent DB exhaustion.
"""

from contextlib import asynccontextmanager
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import AsyncAdaptedQueuePool

from app.core.config import get_settings
from app.core.logging import get_logger
from app.models.orm import Base

logger = get_logger(__name__)

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        raise RuntimeError("Database engine not initialised – call init_db() first")
    return _engine


def get_session_factory() -> async_sessionmaker:
    global _session_factory
    if _session_factory is None:
        raise RuntimeError("Session factory not initialised – call init_db() first")
    return _session_factory


async def init_db() -> None:
    """Create engine, run DDL, and warm up the pool."""
    global _engine, _session_factory
    s = get_settings()

    _engine = create_async_engine(
        s.mysql_dsn,
        poolclass=AsyncAdaptedQueuePool,
        pool_size=s.mysql_pool_size,
        max_overflow=s.mysql_max_overflow,
        pool_timeout=s.mysql_pool_timeout,
        pool_recycle=s.mysql_pool_recycle,
        pool_pre_ping=True,          # detect stale connections
        echo=s.debug,
    )

    _session_factory = async_sessionmaker(
        _engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        autocommit=False,
    )

    # Create tables if they don't exist (idempotent)
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    logger.info("database_initialised", dsn=s.mysql_host)


async def close_db() -> None:
    global _engine
    if _engine:
        await _engine.dispose()
        _engine = None
        logger.info("database_connection_closed")


@asynccontextmanager
async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide a transactional database session."""
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


# FastAPI dependency
async def db_session_dep() -> AsyncGenerator[AsyncSession, None]:
    async with get_db_session() as session:
        yield session
