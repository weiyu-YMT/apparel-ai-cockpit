"""Shared pytest fixtures for async FastAPI client and clean resource teardown."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import dispose_db_engine
from app.core.redis_client import close_redis
from app.core.storage import close_storage
from app.main import app


@pytest.fixture
async def async_client() -> AsyncIterator[AsyncClient]:
    """Provide an HTTPX AsyncClient bound to the FastAPI app with clean pool lifecycle."""
    await dispose_db_engine()
    await close_redis()
    close_storage()
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    close_storage()
    await close_redis()
    await dispose_db_engine()
