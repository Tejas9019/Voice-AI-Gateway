"""
SessionManager

Responsibilities:
  - Create / look up / destroy sessions keyed by session_id
  - Track in-memory usage stats per session (fast path; persisted async to DB)
  - Thread-safe via asyncio.Lock

DRY: all session state lives in SessionState; nothing is duplicated elsewhere.
"""

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Optional

from app.core.logging import get_logger
from app.core.metrics import ACTIVE_SESSIONS, SESSIONS_CREATED, SESSIONS_TERMINATED

logger = get_logger(__name__)


@dataclass
class SessionState:
    """All mutable state for one active session."""

    session_id: str
    user_id: int
    username: str
    started_at: float = field(default_factory=time.monotonic)

    # Usage accumulators (updated per turn)
    stt_seconds: float = 0.0
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0
    tts_chars: int = 0
    cost_usd: float = 0.0
    turn_count: int = 0

    # Latency tracking
    e2e_latencies_ms: list[float] = field(default_factory=list)

    # Pipeline task handle (set after pipeline start)
    pipeline_task: Optional[object] = None

    # Cancel event for graceful teardown
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def elapsed_seconds(self) -> float:
        return time.monotonic() - self.started_at

    @property
    def avg_e2e_latency_ms(self) -> Optional[float]:
        if not self.e2e_latencies_ms:
            return None
        return sum(self.e2e_latencies_ms) / len(self.e2e_latencies_ms)

    @property
    def max_e2e_latency_ms(self) -> Optional[float]:
        if not self.e2e_latencies_ms:
            return None
        return max(self.e2e_latencies_ms)

    def record_turn(
        self,
        stt_seconds: float,
        llm_input_tokens: int,
        llm_output_tokens: int,
        tts_chars: int,
        cost_usd: float,
        e2e_latency_ms: float,
    ) -> None:
        self.stt_seconds += stt_seconds
        self.llm_input_tokens += llm_input_tokens
        self.llm_output_tokens += llm_output_tokens
        self.tts_chars += tts_chars
        self.cost_usd += cost_usd
        self.turn_count += 1
        self.e2e_latencies_ms.append(e2e_latency_ms)

    def to_summary_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "user_id": self.user_id,
            "username": self.username,
            "elapsed_s": round(self.elapsed_seconds, 2),
            "turn_count": self.turn_count,
            "stt_seconds": round(self.stt_seconds, 3),
            "llm_input_tokens": self.llm_input_tokens,
            "llm_output_tokens": self.llm_output_tokens,
            "tts_chars": self.tts_chars,
            "cost_usd": round(self.cost_usd, 8),
            "avg_e2e_ms": round(self.avg_e2e_latency_ms or 0, 2),
            "max_e2e_ms": round(self.max_e2e_latency_ms or 0, 2),
        }


class SessionManager:
    """
    Singleton in-memory session store.
    All mutations are protected by an asyncio.Lock.
    """

    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._lock = asyncio.Lock()

    async def create(self, user_id: int, username: str) -> SessionState:
        session_id = str(uuid.uuid4())
        state = SessionState(
            session_id=session_id,
            user_id=user_id,
            username=username,
        )
        async with self._lock:
            self._sessions[session_id] = state

        SESSIONS_CREATED.inc()
        ACTIVE_SESSIONS.labels(user_id=str(user_id)).inc()
        logger.info("session_created", session_id=session_id, user_id=user_id)
        return state

    async def get(self, session_id: str) -> Optional[SessionState]:
        async with self._lock:
            return self._sessions.get(session_id)

    async def destroy(self, session_id: str, reason: str = "normal") -> Optional[SessionState]:
        async with self._lock:
            state = self._sessions.pop(session_id, None)

        if state:
            ACTIVE_SESSIONS.labels(user_id=str(state.user_id)).dec()
            SESSIONS_TERMINATED.labels(reason=reason).inc()
            state.cancel_event.set()
            logger.info(
                "session_destroyed",
                **state.to_summary_dict(),
                reason=reason,
            )
        return state

    async def list_by_user(self, user_id: int) -> list[SessionState]:
        async with self._lock:
            return [s for s in self._sessions.values() if s.user_id == user_id]

    @property
    def active_count(self) -> int:
        return len(self._sessions)

    async def get_all_summaries(self) -> list[dict]:
        async with self._lock:
            return [s.to_summary_dict() for s in self._sessions.values()]


# Application-wide singleton
session_manager = SessionManager()
