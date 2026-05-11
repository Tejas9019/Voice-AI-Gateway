"""
Unit tests for the Circuit Breaker.
Uses pure asyncio – no external dependencies.
"""

import asyncio
import pytest

from app.core.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerError,
    CircuitState,
    CircuitBreakerRegistry,
    with_circuit_breaker,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _ok():
    return "ok"


async def _fail():
    raise ValueError("boom")


# ── Tests ─────────────────────────────────────────────────────────────────────

class TestCircuitBreakerStates:

    def setup_method(self):
        self.cb = CircuitBreaker(
            name="test",
            failure_threshold=3,
            recovery_timeout=1,
            half_open_max_calls=1,
        )

    @pytest.mark.asyncio
    async def test_initial_state_is_closed(self):
        assert self.cb.state == CircuitState.CLOSED

    @pytest.mark.asyncio
    async def test_success_keeps_closed(self):
        result = await self.cb.call(_ok)
        assert result == "ok"
        assert self.cb.state == CircuitState.CLOSED

    @pytest.mark.asyncio
    async def test_failures_below_threshold_remain_closed(self):
        for _ in range(2):
            with pytest.raises(ValueError):
                await self.cb.call(_fail)
        assert self.cb.state == CircuitState.CLOSED

    @pytest.mark.asyncio
    async def test_failures_at_threshold_open_circuit(self):
        for _ in range(3):
            with pytest.raises(ValueError):
                await self.cb.call(_fail)
        assert self.cb.state == CircuitState.OPEN

    @pytest.mark.asyncio
    async def test_open_circuit_blocks_calls(self):
        for _ in range(3):
            with pytest.raises(ValueError):
                await self.cb.call(_fail)

        with pytest.raises(CircuitBreakerError):
            await self.cb.call(_ok)

    @pytest.mark.asyncio
    async def test_recovery_to_half_open(self):
        for _ in range(3):
            with pytest.raises(ValueError):
                await self.cb.call(_fail)

        # Simulate recovery timeout elapsed
        self.cb._last_failure_time -= 2.0

        # Next call should be allowed (HALF_OPEN probe)
        result = await self.cb.call(_ok)
        assert result == "ok"
        assert self.cb.state == CircuitState.CLOSED

    @pytest.mark.asyncio
    async def test_half_open_failure_reopens(self):
        for _ in range(3):
            with pytest.raises(ValueError):
                await self.cb.call(_fail)

        self.cb._last_failure_time -= 2.0

        with pytest.raises(ValueError):
            await self.cb.call(_fail)

        assert self.cb.state == CircuitState.OPEN

    @pytest.mark.asyncio
    async def test_reset_closes_circuit(self):
        for _ in range(3):
            with pytest.raises(ValueError):
                await self.cb.call(_fail)

        self.cb.reset()
        assert self.cb.state == CircuitState.CLOSED
        result = await self.cb.call(_ok)
        assert result == "ok"

    @pytest.mark.asyncio
    async def test_concurrent_failures_are_safe(self):
        """
        Multiple coroutines hitting the breaker concurrently should not corrupt state.
        Once the circuit opens, subsequent calls raise CircuitBreakerError instead of ValueError.
        Both are acceptable – we just verify the final state is OPEN.
        """
        async def fail_once():
            try:
                await self.cb.call(_fail)
            except (ValueError, CircuitBreakerError):
                pass  # either is expected

        await asyncio.gather(*[fail_once() for _ in range(10)])
        # Should be OPEN after ≥ threshold failures
        assert self.cb.state == CircuitState.OPEN


class TestCircuitBreakerRegistry:

    def test_registry_returns_same_instance(self):
        reg = CircuitBreakerRegistry()
        cb1 = reg.get("svc")
        cb2 = reg.get("svc")
        assert cb1 is cb2

    def test_registry_all_states(self):
        reg = CircuitBreakerRegistry()
        reg.get("a")
        reg.get("b")
        states = reg.all_states()
        assert "a" in states
        assert "b" in states
        assert states["a"] == "CLOSED"


class TestWithCircuitBreakerDecorator:

    @pytest.mark.asyncio
    async def test_decorator_passes_on_success(self):
        @with_circuit_breaker("decorator_test")
        async def call_service():
            return 42

        result = await call_service()
        assert result == 42

    @pytest.mark.asyncio
    async def test_decorator_propagates_exception(self):
        @with_circuit_breaker("decorator_fail_test")
        async def call_service():
            raise RuntimeError("upstream down")

        with pytest.raises(RuntimeError):
            await call_service()
