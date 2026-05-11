"""
FastAPI application factory.

Uses lifespan context manager (FastAPI 0.95+) for clean startup/shutdown.
All routers are registered here.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging
from app.core.metrics import (
    RATE_LIMIT_HITS, AUTH_FAILURES, AUTH_SUCCESSES,
    SESSIONS_TERMINATED, ESTIMATED_COST_USD,
    CIRCUIT_BREAKER_STATE,
)
from app.db.database import init_db, close_db
from app.db.redis_client import init_redis, close_redis
from app.middleware.logging_middleware import RequestLoggingMiddleware
from app.api import auth, voice, observability


def _init_metrics() -> None:
    """
    Pre-initialize label-based counters/gauges so they appear in Prometheus
    immediately on startup — before any real events occur.
    Prevents Grafana 'No data' on dashboards for metrics that only register
    when first incremented.
    """
    # Rate limiting label combinations
    for lt in ("concurrency", "quota_stt", "quota_llm", "quota_tts"):
        RATE_LIMIT_HITS.labels(limit_type=lt)

    # Auth labels
    for reason in ("missing", "expired", "invalid"):
        AUTH_FAILURES.labels(reason=reason)

    # Session termination labels
    for reason in ("normal", "error", "rate_limited", "timeout"):
        SESSIONS_TERMINATED.labels(reason=reason)

    # Cost labels
    for component in ("stt", "llm", "tts"):
        ESTIMATED_COST_USD.labels(component=component)

    # Circuit breaker labels
    for provider in ("deepgram", "google", "openai", "cartesia"):
        CIRCUIT_BREAKER_STATE.labels(provider=provider)



@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup → yield → shutdown."""
    setup_logging()
    logger = get_logger("lifespan")
    s = get_settings()

    logger.info("app_starting", name=s.app_name, version=s.app_version)

    await init_db()
    await init_redis()
    _init_metrics()

    logger.info("app_ready")
    yield

    logger.info("app_shutting_down")
    await close_db()
    await close_redis()
    logger.info("app_stopped")


def create_app() -> FastAPI:
    s = get_settings()

    app = FastAPI(
        title=s.app_name,
        version=s.app_version,
        description=(
            "High-concurrency multi-user voice AI gateway. "
            "Pipecat architecture with JWT auth and Redis rate limiting."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    # ── Middleware ─────────────────────────────────────────────────────────
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(RequestLoggingMiddleware)

    # ── Routers ────────────────────────────────────────────────────────────
    app.include_router(auth.router)
    app.include_router(voice.router)
    app.include_router(observability.router)

    # ── Static Files & Frontend ────────────────────────────────────────────
    app.mount("/static", StaticFiles(directory="app/static"), name="static")

    @app.get("/")
    async def index():
        return FileResponse("app/static/index.html")

    return app


app = create_app()
