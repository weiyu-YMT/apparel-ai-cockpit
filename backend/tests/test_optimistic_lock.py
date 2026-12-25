"""Live PG16 + HTTP DEV-004 optimistic lock `version` & 40901 conflict contract tests (TC-030)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.desensitize import SimpleUserContext, use_user_context
from app.core.optimistic_lock import (
    OptimisticLockConflictError,
    assert_version_match,
    update_with_version,
)
from app.main import create_app
from app.models import GovAlertTicket, ProdSkuMaster, ProdSpuMaster

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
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


@pytest.mark.unit
def test_assert_version_match_raises_40901_with_rule036_sanitized_latest_record() -> None:
    """Mismatch raises 409/40901 carrying expected/current/new_version and RULE-036-stripped record."""
    sku = ProdSkuMaster(
        id=101,
        spu_id=50088,
        spu_code="SPU-2026AW-088",
        skc_color_code="C01",
        color_name="经典驼色",
        size_code="M",
        sku_code="SKU-2026AW-088-C01-M",
        tag_orig_price=Decimal("1999.00"),
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("1099.00"),
        unit_cost_price=Decimal("320.00"),
        version=3,
    )

    # Matching version passes silently
    assert_version_match(sku, expected_version=3)

    # Unauthorized designer gets 40901 with cost field physically stripped from latest_record!
    designer_ctx = SimpleUserContext(user_id=2005, dept_code="VISUAL", roles=("ROLE_DESIGNER",))
    with use_user_context(designer_ctx), pytest.raises(OptimisticLockConflictError) as des_exc:
        assert_version_match(sku, expected_version=2)

    assert des_exc.value.http_status == 409
    assert des_exc.value.code == 40901
    data = des_exc.value.data
    assert data["entity_type"] == "prod_sku_master"
    assert data["entity_id"] == "101"
    assert data["expected_version"] == 2
    assert data["current_version"] == 3
    assert data["new_version"] == 3
    assert data["latest_record"]["sku_code"] == "SKU-2026AW-088-C01-M"
    assert "unit_cost_price" not in data["latest_record"]
    assert "320.00" not in str(data["latest_record"])

    # Authorized GM preserves exact Decimal string in latest_record
    gm_ctx = SimpleUserContext(user_id=9001, dept_code="GM_OFFICE", roles=("ROLE_GM",))
    with use_user_context(gm_ctx), pytest.raises(OptimisticLockConflictError) as gm_exc:
        assert_version_match(sku, expected_version=2)
    assert gm_exc.value.data["latest_record"]["unit_cost_price"] == "320.00"


@pytest.mark.integration
async def test_update_with_version_atomic_sql_tc030_scenario(db_session: AsyncSession) -> None:
    """TC-030: Supervisor A succeeds (v1->v2); Supervisor B with stale v1 gets 40901 & no dirty write."""
    pfx = uuid.uuid4().hex[:8]
    ticket = GovAlertTicket(
        ticket_no=f"TKT-OLOCK-{pfx}",
        rule_code="CHK-021",
        dept_name="视觉组",
        severity_level="HIGH",
        target_entity_type="SPU",
        target_entity_key=f"SPU-OL-{pfx}",
        error_summary="吊牌成分与详情页不一致",
        assignee_user_id=2005,
        sla_deadline=datetime.now(SHANGHAI_TZ) + timedelta(hours=4),
        ticket_status="PENDING_REVIEW",
    )
    db_session.add(ticket)
    await db_session.flush()
    assert ticket.version == 1

    # Supervisor A rejects with expected_version=1 -> atomic update bumps version 1 -> 2
    updated = await update_with_version(
        db_session,
        GovAlertTicket,
        entity_id=ticket.ticket_no,
        id_column="ticket_no",
        expected_version=1,
        values={"ticket_status": "REJECTED_REOPEN", "reject_count": 1},
        updated_by=3002,
    )
    assert updated is not None
    assert updated.version == 2
    assert updated.ticket_status == "REJECTED_REOPEN"

    # Supervisor B tries to approve with stale expected_version=1 -> HTTP 409 / 40901!
    with pytest.raises(OptimisticLockConflictError) as conflict_exc:
        await update_with_version(
            db_session,
            GovAlertTicket,
            entity_id=ticket.ticket_no,
            id_column="ticket_no",
            expected_version=1,
            values={"ticket_status": "CLOSED"},
            updated_by=9001,
        )

    assert conflict_exc.value.http_status == 409
    assert conflict_exc.value.code == 40901
    assert conflict_exc.value.data["expected_version"] == 1
    assert conflict_exc.value.data["current_version"] == 2
    assert conflict_exc.value.data["new_version"] == 2
    assert conflict_exc.value.data["latest_record"]["ticket_status"] == "REJECTED_REOPEN"

    # Verify DB state was NOT overwritten by stale write
    persisted = (
        await db_session.execute(
            select(GovAlertTicket).where(GovAlertTicket.ticket_no == ticket.ticket_no)
        )
    ).scalar_one()
    assert persisted.ticket_status == "REJECTED_REOPEN"
    assert persisted.version == 2

    # Non-existent entity returns None cleanly
    missing = await update_with_version(
        db_session,
        GovAlertTicket,
        entity_id="TKT-DOES-NOT-EXIST",
        id_column="ticket_no",
        expected_version=1,
        values={"ticket_status": "CLOSED"},
    )
    assert missing is None


@pytest.mark.integration
async def test_global_stale_data_error_handler_returns_http_409_40901(
    db_session: AsyncSession,
) -> None:
    """Uncaught SQLAlchemy StaleDataError is automatically converted into HTTP 409 / 40901 envelope."""
    spu = ProdSpuMaster(
        spu_code=f"SPU-STALE-{uuid.uuid4().hex[:8]}",
        spu_name="原版大衣",
        category_path="女装>外套",
    )
    db_session.add(spu)
    await db_session.flush()

    test_app = create_app()

    @test_app.post("/api/v1/_test/trigger-stale/{spu_id}")
    async def trigger_stale(
        spu_id: int,
        session: AsyncSession = Depends(get_db_session),
    ) -> dict[str, int]:
        loaded = (
            await session.execute(select(ProdSpuMaster).where(ProdSpuMaster.id == spu_id))
        ).scalar_one()
        # Concurrent direct DB bump invalidates loaded.version
        await session.execute(
            text("UPDATE prod_spu_master SET version = version + 1 WHERE id = :id"),
            {"id": spu_id},
        )
        loaded.spu_name = "过时版本写入"
        async with session.begin_nested():
            await session.flush()  # raises SQLAlchemy StaleDataError
        return {"version": loaded.version}

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    test_app.dependency_overrides[get_db_session] = _override_db
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        resp = await client.post(
            f"/api/v1/_test/trigger-stale/{spu.id}",
            headers={"X-Request-Id": "req-stale409010"},
        )

    assert resp.status_code == 409
    assert resp.headers["X-Request-Id"] == "req-stale409010"
    body = resp.json()
    assert body["code"] == 40901
    assert body["trace_id"] == "req-stale409010"
    assert body["data"]["reason"] == "optimistic_lock_stale_data"
