"""
Rate limiting service.

Enforces:
  1. Concurrency cap  – max simultaneous WebSocket calls per user (Redis Set)
  2. Daily quota      – STT seconds / LLM tokens / TTS chars per user per day

Both checks are O(1) Redis operations; no DB hit on the hot path.
"""

from datetime import datetime, timezone
from enum import Enum

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.metrics import RATE_LIMIT_HITS
from app.db import redis_client as rc

logger = get_logger(__name__)


class LimitViolation(Enum):
    CONCURRENCY = "concurrency"
    QUOTA_STT = "quota_stt"
    QUOTA_LLM = "quota_llm"
    QUOTA_TTS = "quota_tts"


class RateLimitExceeded(Exception):
    def __init__(self, violation: LimitViolation, detail: str = ""):
        super().__init__(detail or violation.value)
        self.violation = violation


class RateLimiter:
    """Stateless service – all state lives in Redis."""

    def __init__(self) -> None:
        self._s = get_settings()

    # ── Concurrency ───────────────────────────────────────────────

    async def acquire_slot(self, user_id: int, session_id: str) -> None:
        """
        Reserve a concurrency slot.
        Raises RateLimitExceeded if user is already at cap.
        """
        count = await rc.increment_active_calls(user_id, session_id)
        cap = self._s.max_concurrent_calls_per_user

        if count > cap:
            # Roll back – we over-incremented
            await rc.decrement_active_calls(user_id, session_id)
            RATE_LIMIT_HITS.labels(limit_type="concurrency").inc()
            logger.warning(
                "concurrency_limit_exceeded",
                user_id=user_id,
                active=count,
                cap=cap,
            )
            raise RateLimitExceeded(
                LimitViolation.CONCURRENCY,
                f"Concurrency cap of {cap} reached (currently {count - 1} active)",
            )

        logger.debug("slot_acquired", user_id=user_id, active_calls=count)

    async def release_slot(self, user_id: int, session_id: str) -> None:
        remaining = await rc.decrement_active_calls(user_id, session_id)
        logger.debug("slot_released", user_id=user_id, remaining=remaining)

    # ── Quota ─────────────────────────────────────────────────────

    async def check_and_record_stt(self, user_id: int, seconds: float) -> None:
        new_val = await self._increment_quota(user_id, "stt_seconds", seconds)
        if new_val > self._s.max_daily_stt_seconds:
            RATE_LIMIT_HITS.labels(limit_type="quota_stt").inc()
            raise RateLimitExceeded(
                LimitViolation.QUOTA_STT,
                f"Daily STT quota exceeded ({new_val:.1f}s / {self._s.max_daily_stt_seconds}s)",
            )

    async def check_and_record_llm(self, user_id: int, tokens: int) -> None:
        new_val = await self._increment_quota(user_id, "llm_tokens", tokens)
        if new_val > self._s.max_daily_llm_tokens:
            RATE_LIMIT_HITS.labels(limit_type="quota_llm").inc()
            raise RateLimitExceeded(
                LimitViolation.QUOTA_LLM,
                f"Daily LLM quota exceeded ({new_val} / {self._s.max_daily_llm_tokens} tokens)",
            )

    async def check_and_record_tts(self, user_id: int, chars: int) -> None:
        new_val = await self._increment_quota(user_id, "tts_chars", chars)
        if new_val > self._s.max_daily_tts_chars:
            RATE_LIMIT_HITS.labels(limit_type="quota_tts").inc()
            raise RateLimitExceeded(
                LimitViolation.QUOTA_TTS,
                f"Daily TTS quota exceeded ({new_val} / {self._s.max_daily_tts_chars} chars)",
            )

    # ── Private ───────────────────────────────────────────────────

    async def _increment_quota(self, user_id: int, resource: str, amount: float) -> float:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return await rc.increment_quota(
            user_id=user_id,
            resource=resource,
            amount=amount,
            date_str=today,
            window_seconds=self._s.rate_limit_window_seconds,
        )


# Module-level singleton
rate_limiter = RateLimiter()
