"""
Integration tests for auth endpoints.
Uses httpx AsyncClient against the FastAPI app with DB/Redis mocked.
"""

import pytest
import pytest_asyncio
from datetime import datetime, timezone
from httpx import AsyncClient, ASGITransport
from unittest.mock import AsyncMock, MagicMock, patch


def _make_mock_user(user_id=1, username="alice", email="alice@example.com", is_active=True):
    from app.core.security import hash_password
    user = MagicMock()
    user.id = user_id
    user.username = username
    user.email = email
    user.hashed_password = hash_password("password123")
    user.is_active = is_active
    user.created_at = datetime.now(timezone.utc)
    return user


@pytest_asyncio.fixture
async def client():
    from app.main import create_app
    from app.db.database import db_session_dep

    app = create_app()
    mock_session = AsyncMock()
    mock_session.flush = AsyncMock()
    mock_session.commit = AsyncMock()
    mock_session.rollback = AsyncMock()
    mock_session.close = AsyncMock()

    async def override_db():
        yield mock_session

    app.dependency_overrides[db_session_dep] = override_db

    with patch("app.db.database.init_db", new_callable=AsyncMock), \
         patch("app.db.database.close_db", new_callable=AsyncMock), \
         patch("app.db.redis_client.init_redis", new_callable=AsyncMock), \
         patch("app.db.redis_client.close_redis", new_callable=AsyncMock):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac


class TestRegisterValidation:

    @pytest.mark.asyncio
    async def test_short_username_rejected(self, client):
        resp = await client.post("/auth/register",
            json={"username": "ab", "email": "x@example.com", "password": "password123"})
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_weak_password_rejected(self, client):
        resp = await client.post("/auth/register",
            json={"username": "alice", "email": "x@example.com", "password": "short"})
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_invalid_email_rejected(self, client):
        resp = await client.post("/auth/register",
            json={"username": "alice", "email": "not-an-email", "password": "password123"})
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_missing_body_rejected(self, client):
        resp = await client.post("/auth/register", json={})
        assert resp.status_code == 422


class TestRegisterWithMockedRepo:

    @pytest.mark.asyncio
    async def test_register_success(self, client):
        mock_user = _make_mock_user()
        with patch("app.api.auth.UserRepository") as MockRepo:
            MockRepo.return_value.exists = AsyncMock(return_value=False)
            MockRepo.return_value.create = AsyncMock(return_value=mock_user)
            resp = await client.post("/auth/register",
                json={"username": "alice", "email": "alice@example.com", "password": "password123"})
        assert resp.status_code == 201
        data = resp.json()
        assert data["username"] == "alice"

    @pytest.mark.asyncio
    async def test_register_duplicate_returns_409(self, client):
        with patch("app.api.auth.UserRepository") as MockRepo:
            MockRepo.return_value.exists = AsyncMock(return_value=True)
            resp = await client.post("/auth/register",
                json={"username": "alice", "email": "alice@example.com", "password": "password123"})
        assert resp.status_code == 409


class TestTokenEndpoint:

    @pytest.mark.asyncio
    async def test_token_missing_fields(self, client):
        resp = await client.post("/auth/token", json={})
        assert resp.status_code == 422

    @pytest.mark.asyncio
    async def test_token_wrong_password_returns_401(self, client):
        mock_user = _make_mock_user()
        with patch("app.api.auth.UserRepository") as MockRepo:
            MockRepo.return_value.get_by_username = AsyncMock(return_value=mock_user)
            resp = await client.post("/auth/token",
                json={"username": "alice", "password": "wrongpassword"})
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_token_unknown_user_returns_401(self, client):
        with patch("app.api.auth.UserRepository") as MockRepo:
            MockRepo.return_value.get_by_username = AsyncMock(return_value=None)
            resp = await client.post("/auth/token",
                json={"username": "nobody", "password": "password123"})
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_token_correct_credentials_returns_200(self, client):
        mock_user = _make_mock_user()
        with patch("app.api.auth.UserRepository") as MockRepo:
            MockRepo.return_value.get_by_username = AsyncMock(return_value=mock_user)
            resp = await client.post("/auth/token",
                json={"username": "alice", "password": "password123"})
        assert resp.status_code == 200
        data = resp.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"

    @pytest.mark.asyncio
    async def test_token_inactive_user_returns_403(self, client):
        mock_user = _make_mock_user(is_active=False)
        with patch("app.api.auth.UserRepository") as MockRepo:
            MockRepo.return_value.get_by_username = AsyncMock(return_value=mock_user)
            resp = await client.post("/auth/token",
                json={"username": "alice", "password": "password123"})
        assert resp.status_code == 403

    @pytest.mark.asyncio
    async def test_returned_token_is_valid_jwt(self, client):
        mock_user = _make_mock_user()
        with patch("app.api.auth.UserRepository") as MockRepo:
            MockRepo.return_value.get_by_username = AsyncMock(return_value=mock_user)
            resp = await client.post("/auth/token",
                json={"username": "alice", "password": "password123"})
        assert resp.status_code == 200
        token = resp.json()["access_token"]
        from app.core.security import decode_token
        data = decode_token(token)
        assert data.user_id == 1
        assert data.username == "alice"


class TestJWTValidation:

    def test_missing_token_raises(self):
        from app.core.security import decode_token
        with pytest.raises(ValueError):
            decode_token("")

    def test_garbage_token_raises(self):
        from app.core.security import decode_token
        with pytest.raises(ValueError):
            decode_token("not.a.jwt")

    def test_expired_token_raises(self):
        from jose import jwt
        from datetime import timedelta
        from app.core.config import get_settings
        from app.core.security import decode_token
        s = get_settings()
        payload = {
            "sub": "1", "username": "alice",
            "exp": datetime.now(timezone.utc) - timedelta(seconds=1),
            "iat": datetime.now(timezone.utc) - timedelta(minutes=5),
        }
        expired = jwt.encode(payload, s.jwt_secret_key, algorithm=s.jwt_algorithm)
        with pytest.raises(ValueError, match="expired"):
            decode_token(expired)

    def test_valid_token_decodes(self):
        from app.core.security import create_access_token, decode_token
        token = create_access_token(user_id=7, username="bob")
        data = decode_token(token)
        assert data.user_id == 7
        assert data.username == "bob"
