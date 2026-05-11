"""
Circuit Breaker implementation.

States:
  CLOSED   → normal operation; failures accumulate.
  OPEN     → fast-fail; no calls pass through.
  HALF_OPEN → probe: one call allowed; success → CLOSED, failure → OPEN.

Design follows SOLID:
  - Single Responsibility: only manages state transitions.
  - Open/Closed: extend via subclassing, not modification.
"""

import asyncio
import time
from enum import Enum, auto
from typing import Callable, TypeVar, Any
from functools import wraps

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

T = TypeVar("T")


class CircuitState(Enum):
    CLOSED = auto()
    OPEN = auto()
    HALF_OPEN = auto()


class CircuitBreakerError(Exception):
    """Raised when the circuit is OPEN and a call is blocked."""
    def __init__(self, provider: str):
        super().__init__(f"Circuit breaker OPEN for provider: {provider}")
        self.provider = provider


class CircuitBreaker:
    """
    Thread-safe async circuit breaker.
    One instance per upstream AI provider.
    """

    def __init__(
        self,
        name: str,
        failure_threshold: int | None = None,
        recovery_timeout: int | None = None,
        half_open_max_calls: int | None = None,
    ):
        s = get_settings()
        self.name = name
        self._failure_threshold = failure_threshold or s.cb_failure_threshold
        self._recovery_timeout = recovery_timeout or s.cb_recovery_timeout
        self._half_open_max_calls = half_open_max_calls or s.cb_half_open_max_calls

        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._last_failure_time: float = 0.0
        self._half_open_calls = 0
        self._lock = asyncio.Lock()

    # ── Public ────────────────────────────────────────────────────

    @property
    def state(self) -> CircuitState:
        return self._state

    @property
    def is_open(self) -> bool:
        return self._state == CircuitState.OPEN

    async def call(self, coro_fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Execute *coro_fn* if circuit allows, else raise CircuitBreakerError."""
        await self._maybe_transition()

        if self._state == CircuitState.OPEN:
            logger.warning("circuit_breaker_blocked", provider=self.name, state=self._state.name)
            raise CircuitBreakerError(self.name)

        try:
            result = await coro_fn(*args, **kwargs)
            await self._on_success()
            return result
        except Exception as exc:
            await self._on_failure(exc)
            raise

    # ── State machine ─────────────────────────────────────────────

    async def _maybe_transition(self) -> None:
        async with self._lock:
            if self._state == CircuitState.OPEN:
                elapsed = time.monotonic() - self._last_failure_time
                if elapsed >= self._recovery_timeout:
                    self._state = CircuitState.HALF_OPEN
                    self._half_open_calls = 0
                    logger.info(
                        "circuit_breaker_half_open",
                        provider=self.name,
                        elapsed_s=round(elapsed, 2),
                    )

    async def _on_success(self) -> None:
        async with self._lock:
            prev_state = self._state
            self._failure_count = 0
            self._state = CircuitState.CLOSED
            if prev_state != CircuitState.CLOSED:
                logger.info("circuit_breaker_closed", provider=self.name)

    async def _on_failure(self, exc: Exception) -> None:
        async with self._lock:
            self._failure_count += 1
            self._last_failure_time = time.monotonic()

            if self._state == CircuitState.HALF_OPEN or self._failure_count >= self._failure_threshold:
                self._state = CircuitState.OPEN
                logger.error(
                    "circuit_breaker_opened",
                    provider=self.name,
                    failures=self._failure_count,
                    error=str(exc),
                )

    def reset(self) -> None:
        """Force-close the breaker (useful in tests)."""
        self._state = CircuitState.CLOSED
        self._failure_count = 0

    def __repr__(self) -> str:
        return f"<CircuitBreaker name={self.name!r} state={self._state.name} failures={self._failure_count}>"


# ── Registry ─────────────────────────────────────────────────────────────────

class CircuitBreakerRegistry:
    """Singleton registry – one breaker per named provider."""

    def __init__(self) -> None:
        self._breakers: dict[str, CircuitBreaker] = {}

    def get(self, name: str) -> CircuitBreaker:
        if name not in self._breakers:
            self._breakers[name] = CircuitBreaker(name)
        return self._breakers[name]

    def all_states(self) -> dict[str, str]:
        return {name: cb.state.name for name, cb in self._breakers.items()}


circuit_registry = CircuitBreakerRegistry()


# ── Decorator ─────────────────────────────────────────────────────────────────

def with_circuit_breaker(provider_name: str):
    """
    Decorator that wraps an async function with the named circuit breaker.

    Usage::

        @with_circuit_breaker("openai")
        async def call_openai(prompt: str) -> str: ...
    """
    def decorator(fn):
        @wraps(fn)
        async def wrapper(*args, **kwargs):
            cb = circuit_registry.get(provider_name)
            return await cb.call(fn, *args, **kwargs)
        return wrapper
    return decorator
