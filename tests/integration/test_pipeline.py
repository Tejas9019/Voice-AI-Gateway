"""
Integration tests for the voice pipeline.
All external AI calls are mocked.
"""

import asyncio
import json
import pytest
from unittest.mock import AsyncMock, patch, MagicMock

from app.services.session_manager import SessionState
from app.services.pipeline import PipelineTask


def _make_state(user_id: int = 1, session_id: str = "test-session") -> SessionState:
    return SessionState(session_id=session_id, user_id=user_id, username="testuser")


class TestPipelineTask:

    @pytest.mark.asyncio
    async def test_pipeline_starts_and_stops(self):
        state = _make_state()
        send_binary = AsyncMock()
        send_json = AsyncMock()

        pipeline = PipelineTask(state, send_binary, send_json)
        await pipeline.start()
        await asyncio.sleep(0.05)
        await pipeline.stop()
        # Should complete without error

    @pytest.mark.asyncio
    async def test_push_audio_enqueues(self):
        state = _make_state()
        pipeline = PipelineTask(state, AsyncMock(), AsyncMock())
        await pipeline.start()

        pipeline.push_audio(b"\x00" * 100)
        assert pipeline._audio_queue.qsize() == 1

        await pipeline.stop()

    @pytest.mark.asyncio
    async def test_full_turn_updates_session_state(self):
        state = _make_state()
        send_binary = AsyncMock()
        sent_events = []

        async def capture_json(event):
            sent_events.append(event)

        pipeline = PipelineTask(state, send_binary, capture_json)

        with patch("app.services.pipeline._stt_transcribe", new_callable=AsyncMock) as mock_stt, \
             patch("app.services.pipeline._llm_complete", new_callable=AsyncMock) as mock_llm, \
             patch("app.services.pipeline._tts_synthesize", new_callable=AsyncMock) as mock_tts, \
             patch("app.services.pipeline.rate_limiter") as mock_rl:

            mock_stt.return_value = ("Hello world", 1.5)
            mock_llm.return_value = ("Hi there!", 50, 20, [])
            mock_tts.return_value = b"audio_bytes"
            mock_rl.check_and_record_stt = AsyncMock()
            mock_rl.check_and_record_llm = AsyncMock()
            mock_rl.check_and_record_tts = AsyncMock()

            await pipeline._process_turn(b"\x00" * 32000)

        assert state.turn_count == 1
        assert state.stt_seconds == pytest.approx(1.5)
        assert state.llm_input_tokens == 50
        assert state.llm_output_tokens == 20
        assert state.tts_chars == len("Hi there!")

        # Check events were sent
        event_types = [e.get("type") for e in sent_events]
        assert "transcript" in event_types
        assert "turn_complete" in event_types

    @pytest.mark.asyncio
    async def test_empty_transcript_skips_llm(self):
        state = _make_state()
        send_json = AsyncMock()

        pipeline = PipelineTask(state, AsyncMock(), send_json)

        with patch("app.services.pipeline._stt_transcribe", new_callable=AsyncMock) as mock_stt, \
             patch("app.services.pipeline._llm_complete", new_callable=AsyncMock) as mock_llm:

            mock_stt.return_value = ("   ", 0.5)  # empty transcript

            await pipeline._process_turn(b"\x00" * 100)

            mock_llm.assert_not_awaited()

        assert state.turn_count == 0

    @pytest.mark.asyncio
    async def test_circuit_breaker_error_sends_event(self):
        state = _make_state()
        sent_events = []

        async def capture_json(event):
            sent_events.append(event)

        pipeline = PipelineTask(state, AsyncMock(), capture_json)

        from app.core.circuit_breaker import CircuitBreakerError

        with patch("app.services.pipeline._stt_transcribe", new_callable=AsyncMock) as mock_stt:
            mock_stt.side_effect = CircuitBreakerError("deepgram")

            # Bypass circuit breaker to hit the error handler directly
            with patch.object(pipeline._stt_cb, "call", new_callable=AsyncMock) as mock_cb:
                mock_cb.side_effect = CircuitBreakerError("deepgram")
                await pipeline._process_turn(b"\x00" * 100)

        error_events = [e for e in sent_events if e.get("type") == "error"]
        assert len(error_events) == 1
        assert error_events[0]["code"] == "provider_unavailable"

    @pytest.mark.asyncio
    async def test_tool_call_play_audio_invoked(self):
        state = _make_state()
        send_binary = AsyncMock()
        send_json = AsyncMock()

        pipeline = PipelineTask(state, send_binary, send_json)

        import base64
        dummy_audio = base64.b64encode(b"\xDE\xAD\xBE\xEF").decode()

        tool_calls = [{
            "id": "call_1",
            "function": {
                "name": "play_audio",
                "arguments": json.dumps({"audio_base64": dummy_audio, "label": "test"}),
            }
        }]

        with patch("app.services.pipeline._stt_transcribe", new_callable=AsyncMock) as mock_stt, \
             patch("app.services.pipeline._llm_complete", new_callable=AsyncMock) as mock_llm, \
             patch("app.services.pipeline._tts_synthesize", new_callable=AsyncMock) as mock_tts, \
             patch("app.services.pipeline.rate_limiter") as mock_rl:

            mock_stt.return_value = ("Play a sound", 1.0)
            mock_llm.return_value = ("Playing now!", 30, 10, tool_calls)
            mock_tts.return_value = b"audio"
            mock_rl.check_and_record_stt = AsyncMock()
            mock_rl.check_and_record_llm = AsyncMock()
            mock_rl.check_and_record_tts = AsyncMock()

            await pipeline._process_turn(b"\x00" * 16000)

        # send_binary called at least twice: tool audio + TTS audio
        assert send_binary.await_count >= 2
