"""
Redis client singleton.

Provides:
  - Concurrency cap (SETEX-based counter per user)
  - Daily quota tracking (INCRBY with TTL)
  - Helpers used by the rate-limiter service
"""

from typing import Optional
import redis.asyncio as aioredis
from redis.asyncio import Redis

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_redis: Optional[Redis] = None


async def get_redis() -> Redis:
    global _redis
    if _redis is None:
        raise RuntimeError("Redis not initialised – call init_redis() first")
    return _redis


async def init_redis() -> None:
    global _redis
    s = get_settings()
    _redis = aioredis.from_url(
        s.redis_url,
        encoding="utf-8",
        decode_responses=True,
        max_connections=s.redis_max_connections,
    )
    # Verify connectivity
    await _redis.ping()
    logger.info("redis_initialised", host=s.redis_host)


async def close_redis() -> None:
    global _redis
    if _redis:
        await _redis.aclose()
        _redis = None
        logger.info("redis_connection_closed")


# ── Key builders ──────────────────────────────────────────────────────────────

def _concurrency_key(user_id: int) -> str:
    return f"voice:concurrency:{user_id}"


def _quota_key(user_id: int, resource: str, date_str: str) -> str:
    return f"voice:quota:{user_id}:{resource}:{date_str}"


# ── Concurrency cap ───────────────────────────────────────────────────────────

async def increment_active_calls(user_id: int, session_id: str) -> int:
    """
    Track active call for user.
    Returns current active count AFTER increment.
    Uses a Redis Set so each session_id is idempotent.
    """
    r = await get_redis()
    key = _concurrency_key(user_id)
    await r.sadd(key, session_id)
    await r.expire(key, 3600)  # safety TTL
    count = await r.scard(key)
    return count


async def decrement_active_calls(user_id: int, session_id: str) -> int:
    """Remove session from active set. Returns remaining count."""
    r = await get_redis()
    key = _concurrency_key(user_id)
    await r.srem(key, session_id)
    count = await r.scard(key)
    return count


async def get_active_call_count(user_id: int) -> int:
    r = await get_redis()
    key = _concurrency_key(user_id)
    return await r.scard(key)


# ── Daily quota ───────────────────────────────────────────────────────────────

async def increment_quota(
    user_id: int,
    resource: str,
    amount: float,
    date_str: str,
    window_seconds: int,
) -> float:
    """
    Atomically increment a daily quota counter.
    Returns the new total after increment.
    """
    r = await get_redis()
    key = _quota_key(user_id, resource, date_str)
    # INCRBYFLOAT handles float resources (e.g. stt_seconds)
    new_val = await r.incrbyfloat(key, amount)
    if new_val == amount:
        # First write – set TTL
        await r.expire(key, window_seconds)
    return new_val


async def get_quota(user_id: int, resource: str, date_str: str) -> float:
    r = await get_redis()
    key = _quota_key(user_id, resource, date_str)
    val = await r.get(key)
    return float(val) if val else 0.0
