"""
Unit tests for SessionManager.
Pure in-memory, no external deps.
"""

import asyncio
import pytest

from app.services.session_manager import SessionManager, SessionState


class TestSessionManager:

    def setup_method(self):
        self.mgr = SessionManager()

    @pytest.mark.asyncio
    async def test_create_returns_state(self):
        state = await self.mgr.create(user_id=1, username="alice")
        assert isinstance(state, SessionState)
        assert state.user_id == 1
        assert state.username == "alice"
        assert state.session_id

    @pytest.mark.asyncio
    async def test_get_returns_state(self):
        state = await self.mgr.create(user_id=1, username="alice")
        fetched = await self.mgr.get(state.session_id)
        assert fetched is state

    @pytest.mark.asyncio
    async def test_get_unknown_returns_none(self):
        result = await self.mgr.get("nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_destroy_removes_session(self):
        state = await self.mgr.create(user_id=1, username="alice")
        sid = state.session_id
        destroyed = await self.mgr.destroy(sid)
        assert destroyed is state
        assert await self.mgr.get(sid) is None

    @pytest.mark.asyncio
    async def test_destroy_sets_cancel_event(self):
        state = await self.mgr.create(user_id=1, username="alice")
        assert not state.cancel_event.is_set()
        await self.mgr.destroy(state.session_id)
        assert state.cancel_event.is_set()

    @pytest.mark.asyncio
    async def test_active_count(self):
        await self.mgr.create(user_id=1, username="alice")
        await self.mgr.create(user_id=2, username="bob")
        assert self.mgr.active_count == 2

    @pytest.mark.asyncio
    async def test_list_by_user(self):
        await self.mgr.create(user_id=1, username="alice")
        await self.mgr.create(user_id=1, username="alice")
        await self.mgr.create(user_id=2, username="bob")

        alice_sessions = await self.mgr.list_by_user(1)
        assert len(alice_sessions) == 2
        assert all(s.user_id == 1 for s in alice_sessions)

    @pytest.mark.asyncio
    async def test_concurrent_creates_are_safe(self):
        async def create_session(uid: int):
            return await self.mgr.create(user_id=uid, username=f"user{uid}")

        states = await asyncio.gather(*[create_session(i) for i in range(50)])
        assert len({s.session_id for s in states}) == 50
        assert self.mgr.active_count == 50


class TestSessionState:

    def test_record_turn_accumulates(self):
        state = SessionState(session_id="abc", user_id=1, username="alice")
        state.record_turn(
            stt_seconds=2.0,
            llm_input_tokens=100,
            llm_output_tokens=50,
            tts_chars=200,
            cost_usd=0.01,
            e2e_latency_ms=1200.0,
        )
        state.record_turn(
            stt_seconds=1.0,
            llm_input_tokens=80,
            llm_output_tokens=40,
            tts_chars=150,
            cost_usd=0.008,
            e2e_latency_ms=900.0,
        )

        assert state.stt_seconds == pytest.approx(3.0)
        assert state.llm_input_tokens == 180
        assert state.llm_output_tokens == 90
        assert state.tts_chars == 350
        assert state.turn_count == 2
        assert state.avg_e2e_latency_ms == pytest.approx(1050.0)
        assert state.max_e2e_latency_ms == pytest.approx(1200.0)

    def test_to_summary_dict_keys(self):
        state = SessionState(session_id="abc", user_id=1, username="alice")
        d = state.to_summary_dict()
        expected = {
            "session_id", "user_id", "username", "elapsed_s",
            "turn_count", "stt_seconds", "llm_input_tokens",
            "llm_output_tokens", "tts_chars", "cost_usd",
            "avg_e2e_ms", "max_e2e_ms",
        }
        assert expected == set(d.keys())
