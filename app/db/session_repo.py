"""
Session repository.
Persists session and turn data to MySQL asynchronously.
"""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import Session as SessionORM, TurnRecord
from app.services.session_manager import SessionState
from app.core.cost import TurnCost
from app.core.logging import get_logger

logger = get_logger(__name__)


class SessionRepository:

    def __init__(self, session: AsyncSession):
        self._session = session

    async def create(
        self,
        state: SessionState,
        client_ip: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> SessionORM:
        db_session = SessionORM(
            session_id=state.session_id,
            user_id=state.user_id,
            client_ip=client_ip,
            user_agent=user_agent,
        )
        self._session.add(db_session)
        await self._session.flush()
        return db_session

    async def update_on_teardown(self, state: SessionState, reason: str) -> None:
        result = await self._session.execute(
            select(SessionORM).where(SessionORM.session_id == state.session_id)
        )
        db_session = result.scalar_one_or_none()
        if not db_session:
            return

        db_session.ended_at = datetime.now(timezone.utc)
        db_session.termination_reason = reason
        db_session.total_stt_seconds = state.stt_seconds
        db_session.total_llm_input_tokens = state.llm_input_tokens
        db_session.total_llm_output_tokens = state.llm_output_tokens
        db_session.total_tts_chars = state.tts_chars
        db_session.total_cost_usd = state.cost_usd
        db_session.turn_count = state.turn_count
        db_session.avg_e2e_latency_ms = state.avg_e2e_latency_ms
        db_session.max_e2e_latency_ms = state.max_e2e_latency_ms
        await self._session.flush()

    async def record_turn(
        self,
        session_id_str: str,
        turn_index: int,
        transcript: str,
        llm_response: str,
        stt_seconds: float,
        llm_input_tokens: int,
        llm_output_tokens: int,
        tts_chars: int,
        e2e_ms: float,
        stt_ms: float,
        llm_ms: float,
        tts_ms: float,
        cost: TurnCost,
    ) -> None:
        result = await self._session.execute(
            select(SessionORM).where(SessionORM.session_id == session_id_str)
        )
        db_session = result.scalar_one_or_none()
        if not db_session:
            return

        turn = TurnRecord(
            session_id=db_session.id,
            turn_index=turn_index,
            transcript=transcript[:2000] if transcript else None,
            llm_response_preview=llm_response[:512] if llm_response else None,
            stt_seconds=stt_seconds,
            llm_input_tokens=llm_input_tokens,
            llm_output_tokens=llm_output_tokens,
            tts_chars=tts_chars,
            e2e_latency_ms=e2e_ms,
            stt_latency_ms=stt_ms,
            llm_latency_ms=llm_ms,
            tts_latency_ms=tts_ms,
            cost_stt_usd=cost.stt_usd,
            cost_llm_usd=cost.llm_usd,
            cost_tts_usd=cost.tts_usd,
            cost_total_usd=cost.total_usd,
        )
        self._session.add(turn)
        await self._session.flush()
