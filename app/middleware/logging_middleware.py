"""
HTTP middleware:
  - Request/response structured logging
  - Prometheus HTTP metrics
  - Request ID injection for tracing
"""

import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.logging import get_logger
from app.core.metrics import HTTP_REQUEST_DURATION
import structlog

logger = get_logger(__name__)


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Log every HTTP request with timing and inject request_id."""

    SKIP_PATHS = {"/health", "/metrics", "/favicon.ico"}

    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = str(uuid.uuid4())[:8]
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        start = time.monotonic()
        response: Response | None = None
        try:
            response = await call_next(request)
            return response
        finally:
            elapsed = time.monotonic() - start
            status = response.status_code if response else 500
            path = request.url.path

            if path not in self.SKIP_PATHS:
                logger.info(
                    "http_request",
                    method=request.method,
                    path=path,
                    status=status,
                    duration_ms=round(elapsed * 1000, 2),
                    request_id=request_id,
                )

            HTTP_REQUEST_DURATION.labels(
                method=request.method,
                endpoint=path,
                status_code=str(status),
            ).observe(elapsed)
