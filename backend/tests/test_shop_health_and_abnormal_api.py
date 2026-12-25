"""Live PG16 + Redis E2E tests for DEV-027: REQ-053 (CHK-048), REQ-040 (CHK-009), REQ-041 (CHK-010).

Covers:
1. TC-024 / REQ-053 (`API-026` Single-Source Inventory + Proactive GM Report + 18:00 `CHK-048`):
   - Ops and Procurement read identical `GET /api/v1/inventory/snapshots` numbers (zero discrepancy).
   - `PATROL_UNREPORTED_1800` before 18:00 -> `cutoff_reached=False`, 0 `CHK-048` tickets.
   - `PATROL_UNREPORTED_1800` at 18:05 -> transitions `NEED_REPORT -> UNREPORTED_ALERT` and fires
     `CHK-048` (`MEDIUM` -> 总经理), reflected in snapshot list & formula inspect card.
   - `SUBMIT_ABNORMAL_REPORT`: missing `disposal_plan` -> `422 / 42217`; stale `version` -> `409 / 40901`;
     valid payload transitions `UNREPORTED_ALERT -> REPORTED` with `reported_to_gm_at`,
     `abnormal_report_reason`, `abnormal_disposal_plan`, `reported_by_name` + `gov_audit_log`.
   - `JOB-014` (`run_abnormal_stock_1800_patrol_job`) distributed Redis lock guard.
2. TC-025 / REQ-040 (`API-027 TRAFFIC_ATTRIBUTION` / `CHK-009` + 48h DB Clues):
   - Seeds real 48h `M04_PRICE_LEDGER` price increase (+100.00元), SKU size-break/negative stock,
     negative review insight, and recent compliance alert ticket.
   - SPU D (UV 1500->800, -46.67%; CVR 3.5%->2.1%, -40.00%) triggers `CHK-009` (`MEDIUM` -> 运营主管)
     with all 48h clues attached & persists `uv_7d_change_pct` / `cvr_7d_change_pct` to PG16.
   - Long-tail SPU (UV=50 < 100) skipped (`sample_skipped=True`, 0 noise ticket).
   - Spec-02 alias `TRAFFIC_FLUCTUATION` & `@idempotent` replay header verified.
3. TC-025 / REQ-041 (`API-027 RETURN_BATCH_TRACE` / `CHK-010` + 15d PO Locator + `RULE-036`):
   - Seeds recent 15-day PO (`PO-1210` with secret cost/settlement fields), 40-day-old PO (excluded),
     and `RISK_INTERCEPTED` PO (excluded).
   - Ops Channel & CS Spec execute `RETURN_BATCH_TRACE` (and alias `RETURN_RATE`):
     * SPU E (shipped=100, return=62 -> 62% > 55%; quality=12 -> 12% > 8%) triggers `CHK-010`
       (`MEDIUM` -> 运营主管+客服主管+总经理) and traces `PO-1210`.
     * Long-tail SPU (shipped=10 < 20) skipped (0 noise ticket).
     * **CRITICAL RULE-036**: zero cost/settlement keys or values leak in response JSON or alert evidence!
4. Summary endpoint, `.xlsx` template downloads (`nosniff`), `.xlsx` imports (`422/42202` `ExcelRowError[]`),
   and RBAC (`40301`) for unauthorized roles (`ROLE_DESIGNER`).
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.desensitize import COST_SENSITIVE_KEYS
from app.core.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.channel import OpsChannelInventorySnap, OpsReviewCompetitorInsight
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.procurement import ProcPurchaseInboundDiff, ProcPurchaseOrder
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupSupplierProfile
from app.rules.alert_engine import AlertEngine
from app.tasks.inventory_tasks import (
    ABNORMAL_STOCK_1800_LOCK_NAME,
    run_abnormal_stock_1800_patrol_job,
)

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
async def clean_redis_dev027() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in (
        "idem:API-026*",
        "idem:API-027*",
        "lock:inv:recalc_debounce*",
        "lock:job:inv_recalc*",
        "lock:job:abnormal_stock_1800*",
        "cs:spu_card:*",
        "cfg:rules:*",
    ):
        keys.extend([k async for k in client.scan_iter(match=pattern)])
    if keys:
        await client.delete(*keys)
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


def _make_user(
    prefix: str,
    real_name: str,
    dept_code: str,
    tier_level: str,
    roles: list[RoleCode],
) -> SysUser:
    return SysUser(
        username=f"{prefix}_{uuid.uuid4().hex[:8]}",
        real_name=real_name,
        dept_code=dept_code,
        tier_level=tier_level,
        role_codes_json=[r.value for r in roles],
    )


def _tok(user: SysUser) -> str:
    token, _ = create_access_token(build_user_context(user))
    return token


def _app_with_session(session: AsyncSession) -> Any:
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db_session] = _override_db
    return app


def _build_xlsx(headers: list[str], rows: list[list[Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _collect_all_keys(obj: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            found.add(str(k))
            found.update(_collect_all_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            found.update(_collect_all_keys(item))
    return found


@pytest.mark.integration
async def test_dev027_tc024_single_source_gm_report_and_1800_chk048_patrol(
    rolled_back_session: AsyncSession,
    clean_redis_dev027: None,
) -> None:
    """TC-024 / REQ-053: 0-discrepancy Ops/Proc view, 18:00 CHK-048 patrol, GM report & JOB-014."""
    ops_user = _make_user("ops27", "渠道运营李明", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    proc_user = _make_user("proc27", "采购专员张华", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    designer = _make_user("des27", "视觉设计王芳", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add_all([ops_user, proc_user, designer])
    await rolled_back_session.flush()

    tag = uuid.uuid4().hex[:6].upper()
    spu = ProdSpuMaster(
        spu_code=f"SPU-27C-{tag}",
        spu_name="老品销退羊毛衫",
        category_path="女装/针织衫",
        skin_contact_type="DIRECT_SKIN",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 73018-2021",
        safety_category="B",
        master_status="VALIDATED_ACTIVE",
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    rolled_back_session.add(spu)
    await rolled_back_session.flush()

    sku_neg = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu.spu_code,
        skc_color_code=f"{spu.spu_code}-BK",
        color_name="黑色",
        size_code="M",
        sku_code=f"{spu.spu_code}-BK-M",
        stock_stage_type="OLD_RETURN_STOCK",
        oversell_factor_k=Decimal("3.00"),
        safety_stock_threshold=15,
        tag_orig_price=Decimal("499.00"),
        daily_sell_price=Decimal("399.00"),
        promo_floor_price=Decimal("299.00"),
        unit_cost_price=Decimal("125.00"),
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    rolled_back_session.add(sku_neg)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    ops_hdr = {"Authorization": f"Bearer {_tok(ops_user)}"}
    proc_hdr = {"Authorization": f"Bearer {_tok(proc_user)}"}
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Recalculate negative pool: (10+20)*3 - 110 = -20 -> NEED_REPORT
        r_calc = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: f"idem-27calc-{uuid.uuid4().hex[:8]}"},
            json={
                "action": "RECALC_ALL",
                "sku_codes": [sku_neg.sku_code],
                "sync_po_from_db": False,
                "force": True,
                "factor_overrides": [
                    {
                        "sku_code": sku_neg.sku_code,
                        "return_in_transit_qty": 10,
                        "return_in_warehouse_qty": 20,
                        "unshipped_valid_order_qty": 110,
                    }
                ],
            },
        )
        assert r_calc.status_code == 200
        snap_dto = r_calc.json()["data"]["sku_snapshots"][0]
        assert snap_dto["raw_sellable_pool_qty"] == -20
        assert snap_dto["sellable_total_qty"] == 0
        assert snap_dto["abnormal_stock_report_status"] == "NEED_REPORT"

        # 2. Same-source zero-discrepancy check between Ops and Procurement
        r_ops_list = await ac.get(
            "/api/v1/inventory/snapshots",
            headers=ops_hdr,
            params={"keyword": sku_neg.sku_code},
        )
        r_proc_list = await ac.get(
            "/api/v1/inventory/snapshots",
            headers=proc_hdr,
            params={"keyword": sku_neg.sku_code},
        )
        assert r_ops_list.status_code == 200 and r_proc_list.status_code == 200
        ops_rec = r_ops_list.json()["data"]["records"][0]
        proc_rec = r_proc_list.json()["data"]["records"][0]
        assert ops_rec["raw_sellable_pool_qty"] == proc_rec["raw_sellable_pool_qty"] == -20
        assert ops_rec["channel_sellable_json"] == proc_rec["channel_sellable_json"]
        assert ops_rec["abnormal_stock_report_status"] == proc_rec["abnormal_stock_report_status"]

        # 3. Designer blocked with 403 / 40301 on PATROL_UNREPORTED_1800
        r_forbid = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers=des_hdr,
            json={"action": "PATROL_UNREPORTED_1800", "sku_codes": [sku_neg.sku_code]},
        )
        assert r_forbid.status_code == 403
        assert r_forbid.json()["code"] == 40301

        # 4. Before 18:00 (17:55+08:00) -> cutoff not reached, 0 CHK-048
        r_before = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers=proc_hdr,
            json={
                "action": "PATROL_UNREPORTED_1800",
                "sku_codes": [sku_neg.sku_code],
                "patrol_at": "2026-12-25T17:55:00+08:00",
            },
        )
        assert r_before.status_code == 200
        d_before = r_before.json()["data"]
        assert d_before["cutoff_reached"] is False
        assert d_before["unreported_alert_cnt"] == 0
        assert d_before["chk048_tickets"] == []

        # 5. At 18:05+08:00 -> escalates NEED_REPORT -> UNREPORTED_ALERT + CHK-048 to GM
        r_after = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers={**proc_hdr, IDEMPOTENCY_HEADER: f"idem-27p18-{uuid.uuid4().hex[:8]}"},
            json={
                "action": "PATROL_UNREPORTED_1800",
                "sku_codes": [sku_neg.sku_code],
                "patrol_at": "2026-12-25T18:05:00+08:00",
            },
        )
        assert r_after.status_code == 200
        d_after = r_after.json()["data"]
        assert d_after["cutoff_reached"] is True
        assert d_after["unreported_alert_cnt"] == 1
        assert len(d_after["chk048_tickets"]) == 1
        chk048_tkt_no = d_after["chk048_tickets"][0]
        esc_snap = d_after["sku_snapshots"][0]
        assert esc_snap["abnormal_stock_report_status"] == "UNREPORTED_ALERT"
        assert esc_snap["chk048_ticket_no"] == chk048_tkt_no

        # Verify CHK-048 ticket in DB targets 总经理
        tkt_row = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == chk048_tkt_no)
            )
        ).scalar_one()
        assert tkt_row.rule_code == "CHK-048"
        assert tkt_row.severity_level == "MEDIUM"
        assert "总经理" in tkt_row.notify_roles_snapshot

        # Formula card also reflects chk048_ticket_no
        r_card = await ac.get(
            f"/api/v1/inventory/snapshots/{sku_neg.sku_code}/formula",
            headers=proc_hdr,
        )
        assert r_card.status_code == 200
        assert r_card.json()["data"]["chk048_ticket_no"] == chk048_tkt_no

        # 6. SUBMIT_ABNORMAL_REPORT: missing disposal_plan -> 422 / 42217
        r_missing = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers=proc_hdr,
            json={
                "action": "SUBMIT_ABNORMAL_REPORT",
                "sku_codes": [sku_neg.sku_code],
                "abnormal_reason": "直播爆发超卖导致账面缺口20件",
                "disposal_plan": "   ",
                "version": esc_snap["version"],
            },
        )
        assert r_missing.status_code == 422
        assert r_missing.json()["code"] == 42217

        # Stale version -> 409 / 40901
        r_stale = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers=proc_hdr,
            json={
                "action": "SUBMIT_ABNORMAL_REPORT",
                "sku_codes": [sku_neg.sku_code],
                "abnormal_reason": "直播爆发超卖",
                "disposal_plan": "紧急补单并通知客服引导换色",
                "version": esc_snap["version"] + 99,
            },
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901

        # Valid GM report -> transitions UNREPORTED_ALERT -> REPORTED with full metadata
        r_rep = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers={**proc_hdr, IDEMPOTENCY_HEADER: f"idem-27rep-{uuid.uuid4().hex[:8]}"},
            json={
                "action": "SUBMIT_ABNORMAL_REPORT",
                "sku_codes": [sku_neg.sku_code],
                "abnormal_reason": "直播爆发超卖导致账面缺口20件",
                "disposal_plan": "已启动快反补单50件，预计72小时入库，同步引导买家换色",
                "version": esc_snap["version"],
            },
        )
        assert r_rep.status_code == 200
        rep_snap = r_rep.json()["data"]["sku_snapshots"][0]
        assert rep_snap["abnormal_stock_report_status"] == "REPORTED"
        assert rep_snap["abnormal_report_reason"] == "直播爆发超卖导致账面缺口20件"
        assert "快反补单50件" in rep_snap["abnormal_disposal_plan"]
        assert rep_snap["reported_to_gm_at"].endswith("+08:00")
        assert "张华" in rep_snap["reported_by_name"]

        # Re-running 18:05 patrol MUST NOT re-escalate already REPORTED SKU
        r_repatrol = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers=proc_hdr,
            json={
                "action": "PATROL_UNREPORTED_1800",
                "sku_codes": [sku_neg.sku_code],
                "patrol_at": "2026-12-25T18:30:00+08:00",
            },
        )
        assert r_repatrol.status_code == 200
        assert r_repatrol.json()["data"]["unreported_alert_cnt"] == 0

    # 7. JOB-014 Celery coroutine + Redis lock protection
    redis_c = get_redis()
    lock_key = RedisKeys.job_lock_key(ABNORMAL_STOCK_1800_LOCK_NAME)
    await redis_c.set(lock_key, "held-by-other", ex=30)
    j_skip = await run_abnormal_stock_1800_patrol_job(
        rolled_back_session,
        redis_client=redis_c,
        now=datetime(2026, 12, 25, 18, 5, tzinfo=SHANGHAI_TZ),
    )
    assert j_skip["status"] == "SKIPPED_LOCKED"
    await redis_c.delete(lock_key)

    j_ok = await run_abnormal_stock_1800_patrol_job(
        rolled_back_session,
        redis_client=redis_c,
        now=datetime(2026, 12, 25, 18, 5, tzinfo=SHANGHAI_TZ),
    )
    assert j_ok["status"] == "COMPLETED"
    assert j_ok["cutoff_reached"] is True


@pytest.mark.integration
async def test_dev027_tc025_traffic_attribution_and_return_batch_trace_e2e(
    rolled_back_session: AsyncSession,
    clean_redis_dev027: None,
) -> None:
    """TC-025 / REQ-040 & REQ-041: CHK-009 48h clues, CHK-010 15d PO locator, RULE-036, Excel & RBAC."""
    ops_user = _make_user("ops27b", "渠道运营林雪", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    cs_user = _make_user("cs27b", "客服专员赵敏", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    proc_user = _make_user("proc27b", "采购专员周伟", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    designer = _make_user("des27b", "视觉设计刘艺", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add_all([ops_user, cs_user, proc_user, designer])
    await rolled_back_session.flush()

    tag = uuid.uuid4().hex[:6].upper()
    now = datetime.now(SHANGHAI_TZ)

    # Seed 3 SPUs: D (traffic anomaly), E (high return + PO-1210), L (small-sample long-tail)
    spu_d = ProdSpuMaster(
        spu_code=f"SPU-27D-{tag}",
        spu_name="主力款法式连衣裙D",
        category_path="女装/连衣裙",
        skin_contact_type="DIRECT_SKIN",
        origin_type="DOMESTIC",
        exec_standard="GB/T 2660-2017",
        safety_category="B",
        master_status="VALIDATED_ACTIVE",
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    spu_e = ProdSpuMaster(
        spu_code=f"SPU-27E-{tag}",
        spu_name="高退货真丝衬衫E",
        category_path="女装/衬衫",
        skin_contact_type="DIRECT_SKIN",
        origin_type="DOMESTIC",
        exec_standard="GB/T 2660-2017",
        safety_category="B",
        master_status="VALIDATED_ACTIVE",
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    spu_l = ProdSpuMaster(
        spu_code=f"SPU-27L-{tag}",
        spu_name="长尾测试半身裙L",
        category_path="女装/半身裙",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="GB/T 2660-2017",
        safety_category="C",
        master_status="VALIDATED_ACTIVE",
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    rolled_back_session.add_all([spu_d, spu_e, spu_l])
    await rolled_back_session.flush()

    sku_d = ProdSkuMaster(
        spu_id=spu_d.id,
        spu_code=spu_d.spu_code,
        skc_color_code=f"{spu_d.spu_code}-WH",
        color_name="象牙白",
        size_code="L",
        sku_code=f"{spu_d.spu_code}-WH-L",
        tag_orig_price=Decimal("599.00"),
        daily_sell_price=Decimal("399.00"),
        promo_floor_price=Decimal("299.00"),
        unit_cost_price=Decimal("155.00"),
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    sku_e = ProdSkuMaster(
        spu_id=spu_e.id,
        spu_code=spu_e.spu_code,
        skc_color_code=f"{spu_e.spu_code}-PK",
        color_name="浅粉",
        size_code="M",
        sku_code=f"{spu_e.spu_code}-PK-M",
        tag_orig_price=Decimal("499.00"),
        daily_sell_price=Decimal("369.00"),
        promo_floor_price=Decimal("259.00"),
        unit_cost_price=Decimal("188.00"),
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    sku_l = ProdSkuMaster(
        spu_id=spu_l.id,
        spu_code=spu_l.spu_code,
        skc_color_code=f"{spu_l.spu_code}-GY",
        color_name="高级灰",
        size_code="S",
        sku_code=f"{spu_l.spu_code}-GY-S",
        tag_orig_price=Decimal("399.00"),
        daily_sell_price=Decimal("299.00"),
        promo_floor_price=Decimal("219.00"),
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    rolled_back_session.add_all([sku_d, sku_e, sku_l])
    await rolled_back_session.flush()

    # Seed 48h clues for SPU D:
    # (1) Price ledger change +100.00元 in gov_audit_log
    await write_audit_log(
        rolled_back_session,
        module_code="M04_PRICE_LEDGER",
        action_code="PRICE_LEDGER_UPDATE_PRICE",
        entity_type="prod_sku_master",
        entity_id=sku_d.sku_code,
        before_snapshot={"daily_sell_price": "299.00"},
        after_snapshot={"sku": {"daily_sell_price": "399.00"}},
        operator_id=ops_user.id,
        operator_name_role="渠道运营林雪",
        flush=True,
    )
    # (2) Size-break / zero sellable snap for SPU D
    snap_d = OpsChannelInventorySnap(
        sku_id=sku_d.id,
        sku_code=sku_d.sku_code,
        spu_code=spu_d.spu_code,
        raw_sellable_pool_qty=0,
        channel_sellable_json={"TMALL": 0, "DOUYIN": 0, "WECHAT_VIDEO": 0, "XIAOHONGSHU": 0},
        last_calc_at=now - timedelta(hours=3),
        created_by=ops_user.id,
        updated_by=ops_user.id,
    )
    # (3) Negative review insight in ops_review_competitor_insight
    rev_d = OpsReviewCompetitorInsight(
        insight_type="SELF_REVIEW_LOOK",
        period_code=f"2026W52-{tag}",
        target_key=spu_d.spu_code,
        channels_covered_json=["TMALL"],
        selling_points_and_looks_json={"negative_reviews": ["置顶差评：色差明显且偏小"]},
        ai_action_advice="建议核查最新评价区置顶差评并优化色差图",
        publish_status="PUBLISHED",
        created_by=ops_user.id,
        updated_by=ops_user.id,
    )
    rolled_back_session.add_all([snap_d, rev_d])
    await rolled_back_session.flush()

    # (4) Recent 48h compliance alert ticket for SPU D
    await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-011",
        target_entity_type="SPU_COPY",
        target_entity_key=spu_d.spu_code,
        error_summary="详情页检出高危违规词，请立即整改",
        assignee_user_id=ops_user.id,
        actor_user_id=ops_user.id,
        now=now - timedelta(hours=6),
    )

    # Seed Supplier + 3 POs for SPU E (1 recent 15-day PO-1210, 1 old 40-day PO, 1 RISK_INTERCEPTED PO)
    supplier = SupSupplierProfile(
        supplier_code=f"SUP-27-{tag}",
        supplier_name="杭州锦绣真丝工厂",
        supplier_type="EXISTING",
        weekly_capacity_qty=1000,
        standard_lead_days=7,
        settlement_terms_json={"secret_rebate": "月结30天95折返利5%"},
        profile_status="ACTIVE",
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    rolled_back_session.add(supplier)
    await rolled_back_session.flush()

    po_recent = ProcPurchaseOrder(
        po_no=f"PO-1210-{tag}",
        order_type="REORDER_CHASE",
        spu_id=spu_e.id,
        spu_code=spu_e.spu_code,
        supplier_id=supplier.id,
        ai_total_suggest_qty=300,
        manual_total_order_qty=300,
        unit_cost_price=Decimal("188.00"),
        total_order_amount=Decimal("56400.00"),
        hist_price_diff_rate=Decimal("4.50"),
        coop_mode_snapshot="月结30天95折",
        promised_delivery_date=(now - timedelta(days=5)).date(),
        latest_eta_date=(now - timedelta(days=3)).date(),
        po_status="COMPLETED",
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    po_old = ProcPurchaseOrder(
        po_no=f"PO-OLD-{tag}",
        order_type="FIRST_ORDER",
        spu_id=spu_e.id,
        spu_code=spu_e.spu_code,
        supplier_id=supplier.id,
        ai_total_suggest_qty=200,
        manual_total_order_qty=200,
        unit_cost_price=Decimal("180.00"),
        total_order_amount=Decimal("36000.00"),
        promised_delivery_date=date(2025, 1, 10),
        latest_eta_date=date(2025, 1, 15),
        po_status="COMPLETED",
        created_at=now - timedelta(days=45),
        updated_at=now - timedelta(days=45),
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    po_intercepted = ProcPurchaseOrder(
        po_no=f"PO-RISK-{tag}",
        order_type="REORDER_CHASE",
        spu_id=spu_e.id,
        spu_code=spu_e.spu_code,
        supplier_id=supplier.id,
        ai_total_suggest_qty=100,
        manual_total_order_qty=500,
        unit_cost_price=Decimal("220.00"),
        total_order_amount=Decimal("110000.00"),
        promised_delivery_date=now.date(),
        latest_eta_date=now.date(),
        po_status="RISK_INTERCEPTED",
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    rolled_back_session.add_all([po_recent, po_old, po_intercepted])
    await rolled_back_session.flush()

    inb_recent = ProcPurchaseInboundDiff(
        po_id=po_recent.id,
        po_no=po_recent.po_no,
        sku_code=sku_e.sku_code,
        ordered_qty=300,
        supplier_shipped_qty=298,
        first_inbound_at=now - timedelta(days=4),
        warehouse_inbound_good_qty=295,
        purchase_return_out_qty=0,
        net_inbound_qty=295,
        reconcile_status="MATCHED",
        created_by=proc_user.id,
        updated_by=proc_user.id,
    )
    rolled_back_session.add(inb_recent)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    ops_hdr = {"Authorization": f"Bearer {_tok(ops_user)}"}
    cs_hdr = {"Authorization": f"Bearer {_tok(cs_user)}"}
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. TRAFFIC_ATTRIBUTION (Spec-02 alias TRAFFIC_FLUCTUATION normalized + @idempotent)
        idem_t = f"idem-trf-{uuid.uuid4().hex[:8]}"
        trf_payload = {
            "monitor_type": "TRAFFIC_FLUCTUATION",
            "traffic_items": [
                {
                    "spu_code": spu_d.spu_code,
                    "channel_code": "TMALL",
                    "current_uv": 800,
                    "baseline_7d_uv": "1500.00",
                    "current_cvr_pct": "2.10",
                    "baseline_7d_cvr_pct": "3.50",
                    "ad_spend_change_pct": "-35.00",
                },
                {
                    "spu_code": spu_l.spu_code,
                    "channel_code": "TMALL",
                    "current_uv": 50,
                    "baseline_7d_uv": "200.00",
                    "current_cvr_pct": "1.00",
                    "baseline_7d_cvr_pct": "4.00",
                },
            ],
        }
        r_trf = await ac.post(
            "/api/v1/ops/shop-health-monitor",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: idem_t},
            json=trf_payload,
        )
        assert r_trf.status_code == 200
        d_trf = r_trf.json()["data"]
        assert d_trf["monitor_type"] == "TRAFFIC_ATTRIBUTION"
        assert d_trf["processed_cnt"] == 2
        assert d_trf["alert_triggered_cnt"] == 1
        assert d_trf["skipped_small_sample_cnt"] == 1
        assert len(d_trf["chk009_tickets"]) == 1

        alert_d = next(a for a in d_trf["traffic_alerts"] if a["spu_code"] == spu_d.spu_code)
        alert_l = next(a for a in d_trf["traffic_alerts"] if a["spu_code"] == spu_l.spu_code)
        assert alert_d["is_anomalous"] is True
        assert alert_d["uv_7d_change_pct"] == "-46.67"
        assert alert_d["cvr_7d_change_pct"] == "-40.00"
        assert alert_d["chk009_ticket_no"] == d_trf["chk009_tickets"][0]
        clue_types = {c["clue_type"] for c in alert_d["clues_48h"]}
        assert {"PRICE_CHANGE", "STOCK_SIZE_BREAK", "NEGATIVE_REVIEW", "COMPLIANCE_ALERT", "AD_SPEND_DROP"}.issubset(
            clue_types
        )
        price_clues = [c for c in alert_d["clues_48h"] if c["clue_type"] == "PRICE_CHANGE"]
        assert any("+100.00元" in c["summary"] for c in price_clues)
        assert alert_l["sample_skipped"] is True
        assert alert_l["is_anomalous"] is False
        assert alert_l["chk009_ticket_no"] is None

        # Verify PG16 persistence on ops_channel_inventory_snap & CHK-009 ticket
        await rolled_back_session.refresh(snap_d)
        assert snap_d.uv_7d_change_pct == Decimal("-46.67")
        assert snap_d.cvr_7d_change_pct == Decimal("-40.00")

        # Verify @idempotent replay
        r_trf_replay = await ac.post(
            "/api/v1/ops/shop-health-monitor",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: idem_t},
            json=trf_payload,
        )
        assert r_trf_replay.status_code == 200
        assert r_trf_replay.headers.get(REPLAY_HEADER) == "true"

        # 2. RETURN_BATCH_TRACE (as CS Spec using alias RETURN_RATE) + RULE-036 ZERO COST LEAKAGE
        ret_payload = {
            "monitor_type": "RETURN_RATE",
            "return_items": [
                {
                    "spu_code": spu_e.spu_code,
                    "channel_code": "DOUYIN",
                    "paid_orders_7d": 120,
                    "refund_orders_7d": 66,
                    "shipped_orders_7d": 100,
                    "return_orders_7d": 62,
                    "quality_return_orders_7d": 12,
                    "top_return_reasons": [
                        {"reason_label": "尺码偏小", "count": 35},
                        {"reason_label": "色差", "count": 15},
                        {"reason_label": "走线开线", "count": 12},
                    ],
                },
                {
                    "spu_code": spu_l.spu_code,
                    "channel_code": "DOUYIN",
                    "paid_orders_7d": 10,
                    "refund_orders_7d": 8,
                    "shipped_orders_7d": 10,
                    "return_orders_7d": 8,
                    "quality_return_orders_7d": 5,
                },
            ],
        }
        r_ret = await ac.post(
            "/api/v1/ops/shop-health-monitor",
            headers={**cs_hdr, IDEMPOTENCY_HEADER: f"idem-ret-{uuid.uuid4().hex[:8]}"},
            json=ret_payload,
        )
        assert r_ret.status_code == 200
        raw_ret_text = r_ret.text
        ret_json = r_ret.json()
        d_ret = ret_json["data"]
        assert d_ret["monitor_type"] == "RETURN_BATCH_TRACE"
        assert d_ret["processed_cnt"] == 2
        assert d_ret["alert_triggered_cnt"] == 1
        assert d_ret["skipped_small_sample_cnt"] == 1
        assert len(d_ret["chk010_tickets"]) == 1

        ret_e = next(a for a in d_ret["return_alerts"] if a["spu_code"] == spu_e.spu_code)
        ret_l = next(a for a in d_ret["return_alerts"] if a["spu_code"] == spu_l.spu_code)
        assert ret_e["is_anomalous"] is True
        assert ret_e["refund_rate_7d"] == "55.00"
        assert ret_e["return_rate_7d"] == "62.00"
        assert ret_e["quality_return_rate_7d"] == "12.00"
        assert ret_e["chk010_ticket_no"] == d_ret["chk010_tickets"][0]
        assert ret_l["sample_skipped"] is True
        assert ret_l["chk010_ticket_no"] is None

        # Only recent 15-day valid PO-1210 located (40d old & RISK_INTERCEPTED excluded!)
        traced_po_nos = [b["po_no"] for b in ret_e["related_po_batches"]]
        assert traced_po_nos == [po_recent.po_no]
        assert ret_e["related_po_batches"][0]["supplier_name"] == "杭州锦绣真丝工厂"
        assert ret_e["related_po_batches"][0]["ordered_qty"] == 300
        assert ret_e["related_po_batches"][0]["net_inbound_qty"] == 295

        # CRITICAL RULE-036 check on CS Spec HTTP response AND DB alert evidence
        all_resp_keys = _collect_all_keys(ret_json)
        assert (all_resp_keys & COST_SENSITIVE_KEYS) == set()
        for forbidden_val in ("188.00", "56400", "月结30天95折", "secret_rebate"):
            assert forbidden_val not in raw_ret_text

        chk010_tkt = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == d_ret["chk010_tickets"][0])
            )
        ).scalar_one()
        assert chk010_tkt.rule_code == "CHK-010"
        assert chk010_tkt.severity_level == "MEDIUM"
        assert "运营主管" in chk010_tkt.notify_roles_snapshot
        assert "客服主管" in chk010_tkt.notify_roles_snapshot
        assert "总经理" in chk010_tkt.notify_roles_snapshot
        assert (_collect_all_keys(chk010_tkt.ai_evidence_snapshot_json) & COST_SENSITIVE_KEYS) == set()
        assert "188.00" not in json.dumps(chk010_tkt.ai_evidence_snapshot_json, ensure_ascii=False)

        # Verify ops_channel_inventory_snap persistence for SPU E
        snap_e = (
            await rolled_back_session.execute(
                select(OpsChannelInventorySnap).where(OpsChannelInventorySnap.sku_id == sku_e.id)
            )
        ).scalar_one()
        assert snap_e.refund_rate_7d == Decimal("55.00")
        assert snap_e.return_rate_7d == Decimal("62.00")

        # 3. GET /api/v1/ops/shop-health/summary (persisted snapshots + dynamic thresholds)
        r_sum = await ac.get("/api/v1/ops/shop-health/summary", headers=ops_hdr)
        assert r_sum.status_code == 200
        d_sum = r_sum.json()["data"]
        assert d_sum["thresholds"]["chk009"]["min_uv_sample"] == 100
        assert d_sum["thresholds"]["chk010"]["max_return_rate_pct"] == "55.00"
        assert d_sum["thresholds"]["chk048"]["report_deadline_hhmm"] == "18:00"
        assert any(t["spu_code"] == spu_d.spu_code for t in d_sum["traffic_snapshots"])
        assert any(r["spu_code"] == spu_e.spu_code for r in d_sum["return_snapshots"])
        assert (_collect_all_keys(d_sum) & COST_SENSITIVE_KEYS) == set()

        # 4. Template downloads (`nosniff` + valid `.xlsx`)
        r_ttpl = await ac.get("/api/v1/ops/shop-health/traffic-template", headers=ops_hdr)
        assert r_ttpl.status_code == 200
        assert r_ttpl.headers.get("x-content-type-options") == "nosniff"
        assert r_ttpl.content[:2] == b"PK"

        r_rtpl = await ac.get("/api/v1/ops/shop-health/return-template", headers=cs_hdr)
        assert r_rtpl.status_code == 200
        assert r_rtpl.headers.get("x-content-type-options") == "nosniff"
        assert r_rtpl.content[:2] == b"PK"

        # 5. Excel imports: invalid rows -> 422 / 42202 `ExcelRowError[]`; valid rows -> 200
        bad_trf_xlsx = _build_xlsx(
            ["spu_code", "channel_code", "current_uv", "baseline_7d_uv"],
            [[spu_d.spu_code, "INVALID_CH", -5, "1000"]],
        )
        r_bad_trf = await ac.post(
            "/api/v1/ops/shop-health/traffic-import",
            headers=ops_hdr,
            files={"file": ("bad_trf.xlsx", bad_trf_xlsx, XLSX_MIME)},
        )
        assert r_bad_trf.status_code == 422
        assert r_bad_trf.json()["code"] == 42202
        assert r_bad_trf.json()["data"]["errors"][0]["column_name"] == "channel_code"

        good_trf_xlsx = _build_xlsx(
            ["spu_code", "channel_code", "current_uv", "baseline_7d_uv", "current_cvr_pct", "baseline_7d_cvr_pct"],
            [[spu_d.spu_code, "DOUYIN", 700, "1400", "2.00", "3.60"]],
        )
        r_ok_trf = await ac.post(
            "/api/v1/ops/shop-health/traffic-import",
            headers=ops_hdr,
            files={"file": ("good_trf.xlsx", good_trf_xlsx, XLSX_MIME)},
        )
        assert r_ok_trf.status_code == 200
        assert r_ok_trf.json()["data"]["alert_triggered_cnt"] == 1

        bad_ret_xlsx = _build_xlsx(
            ["spu_code", "channel_code", "paid_orders_7d", "refund_orders_7d", "shipped_orders_7d", "return_orders_7d"],
            [[spu_e.spu_code, "TMALL", "abc", 10, 50, 30]],
        )
        r_bad_ret = await ac.post(
            "/api/v1/ops/shop-health/return-import",
            headers=cs_hdr,
            files={"file": ("bad_ret.xlsx", bad_ret_xlsx, XLSX_MIME)},
        )
        assert r_bad_ret.status_code == 422
        assert r_bad_ret.json()["code"] == 42202
        assert r_bad_ret.json()["data"]["errors"][0]["column_name"] == "paid_orders_7d"

        good_ret_xlsx = _build_xlsx(
            [
                "spu_code",
                "channel_code",
                "paid_orders_7d",
                "refund_orders_7d",
                "shipped_orders_7d",
                "return_orders_7d",
                "quality_return_orders_7d",
                "top_return_reasons",
            ],
            [[spu_e.spu_code, "TMALL", 100, 52, 80, 50, 9, "尺码偏小:28;色差:13;做工问题:9"]],
        )
        r_ok_ret = await ac.post(
            "/api/v1/ops/shop-health/return-import",
            headers=cs_hdr,
            files={"file": ("good_ret.xlsx", good_ret_xlsx, XLSX_MIME)},
        )
        assert r_ok_ret.status_code == 200
        assert r_ok_ret.json()["data"]["alert_triggered_cnt"] == 1
        assert (_collect_all_keys(r_ok_ret.json()) & COST_SENSITIVE_KEYS) == set()

        # 6. RBAC: Designer blocked with 403 / 40301 across shop-health endpoints
        for method, url, payload in (
            ("GET", "/api/v1/ops/shop-health/summary", None),
            ("POST", "/api/v1/ops/shop-health-monitor", trf_payload),
            ("POST", "/api/v1/ops/shop-health-monitor", ret_payload),
        ):
            resp = (
                await ac.get(url, headers=des_hdr)
                if method == "GET"
                else await ac.post(url, headers=des_hdr, json=payload)
            )
            assert resp.status_code == 403
            assert resp.json()["code"] == 40301

    # Verify audit trail entries exist for both patrols
    audit_actions = set(
        (
            await rolled_back_session.execute(
                select(GovAuditLog.action_code).where(
                    GovAuditLog.module_code == "M04_SHOP_HEALTH"
                )
            )
        )
        .scalars()
        .all()
    )
    assert {"TRAFFIC_ATTRIBUTION_PATROL", "RETURN_BATCH_TRACE_PATROL"}.issubset(audit_actions)
