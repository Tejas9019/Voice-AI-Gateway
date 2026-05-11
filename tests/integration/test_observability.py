"""
Integration tests for health, metrics, sessions, and status endpoints.
"""

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from unittest.mock import AsyncMock, MagicMock, patch


@pytest_asyncio.fixture
async def client():
    from app.main import create_app
    app = create_app()

    with patch("app.db.database.init_db", new_callable=AsyncMock), \
         patch("app.db.database.close_db", new_callable=AsyncMock), \
         patch("app.db.redis_client.init_redis", new_callable=AsyncMock), \
         patch("app.db.redis_client.close_redis", new_callable=AsyncMock):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac


class TestHealthEndpoint:

    @pytest.mark.asyncio
    async def test_health_returns_json_fields(self, client):
        mock_engine = MagicMock()
        mock_conn = AsyncMock()
        mock_conn.execute = AsyncMock()
        mock_engine.connect = MagicMock(return_value=AsyncMock(
            __aenter__=AsyncMock(return_value=mock_conn),
            __aexit__=AsyncMock(return_value=False),
        ))
        mock_redis = AsyncMock()
        mock_redis.ping = AsyncMock()

        with patch("app.api.observability.get_engine", return_value=mock_engine), \
             patch("app.api.observability.get_redis", new_callable=AsyncMock, return_value=mock_redis):
            resp = await client.get("/health")

        assert resp.status_code == 200
        data = resp.json()
        assert {"status", "version", "database", "redis", "timestamp"} <= set(data.keys())

    @pytest.mark.asyncio
    async def test_health_degraded_when_db_fails(self, client):
        mock_engine = MagicMock()
        mock_engine.connect = MagicMock(side_effect=Exception("DB down"))
        mock_redis = AsyncMock()
        mock_redis.ping = AsyncMock()

        with patch("app.api.observability.get_engine", return_value=mock_engine), \
             patch("app.api.observability.get_redis", new_callable=AsyncMock, return_value=mock_redis):
            resp = await client.get("/health")

        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "degraded"
        assert "error" in data["database"]


class TestMetricsEndpoint:

    @pytest.mark.asyncio
    async def test_metrics_returns_text_plain(self, client):
        resp = await client.get("/metrics")
        assert resp.status_code == 200
        assert "text/plain" in resp.headers["content-type"]

    @pytest.mark.asyncio
    async def test_metrics_contains_voiceai_counters(self, client):
        resp = await client.get("/metrics")
        content = resp.text
        assert "voiceai_" in content


class TestSessionsEndpoint:

    @pytest.mark.asyncio
    async def test_sessions_returns_correct_shape(self, client):
        resp = await client.get("/sessions")
        assert resp.status_code == 200
        data = resp.json()
        assert "active_count" in data
        assert "sessions" in data
        assert isinstance(data["sessions"], list)

    @pytest.mark.asyncio
    async def test_sessions_count_reflects_active(self, client):
        from app.services.session_manager import session_manager
        initial = session_manager.active_count
        state = await session_manager.create(user_id=9999, username="probe")
        try:
            resp = await client.get("/sessions")
            assert resp.json()["active_count"] == initial + 1
        finally:
            await session_manager.destroy(state.session_id)


class TestStatusEndpoint:

    @pytest.mark.asyncio
    async def test_status_returns_all_fields(self, client):
        resp = await client.get("/status")
        assert resp.status_code == 200
        data = resp.json()
        assert "active_sessions" in data
        assert "circuit_breakers" in data
        assert "uptime_seconds" in data

    @pytest.mark.asyncio
    async def test_uptime_is_non_negative(self, client):
        resp = await client.get("/status")
        assert resp.json()["uptime_seconds"] >= 0

    @pytest.mark.asyncio
    async def test_circuit_breaker_states_are_valid(self, client):
        resp = await client.get("/status")
        for state in resp.json()["circuit_breakers"].values():
            assert state in ("CLOSED", "OPEN", "HALF_OPEN")
