"""
Voice pipeline – the Pipecat Quickstart Architecture.

Pipeline stages (all async):
  1. VAD  → detect end of speech
  2. STT  → Deepgram transcription
  3. LLM  → OpenAI streaming completion (with tool calling)
  4. TTS  → Cartesia synthesis
  5. Transport → binary audio frames → WebSocket client

Each stage is independent and communicates via asyncio.Queue (back-pressure).
The pipeline respects the cancel_event for graceful shutdown.

Circuit breakers wrap every upstream AI call.
"""

import asyncio
import json
import time
from typing import AsyncIterator

import httpx

from app.core.circuit_breaker import circuit_registry, CircuitBreakerError
from app.core.config import get_settings
from app.core.cost import cost_estimator
from app.core.logging import get_logger
from app.core.metrics import (
    E2E_LATENCY,
    STT_LATENCY, LLM_LATENCY, TTS_LATENCY,
    STT_SECONDS, LLM_INPUT_TOKENS, LLM_OUTPUT_TOKENS, TTS_CHARS,
    ESTIMATED_COST_USD,
)
from app.services.session_manager import SessionState
from app.services.rate_limiter import rate_limiter, RateLimitExceeded
from app.tools.play_audio import PLAY_AUDIO_TOOL_SCHEMA, handle_play_audio

logger = get_logger(__name__)

# ── Stub / mock implementations ───────────────────────────────────────────────
# In production replace these with real SDK calls.
# The circuit breakers, metrics, and pipeline logic remain identical.

async def _stt_transcribe(audio_bytes: bytes, api_key: str) -> tuple[str, float]:
    """
    Call Deepgram STT.  Returns (transcript, audio_duration_seconds).
    Raises on network/API error.
    """
    s = get_settings()
    # Estimate audio duration: 16-bit mono PCM @ 16kHz → 32 bytes/ms
    audio_duration = len(audio_bytes) / 32_000.0

    if not api_key:
        # Demo mode – return a static transcript
        await asyncio.sleep(0.05)  # simulate latency
        return "Hello, this is a demo voice message.", max(audio_duration, 0.5)

    if len(audio_bytes) < 100:
        return "", 0.0

    async with httpx.AsyncClient(timeout=10) as client:
        # Move parameters to query string for better compatibility
        url = (
            "https://api.deepgram.com/v1/listen?"
            "model=nova-2&smart_format=true&"
            "encoding=linear16&sample_rate=16000"
        )
        resp = await client.post(
            url,
            headers={
                "Authorization": f"Token {api_key}",
                "Content-Type": "audio/x-raw",
            },
            content=audio_bytes,
        )
        resp.raise_for_status()
        data = resp.json()
        transcript = (
            data["results"]["channels"][0]["alternatives"][0]["transcript"]
        )
        return transcript, audio_duration


