"""
Play Audio tool.

Registered as an LLM function-calling tool.
When the LLM calls play_audio, this handler:
  1. Receives the audio URL / base64 payload
  2. Immediately sends binary WebSocket frames to the client
  3. Returns a tool result back to the LLM context

Keeps to SRP: only audio dispatch, no side-effects on session state.
"""

import base64
import json
from typing import Callable, Awaitable

from app.core.logging import get_logger

logger = get_logger(__name__)

# Tool schema exposed to the LLM
PLAY_AUDIO_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "play_audio",
        "description": (
            "Play an audio clip to the user. "
            "Use this to play sound effects, music stings, or pre-recorded messages. "
            "Provide either a URL or base64-encoded PCM/WAV data."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "audio_url": {
                    "type": "string",
                    "description": "HTTPS URL pointing to a WAV/MP3 file (max 5MB)",
                },
                "audio_base64": {
                    "type": "string",
                    "description": "Base64-encoded raw audio bytes (WAV/PCM, 16-bit mono 16kHz)",
                },
                "label": {
                    "type": "string",
                    "description": "Human-readable label for logging (e.g. 'welcome_chime')",
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    },
}

# Binary frame header to identify audio frames on the client
AUDIO_FRAME_MAGIC = b"\xAD\x10"  # 2-byte magic for voice-AI audio frames


SendBinaryFn = Callable[[bytes], Awaitable[None]]


async def handle_play_audio(
    tool_call_args: dict,
    send_binary: SendBinaryFn,
    session_id: str,
) -> str:
    """
    Execute the play_audio tool call.

    Args:
        tool_call_args: Parsed JSON arguments from the LLM.
        send_binary: Async callback that sends bytes over the WebSocket.
        session_id: For logging context.

    Returns:
        JSON string tool result consumed by the LLM.
    """
    label = tool_call_args.get("label", "audio_clip")
    audio_url: str | None = tool_call_args.get("audio_url")
    audio_b64: str | None = tool_call_args.get("audio_base64")

    logger.info("play_audio_tool_called", session_id=session_id, label=label)

    if audio_b64:
        try:
            raw_audio = base64.b64decode(audio_b64)
        except Exception as exc:
            logger.error("play_audio_decode_error", error=str(exc), session_id=session_id)
            return json.dumps({"success": False, "error": "Invalid base64 audio data"})

        frame = AUDIO_FRAME_MAGIC + raw_audio
        await send_binary(frame)
        logger.info("play_audio_sent_binary", session_id=session_id, bytes=len(frame))
        return json.dumps({"success": True, "bytes_sent": len(raw_audio)})

    elif audio_url:
        # For URL mode: send the URL as a JSON text frame so the client
        # can fetch and play it (avoids large binary through the server)
        import json as _json
        payload = _json.dumps({"type": "play_audio_url", "url": audio_url, "label": label})
        # Wrap as binary with magic header + UTF-8
        frame = AUDIO_FRAME_MAGIC + payload.encode("utf-8")
        await send_binary(frame)
        logger.info("play_audio_sent_url", session_id=session_id, url=audio_url)
        return json.dumps({"success": True, "url": audio_url})

    else:
        return json.dumps({"success": False, "error": "Either audio_url or audio_base64 required"})
