"""Unit tests for Spec 02 error code envelope, trace_id middleware, SW-001~007 config & Decimal."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi import FastAPI, Query
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.exceptions import BizError, ErrorCode, register_exception_handlers
from app.core.logging import generate_trace_id, reset_trace_id, set_trace_id
from app.core.redis_client import RedisKeys
from app.schemas.common import PaginatedData, PaginationParams, quantize_money, to_shanghai_iso


def _make_error_test_app() -> FastAPI:
    test_app = FastAPI()

    @test_app.middleware("http")
    async def trace_mw(request, call_next):  # type: ignore[no-untyped-def]
        incoming = request.headers.get("X-Request-Id", "").strip()
        tid = incoming or generate_trace_id()
        token = set_trace_id(tid)
        try:
            resp = await call_next(request)
            resp.headers["X-Request-Id"] = tid
            return resp
        finally:
            reset_trace_id(token)

    register_exception_handlers(test_app)

    @test_app.get("/biz/{code}")
    async def raise_biz(code: int) -> None:
        raise BizError(ErrorCode(code), f"触发业务错误 {code}")

    @test_app.get("/validate")
    async def validate_param(page: int = Query(..., ge=1)) -> dict[str, int]:
        return {"page": page}

    @test_app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("unexpected failure")

    return test_app


@pytest.mark.unit
@pytest.mark.parametrize(
    ("biz_code", "expected_http"),
    [
        (40101, 401),
        (40301, 403),
        (40303, 403),
        (40901, 409),
        (42206, 422),
        (42207, 422),
        (42213, 422),
        (42220, 422),
        (50201, 502),
        (50301, 503),
    ],
)
async def test_biz_error_envelope_and_http_mapping(biz_code: int, expected_http: int) -> None:
    """Spec 02 five-digit error codes map to exact HTTP status codes and unified JSON envelope."""
    test_app = _make_error_test_app()
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(f"/biz/{biz_code}", headers={"X-Request-Id": "req-errcheck001"})
    assert resp.status_code == expected_http
    assert resp.headers["X-Request-Id"] == "req-errcheck001"
    body = resp.json()
    assert body["code"] == biz_code
    assert body["trace_id"] == "req-errcheck001"
    assert body["data"] is None


@pytest.mark.unit
async def test_validation_and_unhandled_exceptions_use_unified_envelope() -> None:
    """Validation errors return 422/40001; unhandled exceptions return 500/50001."""
    test_app = _make_error_test_app()
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        val_resp = await client.get("/validate?page=0")
        assert val_resp.status_code == 422
        assert val_resp.json()["code"] == 40001
        assert val_resp.json()["trace_id"].startswith("req-")

        boom_resp = await client.get("/boom")
        assert boom_resp.status_code == 500
        assert boom_resp.json()["code"] == 50001
        assert "unexpected failure" not in boom_resp.json()["message"]


@pytest.mark.unit
def test_feature_switches_and_common_helpers() -> None:
    """SW-001~007 config toggles, Decimal rounding, pagination, timezone, and RedisKeys."""
    cfg_hard = Settings(INTERCEPT_OBSERVATION_ONLY=False, ALLOW_PLATFORM_WRITE_API=False)
    assert cfg_hard.hard_intercept_enabled is True
    assert cfg_hard.ALLOW_PLATFORM_WRITE_API is False
    assert cfg_hard.AI_ENGINE_TIMEOUT_SEC == 10.0

    cfg_obs = Settings(INTERCEPT_OBSERVATION_ONLY=True)
    assert cfg_obs.hard_intercept_enabled is False

    assert quantize_money(Decimal("320.005")) == Decimal("320.01")
    assert to_shanghai_iso(datetime(2026, 12, 24, 12, 35, 0, tzinfo=UTC)) == (
        "2026-12-24T20:35:00+08:00"
    )

    page = PaginationParams()
    assert page.page == 1
    assert page.page_size == 20

    paginated = PaginatedData[str](total=1, page=1, page_size=20, records=["SPU-2026AW-088"])
    assert paginated.model_dump() == {
        "total": 1,
        "page": 1,
        "page_size": 20,
        "records": ["SPU-2026AW-088"],
    }

    assert RedisKeys.idempotency_key("API-030", "abc") == "idem:API-030:abc"
    assert RedisKeys.job_lock_key("inv_recalc") == "lock:job:inv_recalc"
    assert RedisKeys.cs_spu_card_key("SPU-2026AW-088") == "cs:spu_card:SPU-2026AW-088"
    assert RedisKeys.alert_escalate_cd_key("TKT-001") == "alert:escalate_cd:TKT-001"