async def _llm_complete(
    messages: list[dict],
    tools: list[dict],
    api_key: str,
    model: str,
) -> tuple[str, int, int, list[dict]]:
    """
    Call OpenAI chat completion.
    Returns (assistant_text, input_tokens, output_tokens, tool_calls).
    """
    s = get_settings()

    if not api_key:
        await asyncio.sleep(0.1)
        dummy = "I'm a demo assistant. How can I help you today?"
        return dummy, 50, 20, []

    async with httpx.AsyncClient(timeout=30) as client:
        payload: dict = {
            "model": model,
            "messages": messages,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools

        resp = await client.post(
            f"{s.openai_base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()

        choice = data["choices"][0]
        msg = choice["message"]
        usage = data.get("usage", {})
        tool_calls = msg.get("tool_calls") or []

        return (
            msg.get("content") or "",
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
            tool_calls,
        )



# ── Gemini rate limiter ─────────────────────────────────────────────────────
# Gemini free tier: 15 RPM = 1 request per 4s. We use 5s to be safe.
# A semaphore serializes concurrent calls across all active sessions.

class RateLimitError(Exception):
    """Raised when Gemini rate limit is exhausted after all retries."""


_gemini_last_call: float = 0.0
_GEMINI_MIN_INTERVAL: float = 5.0        # 5s gap → max 12 RPM (safe under 15 RPM)
_gemini_semaphore = asyncio.Semaphore(1)  # only 1 concurrent Gemini call


async def _gemini_complete(
    messages: list[dict],
    tools: list[dict],
    api_key: str,
    model: str,
) -> tuple[str, int, int, list[dict]]:
    """
    Call Google Gemini generateContent with:
    - Global semaphore (serializes concurrent calls across all users)
    - Minimum interval enforcement (respects free-tier 15 RPM quota)
    - Exponential backoff retry on 429
    - Graceful RateLimitError after all retries exhausted
    """
    global _gemini_last_call

    if not api_key:
        await asyncio.sleep(0.1)
        return "I'm a Gemini demo assistant.", 50, 20, []

    async with _gemini_semaphore:  # only 1 Gemini call at a time globally
        # ── Enforce minimum interval between calls ─────────────────
        now = time.monotonic()
        elapsed = now - _gemini_last_call
        if elapsed < _GEMINI_MIN_INTERVAL:
            wait = _GEMINI_MIN_INTERVAL - elapsed
            logger.info("gemini_throttle", waiting_s=round(wait, 2))
            await asyncio.sleep(wait)
        _gemini_last_call = time.monotonic()

        # ── Map messages to Gemini format ──────────────────────────
        contents = []
        for m in messages:
            role = "model" if m["role"] == "assistant" else "user"
            contents.append({
                "role": role,
                "parts": [{"text": m["content"]}]
            })

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        payload = {"contents": contents}

        # ── Retry loop with exponential backoff ────────────────────
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=30) as client:
                    resp = await client.post(url, json=payload)

                # ── 429: Rate limited ──────────────────────────────
                if resp.status_code == 429:
                    retry_after = int(resp.headers.get("Retry-After", (attempt + 1) * 10))
                    logger.warning(
                        "gemini_rate_limited",
                        retry_after_s=retry_after,
                        attempt=attempt + 1,
                    )
                    if attempt < 2:
                        await asyncio.sleep(retry_after)
                        _gemini_last_call = time.monotonic()
                        continue
                    else:
                        raise RateLimitError(
                            "Gemini rate limit hit. Please wait a moment and try again."
                        )

                # ── 5xx: Server overload — retry with backoff ──────
                if resp.status_code >= 500:
                    wait = (attempt + 1) * 5  # 5s, 10s, 15s
                    logger.warning(
                        "gemini_server_error",
                        status=resp.status_code,
                        retry_in_s=wait,
                        attempt=attempt + 1,
                    )
                    if attempt < 2:
                        await asyncio.sleep(wait)
                        continue
                    else:
                        raise RateLimitError(
                            "The AI service is temporarily overloaded. Please try again in a moment."
                        )

                # ── 4xx (non-429): Hard failure, don't retry ───────
                resp.raise_for_status()
                data = resp.json()

                candidate = data["candidates"][0]
                text = candidate["content"]["parts"][0]["text"]
                usage = data.get("usageMetadata", {})
                return (
                    text,
                    usage.get("promptTokenCount", 0),
                    usage.get("candidatesTokenCount", 0),
                    [],
                )

            except RateLimitError:
                raise  # propagate graceful errors immediately
            except httpx.HTTPStatusError:
                raise  # 4xx hard failures — don't retry
            except Exception as exc:
                logger.warning("gemini_attempt_failed", attempt=attempt + 1, error=str(exc))
                if attempt < 2:
                    await asyncio.sleep((attempt + 1) * 3)

        raise RateLimitError("Gemini unavailable after 3 attempts. Please try again.")


async def _tts_synthesize(text: str, api_key: str) -> bytes:
    """
    Call Cartesia TTS.  Returns raw audio bytes (PCM/WAV).
    """
    if not api_key or not text:
        await asyncio.sleep(0.05)
        # Return a minimal valid WAV header (silence) for demo
        return b"RIFF" + b"\x00" * 36

    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(
            "https://api.cartesia.ai/tts/bytes",
            headers={
                "X-API-Key": api_key,
                "Cartesia-Version": "2024-06-10",
                "Content-Type": "application/json",
            },
            json={
                "model_id": "sonic-english",
                "transcript": text,
                "voice": {"mode": "id", "id": "a0e99841-438c-4a64-b679-ae501e7d6091"},
                "output_format": {"container": "wav", "encoding": "pcm_s16le", "sample_rate": 16000},
            },
        )
        resp.raise_for_status()
        return resp.content


# ── Pipeline task ─────────────────────────────────────────────────────────────

class PipelineTask:
    """
    Manages the STT → LLM → TTS pipeline for a single session.
    Receives audio chunks via `push_audio()` and sends binary back
    via the `send_binary` callback.
    """

    def __init__(
        self,
        state: SessionState,
        send_binary,           # async (bytes) -> None
        send_json,             # async (dict) -> None
    ):
        self._state = state
        self._send_binary = send_binary
        self._send_json = send_json
        self._s = get_settings()

        self._audio_queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=64)
        self._conversation: list[dict] = [
            {
                "role": "system",
                "content": (
                    "You are a helpful, concise voice assistant. "
                    "Keep responses under 3 sentences. "
                    "You have access to a play_audio tool to play audio clips."
                ),
            }
        ]

        # Circuit breakers
        self._stt_cb = circuit_registry.get("deepgram")
        llm_provider = self._s.llm_provider
        self._llm_cb = circuit_registry.get(llm_provider)
        self._tts_cb = circuit_registry.get("cartesia")

        self._running = False
        self._task: asyncio.Task | None = None

    # ── Public interface ──────────────────────────────────────────

    def push_audio(self, audio_bytes: bytes) -> None:
        """Non-blocking enqueue of audio chunk. Drops if queue full."""
        try:
            self._audio_queue.put_nowait(audio_bytes)
        except asyncio.QueueFull:
            logger.warning("audio_queue_full", session_id=self._state.session_id)

    async def start(self) -> None:
        self._running = True
        self._task = asyncio.create_task(self._run_loop(), name=f"pipeline-{self._state.session_id}")

    async def stop(self) -> None:
        self._running = False
        await self._audio_queue.put(None)  # poison pill
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except asyncio.TimeoutError:
                self._task.cancel()

    # ── Pipeline loop ─────────────────────────────────────────────

    async def _run_loop(self) -> None:
        logger.info("pipeline_started", session_id=self._state.session_id)
        accumulated: list[bytes] = []
        silence_threshold = 1.2  # Increased from 0.6 to reduce API pressure
        max_accumulated_time = 5.0 # Increased from 3.0 to reduce API pressure
        last_process_time = time.monotonic()

        while self._running and not self._state.cancel_event.is_set():
            try:
                # Calculate remaining time until forced trigger
                now = time.monotonic()
                time_since_last = now - last_process_time
                wait_time = min(silence_threshold, max(0.1, max_accumulated_time - time_since_last))

                chunk = await asyncio.wait_for(
                    self._audio_queue.get(),
                    timeout=wait_time,
                )
            except asyncio.TimeoutError:
                # Silence detected OR max accumulation time reached
                if accumulated:
                    audio = b"".join(accumulated)
                    accumulated.clear()
                    last_process_time = time.monotonic()
                    await self._process_turn(audio)
                continue

            if chunk is None:
                break  # poison pill
            accumulated.append(chunk)

            # Check if we've reached the max duration regardless of timeouts
            if (time.monotonic() - last_process_time) >= max_accumulated_time:
                if accumulated:
                    audio = b"".join(accumulated)
                    accumulated.clear()
                    last_process_time = time.monotonic()
                    await self._process_turn(audio)

        logger.info("pipeline_stopped", session_id=self._state.session_id)

    async def _process_turn(self, audio: bytes) -> None:
        """Run one full STT → LLM → TTS turn, measure latency, update state."""
        turn_start = time.monotonic()
        session_id = self._state.session_id

        try:
            # ── STT ───────────────────────────────────────────────
            stt_start = time.monotonic()
            transcript, audio_duration = await self._stt_cb.call(
                _stt_transcribe, audio, self._s.deepgram_api_key
            )
            stt_ms = (time.monotonic() - stt_start) * 1000

            if not transcript.strip():
                return  # empty transcript – skip

            STT_LATENCY.observe(stt_ms / 1000)
            STT_SECONDS.inc(audio_duration)
            logger.info("stt_complete", session_id=session_id, transcript=transcript[:80], duration_s=audio_duration)

            # Rate-limit check (non-blocking for the turn, recorded post-STT)
            try:
                await rate_limiter.check_and_record_stt(self._state.user_id, audio_duration)
            except RateLimitExceeded as e:
                await self._send_json({"type": "quota_exceeded", "detail": str(e)})
                return

            # Notify client of transcript
            await self._send_json({"type": "transcript", "text": transcript})

            # ── LLM ───────────────────────────────────────────────
            self._conversation.append({"role": "user", "content": transcript})

            llm_start = time.monotonic()
            
            if self._s.llm_provider == "google":
                llm_text, in_tok, out_tok, tool_calls = await self._llm_cb.call(
                    _gemini_complete,
                    self._conversation,
                    [], # Tools simplified for Gemini
                    self._s.google_api_key,
                    self._s.google_model,
                )
            else:
                llm_text, in_tok, out_tok, tool_calls = await self._llm_cb.call(
                    _llm_complete,
                    self._conversation,
                    [PLAY_AUDIO_TOOL_SCHEMA],
                    self._s.openai_api_key,
                    self._s.openai_model,
                )
            
            llm_ms = (time.monotonic() - llm_start) * 1000

            LLM_LATENCY.observe(llm_ms / 1000)
            LLM_INPUT_TOKENS.inc(in_tok)
            LLM_OUTPUT_TOKENS.inc(out_tok)
            logger.info("llm_complete", session_id=session_id, in_tok=in_tok, out_tok=out_tok)

            # ── Tool execution ────────────────────────────────────
            for tc in tool_calls:
                fn_name = tc.get("function", {}).get("name")
                if fn_name == "play_audio":
                    args = json.loads(tc["function"].get("arguments", "{}"))
                    tool_result = await handle_play_audio(args, self._send_binary, session_id)
                    # Feed result back into conversation
                    self._conversation.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": tool_result,
                    })

            if llm_text:
                self._conversation.append({"role": "assistant", "content": llm_text})
                await self._send_json({"type": "transcript", "role": "assistant", "text": llm_text})

            try:
                await rate_limiter.check_and_record_llm(self._state.user_id, out_tok)
            except RateLimitExceeded as e:
                await self._send_json({"type": "quota_exceeded", "detail": str(e)})

            # ── TTS ───────────────────────────────────────────────
            tts_chars = len(llm_text)
            tts_start = time.monotonic()
            audio_out = await self._tts_cb.call(
                _tts_synthesize, llm_text, self._s.cartesia_api_key
            )
            tts_ms = (time.monotonic() - tts_start) * 1000

            TTS_LATENCY.observe(tts_ms / 1000)
            TTS_CHARS.inc(tts_chars)

            try:
                await rate_limiter.check_and_record_tts(self._state.user_id, tts_chars)
            except RateLimitExceeded as e:
                await self._send_json({"type": "quota_exceeded", "detail": str(e)})

            # Send synthesized audio to client
            await self._send_binary(audio_out)

            # ── Metrics & cost ────────────────────────────────────
            e2e_ms = (time.monotonic() - turn_start) * 1000
            E2E_LATENCY.observe(e2e_ms / 1000)

            turn_cost = cost_estimator.estimate_turn(
                stt_seconds=audio_duration,
                llm_input_tokens=in_tok,
                llm_output_tokens=out_tok,
                tts_chars=tts_chars,
            )

            ESTIMATED_COST_USD.labels(component="stt").inc(turn_cost.stt_usd)
            ESTIMATED_COST_USD.labels(component="llm").inc(turn_cost.llm_usd)
            ESTIMATED_COST_USD.labels(component="tts").inc(turn_cost.tts_usd)

            self._state.record_turn(
                stt_seconds=audio_duration,
                llm_input_tokens=in_tok,
                llm_output_tokens=out_tok,
                tts_chars=tts_chars,
                cost_usd=turn_cost.total_usd,
                e2e_latency_ms=e2e_ms,
            )

            logger.info(
                "turn_complete",
                session_id=session_id,
                e2e_ms=round(e2e_ms, 1),
                stt_ms=round(stt_ms, 1),
                llm_ms=round(llm_ms, 1),
                tts_ms=round(tts_ms, 1),
                cost_usd=round(turn_cost.total_usd, 8),
                within_target=e2e_ms <= self._s.target_e2e_latency_ms,
            )

            # Send turn summary to client
            await self._send_json({
                "type": "turn_complete",
                "e2e_ms": round(e2e_ms, 1),
                "cost": turn_cost.to_dict(),
                "session_cost": self._state.to_summary_dict(),
            })

        except CircuitBreakerError as exc:
            logger.error("circuit_breaker_blocked_turn", session_id=session_id, provider=exc.provider)
            await self._send_json({
                "type": "error",
                "code": "provider_unavailable",
                "detail": f"AI provider '{exc.provider}' is temporarily unavailable. Please try again shortly.",
            })
        except RateLimitError as exc:
            logger.warning("gemini_rate_limit_graceful", session_id=session_id)
            await self._send_json({
                "type": "error",
                "code": "rate_limited",
                "detail": "I'm receiving too many requests right now. Please wait a moment and try again.",
            })
        except Exception as exc:
            logger.exception("turn_error", session_id=session_id, error=str(exc))
            await self._send_json({
                "type": "error",
                "code": "turn_failed",
                "detail": "An error occurred processing your request.",
            })
