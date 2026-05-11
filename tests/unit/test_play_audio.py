"""
Unit tests for the play_audio tool handler.
"""

import base64
import json
import pytest
from unittest.mock import AsyncMock, call

from app.tools.play_audio import handle_play_audio, AUDIO_FRAME_MAGIC


class TestHandlePlayAudio:

    @pytest.mark.asyncio
    async def test_base64_audio_sends_binary_frame(self):
        raw = b"\x00\x01\x02\x03"
        b64 = base64.b64encode(raw).decode()
        send_binary = AsyncMock()

        result_str = await handle_play_audio(
            {"audio_base64": b64, "label": "test"},
            send_binary,
            session_id="sess-1",
        )

        result = json.loads(result_str)
        assert result["success"] is True
        assert result["bytes_sent"] == len(raw)

        send_binary.assert_awaited_once()
        frame = send_binary.call_args[0][0]
        assert frame[:2] == AUDIO_FRAME_MAGIC
        assert frame[2:] == raw

    @pytest.mark.asyncio
    async def test_url_audio_sends_url_frame(self):
        send_binary = AsyncMock()
        url = "https://example.com/chime.wav"

        result_str = await handle_play_audio(
            {"audio_url": url, "label": "chime"},
            send_binary,
            session_id="sess-1",
        )

        result = json.loads(result_str)
        assert result["success"] is True
        assert result["url"] == url

        frame = send_binary.call_args[0][0]
        assert frame[:2] == AUDIO_FRAME_MAGIC
        payload = json.loads(frame[2:].decode("utf-8"))
        assert payload["type"] == "play_audio_url"
        assert payload["url"] == url

    @pytest.mark.asyncio
    async def test_no_audio_returns_error(self):
        send_binary = AsyncMock()

        result_str = await handle_play_audio({}, send_binary, session_id="sess-1")
        result = json.loads(result_str)

        assert result["success"] is False
        send_binary.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_invalid_base64_returns_error(self):
        send_binary = AsyncMock()

        result_str = await handle_play_audio(
            {"audio_base64": "!!!not-valid-base64!!!"},
            send_binary,
            session_id="sess-1",
        )
        result = json.loads(result_str)

        assert result["success"] is False
        assert "Invalid base64" in result["error"]
        send_binary.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_base64_takes_precedence_over_url(self):
        """When both are supplied, base64 wins."""
        raw = b"\xDE\xAD\xBE\xEF"
        b64 = base64.b64encode(raw).decode()
        send_binary = AsyncMock()

        result_str = await handle_play_audio(
            {"audio_base64": b64, "audio_url": "https://example.com/x.wav"},
            send_binary,
            session_id="sess-1",
        )
        result = json.loads(result_str)
        assert result["success"] is True
        assert "bytes_sent" in result  # base64 path taken
