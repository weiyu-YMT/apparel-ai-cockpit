"""Live PG16 constraint, partial unique index, Decimal precision, optimistic lock, and RBAC privilege tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import get_settings
from app.core.database import create_app_engine
from app.models import (
    ALL_ORM_MODELS,
    CfgCheckRuleDict,
    GovAlertTicket,
    GovAuditLog,
    ProdSampleGarment,
    ProdSampleLoanLog,
    ProdSkuMaster,
    ProdSpuMaster,
    SysUser,
)

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
ALL_22_TABLE_NAMES = tuple(model.__tablename__ for model in ALL_ORM_MODELS)


@pytest.mark.integration
@pytest.mark.parametrize("table_name", ALL_22_TABLE_NAMES)
async def test_app_rw_user_cannot_delete_from_any_of_22_tables(table_name: str) -> None:
    """REQ-005/018/030: app_rw_user has physical DELETE revoked across all 22 domain tables."""
    engine = create_app_engine(get_settings())
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                with pytest.raises(DBAPIError) as exc:
                    async with conn.begin_nested():
                        await conn.execute(text(f"DELETE FROM {table_name} WHERE id = -1"))
                assert "permission denied" in str(exc.value).lower()
            finally:
                await tx.rollback()
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_app_rw_user_append_only_tables_and_alembic_version_lockdown() -> None:
    """gov_audit_log & prod_sample_loan_log allow INSERT+SELECT only; alembic_version is SELECT-only."""
    engine = create_app_engine(get_settings())
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                async with AsyncSession(bind=conn, expire_on_commit=False) as session:
                    # 1. gov_audit_log: INSERT + SELECT succeed
                    trace = f"req-dev002{uuid.uuid4().hex[:6]}"
                    audit_row = GovAuditLog(
                        trace_id=trace,
                        module_code="M00_DATA",
                        action_code="DEV002_TAMPER_CHECK",
                        entity_type="sys_user",
                        entity_id="0",
                        operator_id=0,
                        operator_name_role="pytest",
                        client_ip="127.0.0.1",
                    )
                    session.add(audit_row)
                    await session.flush()
                    assert audit_row.id > 0

                    fetched_audit = (
                        await session.execute(
                            select(GovAuditLog).where(GovAuditLog.id == audit_row.id)
                        )
                    ).scalar_one()
                    assert fetched_audit.trace_id == trace

                    # gov_audit_log UPDATE & DELETE denied
                    with pytest.raises(DBAPIError) as upd_audit:
                        async with conn.begin_nested():
                            await conn.execute(
                                text("UPDATE gov_audit_log SET action_code = 'HACK' WHERE id = :id"),
                                {"id": audit_row.id},
                            )
                    assert "permission denied" in str(upd_audit.value).lower()

                    with pytest.raises(DBAPIError) as del_audit:
                        async with conn.begin_nested():
                            await conn.execute(
                                text("DELETE FROM gov_audit_log WHERE id = :id"),
                                {"id": audit_row.id},
                            )
                    assert "permission denied" in str(del_audit.value).lower()

                    # 2. prod_sample_loan_log: INSERT + SELECT succeed; UPDATE & DELETE denied
                    sample = ProdSampleGarment(
                        sample_code=f"SMP-TEST-{uuid.uuid4().hex[:8]}",
                        temp_style_name="测试样衣-驼色M",
                    )
                    session.add(sample)
                    await session.flush()

                    loan = ProdSampleLoanLog(
                        sample_id=sample.id,
                        action_type="BORROW",
                        borrower_user_id=2005,
                        loan_purpose="SHOOTING",
                        from_status="IN_LIBRARY",
                        to_status="PENDING_SHOOTING",
                        condition_remark="完好无污渍",
                    )
                    session.add(loan)
                    await session.flush()
                    assert loan.id > 0

                    fetched_loan = (
                        await session.execute(
                            select(ProdSampleLoanLog).where(ProdSampleLoanLog.id == loan.id)
                        )
                    ).scalar_one()
                    assert fetched_loan.action_type == "BORROW"

                    with pytest.raises(DBAPIError) as upd_loan:
                        async with conn.begin_nested():
                            await conn.execute(
                                text(
                                    "UPDATE prod_sample_loan_log SET condition_remark = 'tamper' "
                                    "WHERE id = :id"
                                ),
                                {"id": loan.id},
                            )
                    assert "permission denied" in str(upd_loan.value).lower()

                    with pytest.raises(DBAPIError) as del_loan:
                        async with conn.begin_nested():
                            await conn.execute(
                                text("DELETE FROM prod_sample_loan_log WHERE id = :id"),
                                {"id": loan.id},
                            )
                    assert "permission denied" in str(del_loan.value).lower()

                # 3. alembic_version: SELECT succeeds; INSERT/UPDATE/DELETE denied
                ver = (
                    await conn.execute(text("SELECT version_num FROM alembic_version"))
                ).scalar_one()
                assert ver == "20261225_0001"

                for stmt in (
                    "INSERT INTO alembic_version (version_num) VALUES ('bad_rev')",
                    "UPDATE alembic_version SET version_num = 'bad_rev'",
                    "DELETE FROM alembic_version",
                ):
                    with pytest.raises(DBAPIError) as av_exc:
                        async with conn.begin_nested():
                            await conn.execute(text(stmt))
                    assert "permission denied" in str(av_exc.value).lower()
            finally:
                await tx.rollback()
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_uk_gov_alert_active_dedup_prevents_storm_and_allows_new_after_close() -> None:
    """RULE-003: partial unique index blocks duplicate open ticket, allows new ticket after close."""
    engine = create_app_engine(get_settings())
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                async with AsyncSession(bind=conn, expire_on_commit=False) as session:
                    entity_key = f"SPU-DEDUP-{uuid.uuid4().hex[:8]}"
                    deadline = datetime.now(SHANGHAI_TZ) + timedelta(hours=4)

                    first = GovAlertTicket(
                        ticket_no=f"TKT-TEST-A-{uuid.uuid4().hex[:6]}",
                        rule_code="CHK-021",
                        dept_name="视觉组",
                        severity_level="HIGH",
                        target_entity_type="SPU",
                        target_entity_key=entity_key,
                        error_summary="详情页成分与吊牌不一致",
                        assignee_user_id=2005,
                        sla_deadline=deadline,
                        ticket_status="DETECTED",
                    )
                    session.add(first)
                    await session.flush()

                    # Second active ticket for same (rule_code, target_entity_key) MUST fail
                    dup = GovAlertTicket(
                        ticket_no=f"TKT-TEST-B-{uuid.uuid4().hex[:6]}",
                        rule_code="CHK-021",
                        dept_name="视觉组",
                        severity_level="HIGH",
                        target_entity_type="SPU",
                        target_entity_key=entity_key,
                        error_summary="重复触发应被防风暴唯一索引阻断",
                        assignee_user_id=2005,
                        sla_deadline=deadline,
                        ticket_status="DISPATCHED",
                    )
                    with pytest.raises(IntegrityError) as dup_exc:
                        async with session.begin_nested():
                            session.add(dup)
                            await session.flush()
                    assert "uk_gov_alert_active_dedup" in str(dup_exc.value)

                    # Once closed, a subsequent alert for the same object MUST succeed
                    first.ticket_status = "CLOSED"
                    await session.flush()

                    second = GovAlertTicket(
                        ticket_no=f"TKT-TEST-C-{uuid.uuid4().hex[:6]}",
                        rule_code="CHK-021",
                        dept_name="视觉组",
                        severity_level="HIGH",
                        target_entity_type="SPU",
                        target_entity_key=entity_key,
                        error_summary="历史工单已闭环后的新触发",
                        assignee_user_id=2005,
                        sla_deadline=deadline,
                        ticket_status="DETECTED",
                    )
                    session.add(second)
                    await session.flush()
                    assert second.id > first.id

                    # Once archived as false positive, another active alert MUST also succeed
                    second.ticket_status = "FALSE_POSITIVE_ARCHIVED"
                    await session.flush()

                    third = GovAlertTicket(
                        ticket_no=f"TKT-TEST-D-{uuid.uuid4().hex[:6]}",
                        rule_code="CHK-021",
                        dept_name="视觉组",
                        severity_level="HIGH",
                        target_entity_type="SPU",
                        target_entity_key=entity_key,
                        error_summary="误报归档后的新触发",
                        assignee_user_id=2005,
                        sla_deadline=deadline,
                        ticket_status="DETECTED",
                    )
                    session.add(third)
                    await session.flush()
                    assert third.id > second.id
            finally:
                await tx.rollback()
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_db_check_constraints_reject_invalid_domain_values() -> None:
    """PostgreSQL CHECK constraints physically reject invalid enums, prices, and SLA values."""
    engine = create_app_engine(get_settings())
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                async with AsyncSession(bind=conn, expire_on_commit=False) as session:
                    # 1. Invalid sys_user.dept_code
                    with pytest.raises(IntegrityError):
                        async with session.begin_nested():
                            session.add(
                                SysUser(
                                    username=f"bad_dept_{uuid.uuid4().hex[:6]}",
                                    real_name="测试",
                                    dept_code="INVALID_DEPT",
                                )
                            )
                            await session.flush()

                    # 2. Invalid cfg_check_rule_dict.sla_hours <= 0
                    with pytest.raises(IntegrityError):
                        async with session.begin_nested():
                            session.add(
                                CfgCheckRuleDict(
                                    rule_code=f"CHK-BAD-{uuid.uuid4().hex[:6]}",
                                    orig_seq_label="99",
                                    item_tier="MGMT_CHECK",
                                    dept_name="运营组",
                                    item_title="非法SLA测试",
                                    severity_level="LOW",
                                    sla_hours=0,
                                )
                            )
                            await session.flush()

                    # 3. Invalid prod_sku_master daily_sell_price > tag_orig_price & oversell_factor_k
                    spu = ProdSpuMaster(
                        spu_code=f"SPU-CHK-{uuid.uuid4().hex[:6]}",
                        spu_name="约束测试大衣",
                        category_path="女装>毛呢外套",
                    )
                    session.add(spu)
                    await session.flush()

                    with pytest.raises(IntegrityError):
                        async with session.begin_nested():
                            session.add(
                                ProdSkuMaster(
                                    spu_id=spu.id,
                                    spu_code=spu.spu_code,
                                    skc_color_code="C01",
                                    color_name="驼色",
                                    size_code="M",
                                    sku_code=f"SKU-BADP-{uuid.uuid4().hex[:6]}",
                                    tag_orig_price=Decimal("1000.00"),
                                    daily_sell_price=Decimal("1200.00"),
                                    promo_floor_price=Decimal("900.00"),
                                )
                            )
                            await session.flush()

                    with pytest.raises(IntegrityError):
                        async with session.begin_nested():
                            session.add(
                                ProdSkuMaster(
                                    spu_id=spu.id,
                                    spu_code=spu.spu_code,
                                    skc_color_code="C02",
                                    color_name="藏青",
                                    size_code="L",
                                    sku_code=f"SKU-BADK-{uuid.uuid4().hex[:6]}",
                                    oversell_factor_k=Decimal("99.00"),
                                    tag_orig_price=Decimal("1999.00"),
                                    daily_sell_price=Decimal("1299.00"),
                                    promo_floor_price=Decimal("1099.00"),
                                )
                            )
                            await session.flush()

                    # 4. Invalid gov_alert_ticket.severity_level
                    with pytest.raises(IntegrityError):
                        async with session.begin_nested():
                            session.add(
                                GovAlertTicket(
                                    ticket_no=f"TKT-BADSEV-{uuid.uuid4().hex[:6]}",
                                    rule_code="CHK-021",
                                    dept_name="视觉组",
                                    severity_level="CRITICAL",
                                    target_entity_type="SPU",
                                    target_entity_key="SPU-X",
                                    error_summary="bad severity",
                                    assignee_user_id=2005,
                                    sla_deadline=datetime.now(SHANGHAI_TZ),
                                )
                            )
                            await session.flush()
            finally:
                await tx.rollback()
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_numeric_decimal_precision_and_orm_optimistic_locking() -> None:
    """Verify NUMERIC columns round-trip as exact Python Decimal and version_id_col raises StaleDataError."""
    engine = create_app_engine(get_settings())
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                async with AsyncSession(bind=conn, expire_on_commit=False) as session:
                    spu = ProdSpuMaster(
                        spu_code=f"SPU-DEC-{uuid.uuid4().hex[:6]}",
                        spu_name="桑蚕丝羊毛双面呢大衣",
                        category_path="女装>毛呢外套>双面呢大衣",
                    )
                    session.add(spu)
                    await session.flush()
                    assert spu.version == 1

                    sku = ProdSkuMaster(
                        spu_id=spu.id,
                        spu_code=spu.spu_code,
                        skc_color_code="C01",
                        color_name="经典驼色",
                        size_code="M",
                        sku_code=f"SKU-DEC-{uuid.uuid4().hex[:6]}",
                        tag_orig_price=Decimal("1999.00"),
                        daily_sell_price=Decimal("1299.00"),
                        promo_floor_price=Decimal("1099.00"),
                        unit_cost_price=Decimal("320.00"),
                    )
                    session.add(sku)
                    await session.flush()

                    loaded_sku = (
                        await session.execute(
                            select(ProdSkuMaster).where(ProdSkuMaster.id == sku.id)
                        )
                    ).scalar_one()
                    assert isinstance(loaded_sku.unit_cost_price, Decimal)
                    assert loaded_sku.unit_cost_price == Decimal("320.00")
                    assert loaded_sku.tag_orig_price == Decimal("1999.00")
                    assert loaded_sku.daily_sell_price == Decimal("1299.00")
                    assert loaded_sku.promo_floor_price == Decimal("1099.00")
                    assert loaded_sku.oversell_factor_k == Decimal("3.00")

                    # Normal ORM update increments version 1 -> 2 automatically
                    spu.spu_name = "双面呢大衣V2"
                    await session.flush()
                    assert spu.version == 2

                    # Simulate concurrent writer bumping version 2 -> 3 directly in DB
                    await conn.execute(
                        text(
                            "UPDATE prod_spu_master SET version = version + 1 "
                            "WHERE id = :id"
                        ),
                        {"id": spu.id},
                    )

                    # Stale ORM flush MUST raise StaleDataError (optimistic lock guard)
                    spu.spu_name = "并发脏写应被拦截"
                    with pytest.raises(StaleDataError):
                        async with session.begin_nested():
                            await session.flush()
            finally:
                if tx.is_active:
                    await tx.rollback()
    finally:
        await engine.dispose()
