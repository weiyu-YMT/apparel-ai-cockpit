"""Live PG16 + unit DEV-004 transactional `gov_audit_log` & snapshot redaction tests."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import (
    AUDIT_REDACTED_KEYS,
    audit_mutation,
    serialize_audit_snapshot,
    write_audit_log,
)
from app.core.config import get_settings
from app.core.database import create_app_engine
from app.core.logging import reset_trace_id, set_trace_id
from app.core.security import RoleCode, build_user_context, hash_password
from app.models import GovAuditLog, ProdSkuMaster, ProdSpuMaster, SysUser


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
def test_serialize_audit_snapshot_preserves_decimal_tz_and_strips_secrets() -> None:
    """Audit serializer preserves Decimal strings & +08:00 timestamps while stripping all secret keys."""
    user = SysUser(
        id=2005,
        username="emp_lisi",
        real_name="李四",
        password_hash=hash_password("UltraSecret#2026"),
        mobile_cipher="ENC_13812345678",
        dept_code="VISUAL",
        tier_level="EMPLOYEE",
        role_codes_json=["ROLE_DESIGNER"],
        created_at=datetime(2026, 12, 24, 12, 35, 0, tzinfo=UTC),
    )
    user_snap = serialize_audit_snapshot(user)
    assert user_snap["username"] == "emp_lisi"
    assert user_snap["created_at"] == "2026-12-24T20:35:00+08:00"
    assert "password_hash" not in user_snap
    assert "mobile_cipher" not in user_snap
    assert "UltraSecret" not in str(user_snap)
    assert "ENC_138" not in str(user_snap)

    sku = ProdSkuMaster(
        id=1,
        spu_id=50088,
        spu_code="SPU-2026AW-088",
        skc_color_code="C01",
        color_name="驼色",
        size_code="M",
        sku_code="SKU-2026AW-088-C01-M",
        tag_orig_price=Decimal("1999.00"),
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("1099.00"),
        unit_cost_price=Decimal("320.00"),
    )
    sku_snap = serialize_audit_snapshot(sku)
    assert sku_snap["unit_cost_price"] == "320.00"
    assert sku_snap["daily_sell_price"] == "1299.00"

    # Nested dict secret keys are also physically removed
    nested = serialize_audit_snapshot(
        {
            "ok_field": Decimal("12.34"),
            "nested": {k: "secret_val" for k in AUDIT_REDACTED_KEYS},
        }
    )
    assert nested["ok_field"] == "12.34"
    assert nested["nested"] == {}


@pytest.mark.integration
async def test_audit_mutation_same_transaction_atomicity_and_tamper_proofing(
    db_session: AsyncSession,
) -> None:
    """Audit row commits atomically with business write, rolls back on error, and denies UPDATE/DELETE."""
    gm_user = SysUser(
        username=f"aud_gm_{uuid.uuid4().hex[:8]}",
        real_name="王总",
        dept_code="GM_OFFICE",
        tier_level="GM",
        role_codes_json=[RoleCode.ROLE_GM.value],
    )
    spu = ProdSpuMaster(
        spu_code=f"SPU-AUD-{uuid.uuid4().hex[:8]}",
        spu_name="旧款双面呢大衣",
        category_path="女装>大衣",
    )
    db_session.add_all([gm_user, spu])
    await db_session.flush()
    gm_ctx = build_user_context(gm_user)

    # 1. Happy path: mutation + gov_audit_log committed together inside savepoint
    trace_ok = f"req-audok{uuid.uuid4().hex[:6]}"
    tok = set_trace_id(trace_ok)
    try:
        async with audit_mutation(
            db_session,
            module_code="M02_PRODUCT",
            action_code="SPU_TITLE_UPDATE",
            entity_type="prod_spu_master",
            entity_id=spu.spu_code,
            before_obj=spu,
            user_ctx=gm_ctx,
            client_ip="10.0.0.8",
        ) as am:
            spu.spu_name = "新款合规双面呢大衣"
            await db_session.flush()
            am.set_after(spu)

        assert am.audit_row is not None
        assert am.audit_row.id > 0

        stored = (
            await db_session.execute(
                select(GovAuditLog).where(GovAuditLog.trace_id == trace_ok)
            )
        ).scalar_one()
        assert stored.before_snapshot_json["spu_name"] == "旧款双面呢大衣"
        assert stored.after_snapshot_json["spu_name"] == "新款合规双面呢大衣"
        assert stored.before_snapshot_json["version"] == 1
        assert stored.after_snapshot_json["version"] == 2
        assert stored.operator_id == gm_user.id
        assert "ROLE_GM" in stored.operator_name_role
        assert stored.client_ip == "10.0.0.8"

        # Verify physical tamper-proofing on the newly written audit row
        with pytest.raises(DBAPIError) as upd_exc:
            async with db_session.begin_nested():
                await db_session.execute(
                    text("UPDATE gov_audit_log SET action_code = 'TAMPERED' WHERE id = :id"),
                    {"id": stored.id},
                )
        assert "permission denied" in str(upd_exc.value).lower()

        with pytest.raises(DBAPIError) as del_exc:
            async with db_session.begin_nested():
                await db_session.execute(
                    text("DELETE FROM gov_audit_log WHERE id = :id"),
                    {"id": stored.id},
                )
        assert "permission denied" in str(del_exc.value).lower()
    finally:
        reset_trace_id(tok)

    # 2. Failure rollback atomicity: exception inside tx rolls back BOTH business write and audit row
    trace_fail = f"req-audrb{uuid.uuid4().hex[:6]}"
    tok2 = set_trace_id(trace_fail)
    try:
        with pytest.raises(RuntimeError, match="forced failure"):
            async with db_session.begin_nested():
                spu.spu_name = "失败事务应回滚"
                await db_session.flush()
                await write_audit_log(
                    db_session,
                    module_code="M02_PRODUCT",
                    action_code="SPU_FAIL_ROLLBACK",
                    entity_type="prod_spu_master",
                    entity_id=spu.spu_code,
                    before_snapshot={"spu_name": "新款合规双面呢大衣"},
                    after_snapshot=spu,
                    user_ctx=gm_ctx,
                )
                raise RuntimeError("forced failure")

        # Audit row MUST NOT exist after rollback!
        orphan = (
            await db_session.execute(
                select(GovAuditLog).where(GovAuditLog.trace_id == trace_fail)
            )
        ).scalar_one_or_none()
        assert orphan is None

        # Business row MUST retain pre-failure value
        await db_session.refresh(spu)
        assert spu.spu_name == "新款合规双面呢大衣"
    finally:
        reset_trace_id(tok2)
