"""Live Redis 7.2 + PG16 DEV-004 Idempotency-Key concurrency, replay, unlock, and RULE-036 tests."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import Depends, status
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.desensitize import COST_SENSITIVE_KEYS, SimpleUserContext, use_user_context
from app.core.exceptions import BizError, ErrorCode
from app.core.idempotency import (
    IDEMPOTENCY_HEADER,
    REPLAY_HEADER,
    _build_replay_response,
    idempotent,
)
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.core.security import RoleCode, UserContext, build_user_context, create_access_token, get_current_user
from app.main import create_app
from app.models import ProdSpuMaster, SysUser
from app.schemas.common import ApiResponse


class _CreateSpuReq(BaseModel):
    spu_code: str
    spu_name: str
    category_path: str = "女装>大衣"


@pytest.fixture
async def clean_redis_keys() -> AsyncIterator[list[str]]:
    """Track created Redis keys and ensure zero leftover keys in DB 0 after each test."""
    await close_redis()
    keys_to_clean: list[str] = []
    yield keys_to_clean
    redis_client = get_redis()
    if keys_to_clean:
        await redis_client.delete(*keys_to_clean)
    # Also sweep any idem:API-TEST-* pattern defensively
    stale = [k async for k in redis_client.scan_iter(match="idem:API-TEST-*")]
    if stale:
        await redis_client.delete(*stale)
    await close_redis()


@pytest.fixture
async def rolled_back_session() -> AsyncIterator[AsyncSession]:
    engine = create_app_engine(get_settings())
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                async with AsyncSession(
                    bind=conn,
                    join_transaction_mode="create_savepoint",
                    expire_on_commit=False,
                ) as session:
                    yield session
            finally:
                if tx.is_active:
                    await tx.rollback()
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_idempotency_10_way_concurrent_write_executes_once_and_replays_9_times(
    clean_redis_keys: list[str],
    rolled_back_session: AsyncSession,
) -> None:
    """10 concurrent requests with identical Idempotency-Key execute DB write ONCE and replay 9x."""
    exec_count = 0
    spu_code = f"SPU-IDEM-{uuid.uuid4().hex[:8]}"
    idem_key = str(uuid.uuid4())
    clean_redis_keys.append(RedisKeys.idempotency_key("API-TEST-CONC", idem_key, scope="anon"))

    test_app = create_app()

    @test_app.post("/api/v1/_test/idem-create-spu")
    @idempotent(api_code="API-TEST-CONC", required=True)
    async def create_spu_route(
        body: _CreateSpuReq,
        session: AsyncSession = Depends(get_db_session),
    ) -> ApiResponse[dict[str, Any]]:
        nonlocal exec_count
        exec_count += 1
        # Simulate brief DB/IO latency so all 10 concurrent callers truly overlap
        await asyncio.sleep(0.06)
        spu = ProdSpuMaster(
            spu_code=body.spu_code,
            spu_name=body.spu_name,
            category_path=body.category_path,
        )
        session.add(spu)
        await session.flush()
        return ApiResponse[dict[str, Any]](
            data={"spu_id": spu.id, "spu_code": spu.spu_code, "exec_count": exec_count}
        )

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield rolled_back_session

    test_app.dependency_overrides[get_db_session] = _override_db
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        responses = await asyncio.gather(
            *[
                client.post(
                    "/api/v1/_test/idem-create-spu",
                    json={"spu_code": spu_code, "spu_name": "并发幂等测试大衣"},
                    headers={IDEMPOTENCY_HEADER: idem_key},
                )
                for _ in range(10)
            ]
        )

    assert exec_count == 1
    assert all(r.status_code == 200 for r in responses)

    replayed_flags = [r.headers.get(REPLAY_HEADER) for r in responses]
    assert replayed_flags.count("false") == 1
    assert replayed_flags.count("true") == 9

    first_data = responses[0].json()["data"]
    assert first_data["spu_code"] == spu_code
    assert first_data["exec_count"] == 1
    for r in responses[1:]:
        assert r.json()["data"] == first_data

    db_count = (
        await rolled_back_session.execute(
            select(func.count()).select_from(ProdSpuMaster).where(ProdSpuMaster.spu_code == spu_code)
        )
    ).scalar_one()
    assert db_count == 1

    redis_client = get_redis()
    ttl = await redis_client.ttl(clean_redis_keys[0])
    assert 86_300 < ttl <= 86_400


@pytest.mark.integration
async def test_idempotency_validation_payload_mismatch_and_optional_mode(
    clean_redis_keys: list[str],
) -> None:
    """Missing/bad key -> 422/40001; canonical JSON replays; payload mismatch -> 409/40901."""
    test_app = create_app()
    calls = 0

    @test_app.post("/api/v1/_test/idem-req")
    @idempotent(api_code="API-TEST-VAL", required=True)
    async def required_route(body: dict[str, Any]) -> ApiResponse[dict[str, Any]]:
        nonlocal calls
        calls += 1
        return ApiResponse[dict[str, Any]](data={"calls": calls, "echo": body})

    @test_app.post("/api/v1/_test/idem-opt")
    @idempotent(api_code="API-TEST-OPT", required=False)
    async def optional_route(body: dict[str, Any]) -> ApiResponse[dict[str, Any]]:
        return ApiResponse[dict[str, Any]](data={"ok": True, "echo": body})

    idem_key = str(uuid.uuid4())
    clean_redis_keys.append(RedisKeys.idempotency_key("API-TEST-VAL", idem_key, scope="anon"))

    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Missing & malformed Idempotency-Key -> HTTP 422 / 40001
        bad_header_cases: tuple[dict[str, str], ...] = (
            {},
            {IDEMPOTENCY_HEADER: "   "},
            {IDEMPOTENCY_HEADER: "short"},
            {IDEMPOTENCY_HEADER: "bad key!"},
        )
        for bad_headers in bad_header_cases:
            resp = await client.post("/api/v1/_test/idem-req", json={"a": 1}, headers=bad_headers)
            assert resp.status_code == 422
            assert resp.json()["code"] == 40001

        # Optional route works without header
        opt_resp = await client.post("/api/v1/_test/idem-opt", json={"x": 1})
        assert opt_resp.status_code == 200
        assert opt_resp.json()["data"]["ok"] is True

        # Initial call caches 200 response
        r1 = await client.post(
            "/api/v1/_test/idem-req",
            content=json.dumps({"a": 1, "b": 2}),
            headers={IDEMPOTENCY_HEADER: idem_key, "Content-Type": "application/json"},
        )
        assert r1.status_code == 200
        assert r1.headers.get(REPLAY_HEADER) == "false"

        # Canonical equivalent JSON (different key order) replays cleanly
        r2 = await client.post(
            "/api/v1/_test/idem-req",
            content=json.dumps({"b": 2, "a": 1}),
            headers={IDEMPOTENCY_HEADER: idem_key, "Content-Type": "application/json"},
        )
        assert r2.status_code == 200
        assert r2.headers.get(REPLAY_HEADER) == "true"
        assert calls == 1

        # Reusing same Idempotency-Key with DIFFERENT payload -> HTTP 409 / 40901
        r3 = await client.post(
            "/api/v1/_test/idem-req",
            json={"a": 999, "b": 2},
            headers={IDEMPOTENCY_HEADER: idem_key},
        )
        assert r3.status_code == 409
        assert r3.json()["code"] == 40901
        assert r3.json()["data"]["reason"] == "idempotency_payload_mismatch"


@pytest.mark.integration
async def test_idempotency_failed_first_request_releases_lock_and_allows_retry(
    clean_redis_keys: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failed 4xx/5xx first attempt releases Redis lock atomically; retry succeeds; active lock -> 40901."""
    test_app = create_app()
    attempt = 0

    @test_app.post("/api/v1/_test/idem-flaky")
    @idempotent(api_code="API-TEST-FAIL", required=True)
    async def flaky_route(body: dict[str, Any]) -> ApiResponse[dict[str, Any]]:
        nonlocal attempt
        attempt += 1
        if attempt == 1:
            raise BizError(ErrorCode.SUPPLIER_CAPACITY_NOT_VERIFIED, "未勾选供应商产能核实")
        if attempt == 2:
            raise RuntimeError("transient db blip")
        return ApiResponse[dict[str, Any]](data={"attempt": attempt, "po": body["po"]})

    idem_key = str(uuid.uuid4())
    redis_key = RedisKeys.idempotency_key("API-TEST-FAIL", idem_key, scope="anon")
    clean_redis_keys.append(redis_key)

    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Attempt 1: 422 BizError -> lock released
        r1 = await client.post(
            "/api/v1/_test/idem-flaky",
            json={"po": "PO-001"},
            headers={IDEMPOTENCY_HEADER: idem_key},
        )
        assert r1.status_code == 422
        assert r1.json()["code"] == 42220
        assert await get_redis().exists(redis_key) == 0

        # Attempt 2: 500 unhandled error -> lock released
        r2 = await client.post(
            "/api/v1/_test/idem-flaky",
            json={"po": "PO-001"},
            headers={IDEMPOTENCY_HEADER: idem_key},
        )
        assert r2.status_code == 500
        assert r2.json()["code"] == 50001
        assert await get_redis().exists(redis_key) == 0

        # Attempt 3: succeeds and caches result!
        r3 = await client.post(
            "/api/v1/_test/idem-flaky",
            json={"po": "PO-001"},
            headers={IDEMPOTENCY_HEADER: idem_key},
        )
        assert r3.status_code == 200
        assert r3.headers.get(REPLAY_HEADER) == "false"
        assert r3.json()["data"]["attempt"] == 3

        # Simulate stuck in-progress lock on a new key with short wait timeout -> 409 / 40901
        stuck_key = str(uuid.uuid4())
        stuck_redis_key = RedisKeys.idempotency_key("API-TEST-FAIL", stuck_key, scope="anon")
        clean_redis_keys.append(stuck_redis_key)
        await get_redis().set(
            stuck_redis_key,
            json.dumps({"state": "PROCESSING", "lock_token": "other", "request_hash": ""}),
            ex=10,
        )
        monkeypatch.setattr(get_settings(), "IDEMPOTENCY_WAIT_TIMEOUT_SEC", 0.08)
        r_stuck = await client.post(
            "/api/v1/_test/idem-flaky",
            json={"po": "PO-002"},
            headers={IDEMPOTENCY_HEADER: stuck_key},
        )
        assert r_stuck.status_code == 409
        assert r_stuck.json()["code"] == 40901
        assert r_stuck.json()["data"]["reason"] == "idempotency_in_progress"


