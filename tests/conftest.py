"""
pytest configuration and shared fixtures.
"""

import asyncio
import pytest
import os

# Set test environment variables before any app imports
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-32-bytes-minimum!!")
os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("REDIS_HOST", "localhost")
os.environ.setdefault("DEBUG", "true")
os.environ.setdefault("LOG_LEVEL", "WARNING")  # quieter test output


@pytest.fixture(scope="session")
def event_loop_policy():
    return asyncio.DefaultEventLoopPolicy()


@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"
