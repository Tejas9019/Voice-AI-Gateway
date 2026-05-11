"""
Observability endpoints:
  GET /health   – liveness/readiness probe
  GET /metrics  – Prometheus text format
  GET /sessions – active session summaries (admin)
  GET /status   – circuit breaker states
"""

import time
from datetime import datetime, timezone

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST

from app.core.circuit_breaker import circuit_registry
from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.metrics import CIRCUIT_BREAKER_STATE
from app.db.database import get_engine
from app.db.redis_client import get_redis
from app.models.schemas import HealthResponse, MetricsResponse
from app.services.session_manager import session_manager

router = APIRouter(tags=["observability"])
logger = get_logger(__name__)
_start_time = time.monotonic()


@router.get("/health", response_model=HealthResponse, summary="Health check")
async def health():
    db_status = "ok"
    redis_status = "ok"

    try:
        engine = get_engine()
        async with engine.connect() as conn:
            await conn.execute(__import__("sqlalchemy", fromlist=["text"]).text("SELECT 1"))
    except Exception as exc:
        db_status = f"error: {exc}"
        logger.error("health_db_error", error=str(exc))

    try:
        r = await get_redis()
        await r.ping()
    except Exception as exc:
        redis_status = f"error: {exc}"
        logger.error("health_redis_error", error=str(exc))

    s = get_settings()
    return HealthResponse(
        status="ok" if db_status == "ok" and redis_status == "ok" else "degraded",
        version=s.app_version,
        database=db_status,
        redis=redis_status,
        timestamp=datetime.now(timezone.utc),
    )


@router.get("/metrics", response_class=PlainTextResponse, summary="Prometheus metrics")
async def prometheus_metrics():
    # Sync circuit breaker state gauges before scrape
    for name, state_str in circuit_registry.all_states().items():
        state_map = {"CLOSED": 0, "HALF_OPEN": 1, "OPEN": 2}
        CIRCUIT_BREAKER_STATE.labels(provider=name).set(state_map.get(state_str, -1))

    return PlainTextResponse(
        content=generate_latest().decode("utf-8"),
        media_type=CONTENT_TYPE_LATEST,
    )


@router.get("/sessions", summary="Active session summaries")
async def active_sessions():
    summaries = await session_manager.get_all_summaries()
    return {
        "active_count": session_manager.active_count,
        "sessions": summaries,
    }


@router.get("/status", response_model=MetricsResponse, summary="System status")
async def system_status():
    return MetricsResponse(
        active_sessions=session_manager.active_count,
        circuit_breakers=circuit_registry.all_states(),
        uptime_seconds=round(time.monotonic() - _start_time, 1),
    )
