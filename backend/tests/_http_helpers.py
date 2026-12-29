"""Shared HTTPX AsyncClient helper for tests calling strict @idempotent write routes."""

from __future__ import annotations

import uuid
from typing import Any

from httpx import ASGITransport, AsyncClient, Request

from app.core.idempotency import IDEMPOTENCY_HEADER


async def inject_default_idempotency_key(request: Request) -> None:
    """Attach a fresh UUIDv4 Idempotency-Key on POST/PUT/PATCH unless already set by test."""
    if request.method in ("POST", "PUT", "PATCH") and IDEMPOTENCY_HEADER not in request.headers:
        request.headers[IDEMPOTENCY_HEADER] = str(uuid.uuid4())


def make_idempotent_async_client(app: Any, *, base_url: str = "http://test") -> AsyncClient:
    """Return an AsyncClient that mirrors frontend `http.ts` UUIDv4 Idempotency-Key injection."""
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url=base_url,
        event_hooks={"request": [inject_default_idempotency_key]},
    )