@pytest.mark.integration
async def test_idempotency_cross_role_rule036_isolation_and_defensive_replay_strip(
    clean_redis_keys: list[str],
    rolled_back_session: AsyncSession,
) -> None:
    """GM cached cost response cannot leak to ROLE_DESIGNER reusing the same Idempotency-Key."""
    gm = SysUser(
        username=f"gm_{uuid.uuid4().hex[:8]}",
        real_name="王总",
        dept_code="GM_OFFICE",
        tier_level="GM",
        role_codes_json=[RoleCode.ROLE_GM.value],
    )
    designer = SysUser(
        username=f"des_{uuid.uuid4().hex[:8]}",
        real_name="李四",
        dept_code="VISUAL",
        tier_level="EMPLOYEE",
        role_codes_json=[RoleCode.ROLE_DESIGNER.value],
    )
    rolled_back_session.add_all([gm, designer])
    await rolled_back_session.flush()

    gm_token, _ = create_access_token(build_user_context(gm))
    des_token, _ = create_access_token(build_user_context(designer))
    shared_idem_key = str(uuid.uuid4())
    clean_redis_keys.extend(
        [
            RedisKeys.idempotency_key("API-TEST-COST", shared_idem_key, scope=f"u{gm.id}"),
            RedisKeys.idempotency_key("API-TEST-COST", shared_idem_key, scope=f"u{designer.id}"),
        ]
    )

    test_app = create_app()

    @test_app.post("/api/v1/_test/idem-cost", status_code=status.HTTP_201_CREATED)
    @idempotent(api_code="API-TEST-COST", required=True)
    async def cost_write_route(
        body: dict[str, Any],
        _user: UserContext = Depends(get_current_user),
    ) -> ApiResponse[dict[str, Any]]:
        return ApiResponse[dict[str, Any]](
            data={
                "spu_code": body["spu_code"],
                "unit_cost_price": "320.00",
                "total_order_amount": "96000.00",
                "settlement_terms_json": {"net_days": 30},
            }
        )

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield rolled_back_session

    test_app.dependency_overrides[get_db_session] = _override_db
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. GM executes first and caches authorized cost payload with HTTP 201 preserved
        r_gm = await client.post(
            "/api/v1/_test/idem-cost",
            json={"spu_code": "SPU-2026AW-088"},
            headers={"Authorization": f"Bearer {gm_token}", IDEMPOTENCY_HEADER: shared_idem_key},
        )
        assert r_gm.status_code == 201
        assert r_gm.headers.get(REPLAY_HEADER) == "false"
        assert r_gm.json()["data"]["unit_cost_price"] == "320.00"

        # 1b. GM replay preserves HTTP 201 and sets X-Idempotency-Replayed: true
        r_gm_replay = await client.post(
            "/api/v1/_test/idem-cost",
            json={"spu_code": "SPU-2026AW-088"},
            headers={"Authorization": f"Bearer {gm_token}", IDEMPOTENCY_HEADER: shared_idem_key},
        )
        assert r_gm_replay.status_code == 201
        assert r_gm_replay.headers.get(REPLAY_HEADER) == "true"
        assert r_gm_replay.json()["data"]["unit_cost_price"] == "320.00"

        # 2. Designer reuses SAME Idempotency-Key -> separate user scope & ZERO cost leakage!
        r_des = await client.post(
            "/api/v1/_test/idem-cost",
            json={"spu_code": "SPU-2026AW-088"},
            headers={"Authorization": f"Bearer {des_token}", IDEMPOTENCY_HEADER: shared_idem_key},
        )
        assert r_des.status_code == 201
        assert "320.00" not in r_des.text
        for key in COST_SENSITIVE_KEYS:
            assert key not in r_des.json()["data"]

        # Verify designer's Redis snapshot at rest never stores cost fields either
        des_redis_raw = await get_redis().get(
            RedisKeys.idempotency_key("API-TEST-COST", shared_idem_key, scope=f"u{designer.id}")
        )
        assert des_redis_raw is not None
        assert "unit_cost_price" not in des_redis_raw
        assert "320.00" not in des_redis_raw

    # 3. Direct unit check: defensive replay helper also strips cost fields for unauthorized ctx
    class _FakeState:
        user_ctx = SimpleUserContext(user_id=designer.id, dept_code="VISUAL", roles=("ROLE_DESIGNER",))

    class _FakeReq:
        state = _FakeState()

    with use_user_context(_FakeState.user_ctx):
        replayed = _build_replay_response(
            {
                "status_code": 200,
                "body": {"code": 0, "data": {"spu_code": "SPU-088", "unit_cost_price": "320.00"}},
            },
            _FakeReq(),  # type: ignore[arg-type]
        )
    decoded = json.loads(bytes(replayed.body))
    assert "unit_cost_price" not in decoded["data"]
    assert "320.00" not in bytes(replayed.body).decode("utf-8")
