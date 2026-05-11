"""
WebSocket voice endpoint: /ws/talk

Protocol:
  1. Client connects with ?token=<JWT>
  2. Server validates JWT → 4001 on failure
  3. Server checks concurrency cap → 4001 on breach
  4. Client sends binary audio frames
  5. Server streams back binary audio + JSON events
  6. On disconnect, session is torn down cleanly

Close codes:
  4001 – Policy Violation (auth failure OR rate limit)
  4000 – Internal error
  1000 – Normal closure
"""

import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from app.core.logging import get_logger
from app.core.metrics import AUTH_FAILURES
from app.core.security import decode_token
from app.db.database import get_db_session
from app.db.session_repo import SessionRepository
from app.services.pipeline import PipelineTask
from app.services.rate_limiter import rate_limiter, RateLimitExceeded
from app.services.session_manager import session_manager

router = APIRouter(tags=["voice"])
logger = get_logger(__name__)

_CLOSE_POLICY_VIOLATION = 4001
_CLOSE_INTERNAL_ERROR = 4000


@router.websocket("/ws/talk")
async def voice_websocket(websocket: WebSocket):
    """Main voice WebSocket endpoint."""

    # ── 1. Accept the connection first (needed to send close codes) ───────
    await websocket.accept()

    # ── 2. JWT validation ──────────────────────────────────────────────────
    token = websocket.query_params.get("token")
    if not token:
        AUTH_FAILURES.labels(reason="missing").inc()
        await websocket.close(code=_CLOSE_POLICY_VIOLATION, reason="Missing token")
        return

    try:
        token_data = decode_token(token)
    except ValueError as exc:
        await websocket.close(code=_CLOSE_POLICY_VIOLATION, reason=str(exc))
        return

    user_id = token_data.user_id
    username = token_data.username

    # ── 3. Concurrency cap ─────────────────────────────────────────────────
    state = await session_manager.create(user_id=user_id, username=username)
    session_id = state.session_id

    try:
        await rate_limiter.acquire_slot(user_id, session_id)
    except RateLimitExceeded as exc:
        await session_manager.destroy(session_id, reason="rate_limited")
        await websocket.close(code=_CLOSE_POLICY_VIOLATION, reason=str(exc))
        return

    # ── 4. Persist session record to DB ────────────────────────────────────
    client_ip = websocket.client.host if websocket.client else None
    user_agent = websocket.headers.get("user-agent")

    async with get_db_session() as db:
        repo = SessionRepository(db)
        await repo.create(state, client_ip=client_ip, user_agent=user_agent)

    logger.info(
        "ws_connected",
        session_id=session_id,
        user_id=user_id,
        username=username,
        client_ip=client_ip,
    )

    # ── 5. Wire up send helpers ────────────────────────────────────────────

    async def send_binary(data: bytes) -> None:
        try:
            await websocket.send_bytes(data)
        except Exception:
            pass  # client may have disconnected

    async def send_json_event(event: dict) -> None:
        try:
            await websocket.send_text(json.dumps(event))
        except Exception:
            pass

    # ── 6. Start pipeline ──────────────────────────────────────────────────
    pipeline = PipelineTask(state, send_binary, send_json_event)
    state.pipeline_task = pipeline
    await pipeline.start()

    # Announce readiness
    await send_json_event({"type": "ready", "session_id": session_id})

    teardown_reason = "normal"

    try:
        # ── 7. Receive loop ────────────────────────────────────────────────
        while True:
            message = await websocket.receive()

            if message["type"] == "websocket.disconnect":
                break

            if "bytes" in message and message["bytes"]:
                pipeline.push_audio(message["bytes"])

            elif "text" in message and message["text"]:
                try:
                    cmd = json.loads(message["text"])
                    if cmd.get("type") == "end":
                        break
                except json.JSONDecodeError:
                    pass

    except WebSocketDisconnect:
        logger.info("ws_client_disconnected", session_id=session_id)
    except Exception as exc:
        teardown_reason = "error"
        logger.exception("ws_error", session_id=session_id, error=str(exc))
    finally:
        # ── 8. Clean teardown ──────────────────────────────────────────────
        await pipeline.stop()
        await rate_limiter.release_slot(user_id, session_id)
        final_state = await session_manager.destroy(session_id, reason=teardown_reason)

        if final_state:
            async with get_db_session() as db:
                repo = SessionRepository(db)
                await repo.update_on_teardown(final_state, reason=teardown_reason)

            logger.info(
                "ws_session_closed",
                reason=teardown_reason,
                **final_state.to_summary_dict(),
            )

        try:
            await websocket.close(code=1000)
        except Exception:
            pass
