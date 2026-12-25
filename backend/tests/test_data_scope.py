"""Live PG16 SQLAlchemy 2.0 row-level DataScope isolation tests (rolled-back transactions)."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.data_scope import (
    apply_alert_ticket_scope,
    apply_channel_scope,
    apply_dept_scope,
    apply_purchase_order_scope,
)
from app.core.database import create_app_engine
from app.core.security import RoleCode, build_user_context
from app.models import (
    GovAlertTicket,
    OpsChannelListing,
    ProcPurchaseOrder,
    ProdSpuMaster,
    SupSupplierProfile,
    SysUser,
    VisAssetPackage,
)

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """Rolled-back app_rw_user session ensuring zero leftover rows in live PG16."""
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


async def _mk_user(
    session: AsyncSession,
    *,
    roles: list[str],
    dept: str,
    tier: str = "EMPLOYEE",
    channels: list[str] | None = None,
) -> SysUser:
    u = SysUser(
        username=f"ds_{uuid.uuid4().hex[:10]}",
        real_name=f"用户-{dept}",
        dept_code=dept,
        tier_level=tier,
        role_codes_json=roles,
        managed_channels_json=channels or [],
    )
    session.add(u)
    await session.flush()
    return u


@pytest.mark.integration
async def test_alert_ticket_data_scope_dept_assignee_and_cross_dept_collab(
    db_session: AsyncSession,
) -> None:
    """Verify GM/Compliance full scope, Dept Head dept+notified scope, Warehouse QC, and Specialist scope."""
    gm = build_user_context(await _mk_user(db_session, roles=[RoleCode.ROLE_GM.value], dept="GM_OFFICE", tier="GM"))
    compliance = build_user_context(
        await _mk_user(db_session, roles=[RoleCode.ROLE_COMPLIANCE.value], dept="COMPLIANCE", tier="MANAGEMENT")
    )
    visual_head = build_user_context(
        await _mk_user(db_session, roles=[RoleCode.ROLE_DEPT_HEAD.value], dept="VISUAL", tier="MANAGEMENT")
    )
    proc_head = build_user_context(
        await _mk_user(db_session, roles=[RoleCode.ROLE_DEPT_HEAD.value], dept="PROC", tier="MANAGEMENT")
    )
    designer_a = build_user_context(
        await _mk_user(db_session, roles=[RoleCode.ROLE_DESIGNER.value], dept="VISUAL")
    )
    warehouse_qc = build_user_context(
        await _mk_user(db_session, roles=[RoleCode.ROLE_WAREHOUSE_QC.value], dept="WAREHOUSE")
    )

    deadline = datetime.now(SHANGHAI_TZ) + timedelta(hours=4)
    pfx = uuid.uuid4().hex[:6]

    t_visual = GovAlertTicket(
        ticket_no=f"TKT-VIS-{pfx}",
        rule_code="CHK-021",
        dept_name="视觉组",
        severity_level="HIGH",
        target_entity_type="SPU",
        target_entity_key=f"SPU-V-{pfx}",
        error_summary="视觉吊牌成分不符",
        assignee_user_id=designer_a.user_id,
        notify_roles_snapshot="总经理+合规",
        sla_deadline=deadline,
    )
    t_ops_notify_proc = GovAlertTicket(
        ticket_no=f"TKT-OPS-{pfx}",
        rule_code="CHK-006",
        dept_name="运营组",
        severity_level="MEDIUM",
        target_entity_type="SKU",
        target_entity_key=f"SKU-O-{pfx}",
        error_summary="库存低于安全线通知采购主管",
        assignee_user_id=999999,
        notify_roles_snapshot="采购主管+运营主管+总经理",
        sla_deadline=deadline,
    )
    t_cs_qc = GovAlertTicket(
        ticket_no=f"TKT-CS-{pfx}",
        rule_code="CHK-036",
        dept_name="客服组",
        severity_level="MEDIUM",
        target_entity_type="QC_DEFECT",
        target_entity_key=f"SPU-Q-{pfx}",
        error_summary="高频次品推送后道仓管",
        assignee_user_id=888888,
        notify_roles_snapshot="客服主管+后道仓管(采购知会)",
        sla_deadline=deadline,
    )
    db_session.add_all([t_visual, t_ops_notify_proc, t_cs_qc])
    await db_session.flush()

    test_nos = {t_visual.ticket_no, t_ops_notify_proc.ticket_no, t_cs_qc.ticket_no}

    async def _visible_nos(ctx) -> set[str]:  # type: ignore[no-untyped-def]
        base_stmt = select(GovAlertTicket.ticket_no).where(GovAlertTicket.ticket_no.in_(test_nos))
        scoped = apply_alert_ticket_scope(base_stmt, ctx)
        return set((await db_session.execute(scoped)).scalars().all())

    assert await _visible_nos(gm) == test_nos
    assert await _visible_nos(compliance) == test_nos
    assert await _visible_nos(visual_head) == {t_visual.ticket_no}
    # PROC dept head sees cross-dept OPS inventory ticket because notify_roles_snapshot includes 采购主管
    assert await _visible_nos(proc_head) == {t_ops_notify_proc.ticket_no}
    assert await _visible_nos(designer_a) == {t_visual.ticket_no}
    assert await _visible_nos(warehouse_qc) == {t_cs_qc.ticket_no}

    # Verify apply_dept_scope with Chinese dept_name mapping
    dept_stmt = apply_dept_scope(
        select(GovAlertTicket.ticket_no).where(GovAlertTicket.ticket_no.in_(test_nos)),
        GovAlertTicket.dept_name,
        visual_head,
        use_chinese_name=True,
    )
    assert set((await db_session.execute(dept_stmt)).scalars().all()) == {t_visual.ticket_no}


@pytest.mark.integration
async def test_channel_data_scope_enforces_managed_channels_and_fail_closed(
    db_session: AsyncSession,
) -> None:
    """ROLE_OPS_CHANNEL sees only managed_channels; empty list fails closed (0 rows); ALL sees all."""
    ops_tmall = build_user_context(
        await _mk_user(
            db_session,
            roles=[RoleCode.ROLE_OPS_CHANNEL.value],
            dept="OPS",
            channels=["TMALL", "XIAOHONGSHU"],
        )
    )
    ops_empty = build_user_context(
        await _mk_user(
            db_session,
            roles=[RoleCode.ROLE_OPS_CHANNEL.value],
            dept="OPS",
            channels=[],
        )
    )
    ops_all = build_user_context(
        await _mk_user(
            db_session,
            roles=[RoleCode.ROLE_OPS_CHANNEL.value],
            dept="OPS",
            channels=["ALL"],
        )
    )
    gm = build_user_context(
        await _mk_user(db_session, roles=[RoleCode.ROLE_GM.value], dept="GM_OFFICE", tier="GM")
    )

    pfx = uuid.uuid4().hex[:6]
    spu = ProdSpuMaster(
        spu_code=f"SPU-CH-{pfx}",
        spu_name="渠道隔离测试款",
        category_path="女装>外套",
    )
    db_session.add(spu)
    await db_session.flush()

    pkg = VisAssetPackage(spu_id=spu.id, spu_code=spu.spu_code, package_version=1)
    db_session.add(pkg)
    await db_session.flush()

    channels = ("DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU")
    for ch in channels:
        db_session.add(
            OpsChannelListing(
                spu_id=spu.id,
                spu_code=spu.spu_code,
                asset_package_id=pkg.id,
                channel_code=ch,
                channel_title=f"{ch}-测试大衣",
            )
        )
    await db_session.flush()

    async def _visible_channels(ctx) -> set[str]:  # type: ignore[no-untyped-def]
        stmt = apply_channel_scope(
            select(OpsChannelListing.channel_code).where(OpsChannelListing.spu_id == spu.id),
            OpsChannelListing.channel_code,
            ctx,
        )
        return set((await db_session.execute(stmt)).scalars().all())

    assert await _visible_channels(ops_tmall) == {"TMALL", "XIAOHONGSHU"}
    assert await _visible_channels(ops_empty) == set()  # fail-closed!
    assert await _visible_channels(ops_all) == set(channels)
    assert await _visible_channels(gm) == set(channels)


@pytest.mark.integration
async def test_purchase_order_data_scope_isolates_proc_specs_and_blocks_unauthorized(
    db_session: AsyncSession,
) -> None:
    """PO scope: GM & PROC/PROD heads see all; PROC_SPEC sees own POs; visual/CS/SysAdmin see 0."""
    gm = build_user_context(await _mk_user(db_session, roles=[RoleCode.ROLE_GM.value], dept="GM_OFFICE", tier="GM"))
    proc_head = build_user_context(
        await _mk_user(db_session, roles=[RoleCode.ROLE_DEPT_HEAD.value], dept="PROC", tier="MANAGEMENT")
    )
    prod_head = build_user_context(
        await _mk_user(db_session, roles=[RoleCode.ROLE_DEPT_HEAD.value], dept="PROD", tier="MANAGEMENT")
    )
    visual_head = build_user_context(
        await _mk_user(db_session, roles=[RoleCode.ROLE_DEPT_HEAD.value], dept="VISUAL", tier="MANAGEMENT")
    )
    proc_a = build_user_context(await _mk_user(db_session, roles=[RoleCode.ROLE_PROC_SPEC.value], dept="PROC"))
    proc_b = build_user_context(await _mk_user(db_session, roles=[RoleCode.ROLE_PROC_SPEC.value], dept="PROC"))
    designer = build_user_context(await _mk_user(db_session, roles=[RoleCode.ROLE_DESIGNER.value], dept="VISUAL"))
    sys_admin = build_user_context(
        await _mk_user(db_session, roles=[RoleCode.ROLE_SYS_ADMIN.value], dept="IT", tier="ADMIN")
    )

    pfx = uuid.uuid4().hex[:6]
    supplier = SupSupplierProfile(
        supplier_code=f"SUP-DS-{pfx}",
        supplier_name="杭州测试服饰厂",
        profile_status="ACTIVE",
    )
    spu = ProdSpuMaster(
        spu_code=f"SPU-PO-{pfx}",
        spu_name="采购隔离测试款",
        category_path="女装>大衣",
    )
    db_session.add_all([supplier, spu])
    await db_session.flush()

    po_a = ProcPurchaseOrder(
        po_no=f"PO-A-{pfx}",
        spu_id=spu.id,
        spu_code=spu.spu_code,
        supplier_id=supplier.id,
        manual_total_order_qty=100,
        unit_cost_price=Decimal("320.00"),
        total_order_amount=Decimal("32000.00"),
        promised_delivery_date=date(2026, 12, 31),
        latest_eta_date=date(2026, 12, 31),
        created_by=proc_a.user_id,
    )
    po_b = ProcPurchaseOrder(
        po_no=f"PO-B-{pfx}",
        spu_id=spu.id,
        spu_code=spu.spu_code,
        supplier_id=supplier.id,
        manual_total_order_qty=200,
        unit_cost_price=Decimal("310.00"),
        total_order_amount=Decimal("62000.00"),
        promised_delivery_date=date(2026, 12, 31),
        latest_eta_date=date(2026, 12, 31),
        created_by=proc_b.user_id,
    )
    db_session.add_all([po_a, po_b])
    await db_session.flush()

    target_pos = {po_a.po_no, po_b.po_no}

    async def _visible_pos(ctx) -> set[str]:  # type: ignore[no-untyped-def]
        stmt = apply_purchase_order_scope(
            select(ProcPurchaseOrder.po_no).where(ProcPurchaseOrder.po_no.in_(target_pos)),
            ctx,
        )
        return set((await db_session.execute(stmt)).scalars().all())

    assert await _visible_pos(gm) == target_pos
    assert await _visible_pos(proc_head) == target_pos
    assert await _visible_pos(prod_head) == target_pos
    assert await _visible_pos(proc_a) == {po_a.po_no}
    assert await _visible_pos(proc_b) == {po_b.po_no}
    assert await _visible_pos(visual_head) == set()
    assert await _visible_pos(designer) == set()
    assert await _visible_pos(sys_admin) == set()
