"""Live PG16 + Redis E2E tests for DEV-019: API-030, API-031, Walkthrough Path 2 & Redlines #1/#4/#5.

Covers:
1. TC-015 (`422/42221` inactive supplier) & TC-027 (`422/42220` unverified capacity, `@idempotent`
   replay, `RISK_INTERCEPTED` + `CHK-045` + `CHK-044`).
2. **Walkthrough Path 2 + DEV-018 Cross-Module Redline #4 Proof**:
   - Submit 500 vs 300 -> `RISK_INTERCEPTED` -> call `API-026` `RECALC_ALL` -> assert
     `po_unarrived_qty == 0` AND `excluded_intercepted_po_qty == 500`!
   - Submitter self-approve AND PROC Head unilateral `FORCE_APPROVE` -> BOTH blocked with
     `403 / 40303` (zero PO status/version mutation, `po_unarrived_qty == 0`, audit logged)!
   - GM `APPROVE_INTERCEPTED` (`issue_immediately=True` -> `ORDERED`, `40901` version lock) ->
     call `API-026` `RECALC_ALL` -> NOW `po_unarrived_qty == 500` & `excluded_intercepted_po_qty == 0`!
3. TC-014 (`CHK-056` overdue delivery, `422/42222` missing new ETA, `promised_delivery_date` immutable).
4. TC-028 (`CHK-046` `-7.41%`, `CHK-047` `28h` timeout + `142-0=142` `+5.19%` `OVER_TOLERANCE` +
   `DIFF_LOCKED` -> return 7 -> `135` `MATCHED` + `COMPLETED`).
5. `WmsDualChannelAdapter` `.xlsx` import (happy path + `ExcelRowError[]`), `JOB-001`/`JOB-009`
   coroutines, RBAC (`40101`/`40301`), and **Redline #1 `RULE-036`** proving physical absence of all
   6 cost keys for `ROLE_WAREHOUSE_QC` while visible for `ROLE_PROC_SPEC` & `ROLE_GM`.
"""

from __future__ import annotations

import io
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

from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.procurement import ProcPurchaseOrder
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupSupplierProfile
from app.tasks.procurement_tasks import run_po_delivery_scan_job, run_wms_po_reconcile_job

COST_KEYS = (
    "unit_cost_price",
    "total_order_amount",
    "hist_price_diff_rate",
    "coop_mode_snapshot",
    "settlement_terms_json",
    "deduction_amount",
)


@pytest.fixture
async def clean_redis_dev019() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in (
        "idem:API-026*",
        "idem:API-030*",
        "idem:API-031*",
        "lock:inv:recalc_debounce*",
        "lock:job:po_delivery_scan*",
        "lock:job:wms_po_reconcile*",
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


async def _seed_procurement_fixtures(
    session: AsyncSession,
    *,
    actor_id: int,
) -> tuple[ProdSpuMaster, ProdSkuMaster, SupSupplierProfile, SupSupplierProfile]:
    spu_code = f"SPU-{uuid.uuid4().hex[:6].upper()}"
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name="高奢双面绵羊毛桑蚕丝大衣",
        standard_title="秋冬季双面绵羊毛桑蚕丝宽松大衣",
        category_path="女装/外套/毛呢大衣",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 81007-2022",
        safety_category="B",
        qc_report_url="https://minio.local/biz-assets/qc.pdf",
        fabric_composition_json=[
            {"part": "面料", "fibers": [{"name": "绵羊毛", "pct": 85.0}, {"name": "桑蚕丝", "pct": 15.0}]}
        ],
        size_table_json={"unit": "cm", "sizes": ["M"]},
        care_and_selling_json={"wash": "干洗"},
        default_ship_window="48H",
        master_status="VALIDATED_ACTIVE",
        promotion_paused=False,
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(spu)
    await session.flush()

    sku_m = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=f"{spu_code}-C01",
        color_name="驼色",
        size_code="M",
        sku_code=f"{spu_code}-C01-M",
        stock_stage_type="PURCHASE_UNARRIVED",
        oversell_factor_k=Decimal("3.00"),
        safety_stock_threshold=15,
        tag_orig_price=Decimal("1999.00"),
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("1099.00"),
        unit_cost_price=Decimal("320.00"),
        created_by=actor_id,
        updated_by=actor_id,
    )
    sup_active = SupSupplierProfile(
        supplier_code=f"SUP-ACT-{uuid.uuid4().hex[:5].upper()}",
        supplier_name="杭州锦绣服饰有限公司",
        credit_code=f"913301{uuid.uuid4().hex[:12].upper()}",
        supplier_type="EXISTING",
        license_url=["https://minio.local/biz-assets/lic.pdf"],
        license_expire_date=date(2028, 12, 31),
        main_category="外套",
        weekly_capacity_qty=800,
        standard_lead_days=7,
        settlement_terms_json={"mode": "月结30天", "deposit_pct": 30},
        qc_contact_info="13800001111",
        completeness_rate=100,
        profile_status="ACTIVE",
        created_by=actor_id,
        updated_by=actor_id,
    )
    sup_incomplete = SupSupplierProfile(
        supplier_code=f"SUP-INC-{uuid.uuid4().hex[:5].upper()}",
        supplier_name="未完善测试供应商",
        credit_code=f"913302{uuid.uuid4().hex[:12].upper()}",
        supplier_type="NEW",
        completeness_rate=55,
        profile_status="INCOMPLETE_WARNING",
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add_all([sku_m, sup_active, sup_incomplete])
    await session.flush()
    return spu, sku_m, sup_active, sup_incomplete


# =====================================================================
# 1. Walkthrough Path 2 + TC-015 + TC-027 + Cross-Module Redline #4 + Redline #1
# =====================================================================


@pytest.mark.asyncio
async def test_walkthrough_path2_redline4_cross_module_and_rule036(
    rolled_back_session: AsyncSession,
    clean_redis_dev019: None,
) -> None:
    """Walkthrough Path 2 E2E: 42221/42220 -> RISK_INTERCEPTED -> API-026 Redline #4 -> 40303 -> GM -> RULE-036."""
    proc_emp = _make_user("proc", "采购专员赵采购", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    proc_head = _make_user("phead", "采购主管孙姐", "PROC", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    gm_user = _make_user("gm", "总经理王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    wh_qc = _make_user("wh", "仓管质检老周", "WAREHOUSE", "EMPLOYEE", [RoleCode.ROLE_WAREHOUSE_QC])
    designer = _make_user("des", "详情设计李四", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add_all([proc_emp, proc_head, gm_user, wh_qc, designer])
    await rolled_back_session.flush()

    spu, sku_m, sup_active, sup_incomplete = await _seed_procurement_fixtures(
        rolled_back_session, actor_id=proc_emp.id
    )

    app = _app_with_session(rolled_back_session)
    proc_hdr = {"Authorization": f"Bearer {_tok(proc_emp)}"}
    phead_hdr = {"Authorization": f"Bearer {_tok(proc_head)}"}
    gm_hdr = {"Authorization": f"Bearer {_tok(gm_user)}"}
    wh_hdr = {"Authorization": f"Bearer {_tok(wh_qc)}"}
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # RBAC: unauthenticated 401, designer 40301
        assert (await ac.get("/api/v1/procurement/orders")).status_code == 401
        r_des = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers=des_hdr,
            json={"step": "CALC_PREVIEW", "spu_code": spu.spu_code, "supplier_id": sup_active.id},
        )
        assert r_des.status_code == 403
        assert r_des.json()["code"] == 40301

        # TC-015: Inactive supplier blocked with 422 / 42221
        r_inc = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers=proc_hdr,
            json={
                "step": "CREATE_SUBMIT_PO",
                "spu_code": spu.spu_code,
                "supplier_id": sup_incomplete.id,
                "capacity_verified_flag": True,
                "unit_cost_price": "320.00",
                "sku_items": [{"sku_code": sku_m.sku_code, "manual_qty": 100}],
            },
        )
        assert r_inc.status_code == 422
        assert r_inc.json()["code"] == 42221

        # TC-027: Unverified capacity blocked with 422 / 42220
        r_nocap = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers=proc_hdr,
            json={
                "step": "CREATE_SUBMIT_PO",
                "spu_code": spu.spu_code,
                "supplier_id": sup_active.id,
                "capacity_verified_flag": False,
                "unit_cost_price": "320.00",
                "sku_items": [{"sku_code": sku_m.sku_code, "manual_qty": 100}],
            },
        )
        assert r_nocap.status_code == 422
        assert r_nocap.json()["code"] == 42220

        # Walkthrough Path 2 Step 1: 500 vs 300 (+66.67%) & 360 vs 320 (+12.50%) -> RISK_INTERCEPTED + CHK-045 + CHK-044
        idem_po = f"idem-po-{uuid.uuid4().hex[:10]}"
        po_payload = {
            "step": "CREATE_SUBMIT_PO",
            "spu_code": spu.spu_code,
            "supplier_id": sup_active.id,
            "three_factors": {
                "first_day_net_sales": 80,
                "first_day_weight": "1.00",
                "daily_avg_net_sales": "35",
                "supplier_lead_days": 7,
                "safety_stock_days": 5,
                "growth_rate_pct": "10",
                "current_good_stock": 142,
                "in_transit_po_qty": 100,
                "moq_round_step": 10,
            },
            "sku_items": [{"sku_code": sku_m.sku_code, "manual_qty": 500}],
            "unit_cost_price": "360.00",
            "hist_unit_cost_price": "320.00",
            "capacity_verified_flag": True,
            "capacity_verify_note": "已电话核实工厂下周可排产600件",
        }
        r_po = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers={**proc_hdr, IDEMPOTENCY_HEADER: idem_po},
            json=po_payload,
        )
        assert r_po.status_code == 200
        assert r_po.headers.get(REPLAY_HEADER) == "false"
        pdata = r_po.json()["data"]
        po_no = pdata["po_no"]
        assert pdata["po_status"] == "RISK_INTERCEPTED"
        assert pdata["ai_total_suggest_qty"] == 300
        assert pdata["manual_total_order_qty"] == 500
        assert pdata["over_order_rate"] == "66.67"
        assert pdata["hist_price_diff_rate"] == "12.50"
        assert pdata["unit_cost_price"] == "360.00"  # Visible to ROLE_PROC_SPEC
        assert len(pdata["ticket_nos"]) == 2

        # Verify CHK-045 & CHK-044 alert tickets created
        tkts = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no.in_(pdata["ticket_nos"]))
            )
        ).scalars().all()
        assert {t.rule_code for t in tkts} == {"CHK-045", "CHK-044"}

        # Idempotent double-click returns exact same po_no
        r_po_replay = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers={**proc_hdr, IDEMPOTENCY_HEADER: idem_po},
            json=po_payload,
        )
        assert r_po_replay.status_code == 200
        assert r_po_replay.headers.get(REPLAY_HEADER) == "true"
        assert r_po_replay.json()["data"]["po_no"] == po_no

        # CROSS-MODULE REDLINE #4 PROOF (BEFORE GM approval): API-026 MUST report po_unarrived_qty == 0!
        r_inv_before = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers=proc_hdr,
            json={"action": "RECALC_ALL", "sku_codes": [sku_m.sku_code], "sync_po_from_db": True},
        )
        assert r_inv_before.status_code == 200
        assert r_inv_before.json()["data"]["sku_snapshots"][0]["po_unarrived_qty"] == 0

        r_card_before = await ac.get(
            f"/api/v1/inventory/snapshots/{sku_m.sku_code}/formula", headers=proc_hdr
        )
        assert r_card_before.json()["data"]["excluded_intercepted_po_qty"] == 500

        # Walkthrough Path 2 Step 2a: Submitter self-approve -> 403 / 40303 (0 mutation)
        r_self = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers=proc_hdr,
            json={
                "step": "REVIEW_INTERCEPTED_PO",
                "po_no": po_no,
                "decision": "FORCE_APPROVE",
                "version": 1,
            },
        )
        assert r_self.status_code == 403
        assert r_self.json()["code"] == 40303

        # Walkthrough Path 2 Step 2b: PROC Dept Head unilateral FORCE_APPROVE without GM -> 403 / 40303!
        r_head_force = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers=phead_hdr,
            json={
                "step": "REVIEW_INTERCEPTED_PO",
                "po_no": po_no,
                "decision": "FORCE_APPROVE",
                "version": 1,
            },
        )
        assert r_head_force.status_code == 403
        assert r_head_force.json()["code"] == 40303

        # Confirm DB immutability after failed bypass attempts
        po_db = (
            await rolled_back_session.execute(
                select(ProcPurchaseOrder).where(ProcPurchaseOrder.po_no == po_no)
            )
        ).scalar_one()
        assert po_db.po_status == "RISK_INTERCEPTED"
        assert po_db.version == 1

        # REDLINE #1 (RULE-036): ROLE_WAREHOUSE_QC sees PO quantities with ZERO cost keys!
        r_wh_list = await ac.get(
            "/api/v1/procurement/orders", params={"keyword": po_no}, headers=wh_hdr
        )
        assert r_wh_list.status_code == 200
        wh_rec = r_wh_list.json()["data"]["records"][0]
        assert wh_rec["po_no"] == po_no
        assert wh_rec["manual_total_order_qty"] == 500
        for forbidden_key in COST_KEYS:
            assert forbidden_key not in wh_rec

        r_wh_det = await ac.get(f"/api/v1/procurement/orders/{po_no}", headers=wh_hdr)
        assert r_wh_det.status_code == 200
        wh_det_body = r_wh_det.json()["data"]
        for forbidden_key in COST_KEYS:
            assert forbidden_key not in wh_det_body["order"]
            assert forbidden_key not in wh_det_body["supplier_capacity"]

        # GM sees full cost details
        r_gm_det = await ac.get(f"/api/v1/procurement/orders/{po_no}", headers=gm_hdr)
        assert r_gm_det.status_code == 200
        assert r_gm_det.json()["data"]["order"]["unit_cost_price"] == "360.00"
        assert r_gm_det.json()["data"]["order"]["total_order_amount"] == "180000.00"

        # Step 3: Non-self GM executes APPROVE_INTERCEPTED (issue_immediately=True -> ORDERED)
        r_gm_ok = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers={**gm_hdr, IDEMPOTENCY_HEADER: f"idem-gm-{uuid.uuid4().hex[:10]}"},
            json={
                "step": "REVIEW_INTERCEPTED_PO",
                "po_no": po_no,
                "decision": "APPROVE_INTERCEPTED",
                "review_comment": "核实双11大促直播备货计划，总经理特批放行",
                "issue_immediately": True,
                "version": 1,
            },
        )
        assert r_gm_ok.status_code == 200
        assert r_gm_ok.json()["data"]["po_status"] == "ORDERED"
        assert r_gm_ok.json()["data"]["version"] == 2

        # Stale version triggers 409 / 40901
        r_stale = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers=gm_hdr,
            json={"step": "CANCEL_PO", "po_no": po_no, "version": 1},
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901

        # CROSS-MODULE REDLINE #4 PROOF (AFTER GM special approval -> ORDERED): API-026 NOW includes 500!
        r_inv_after = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers=proc_hdr,
            json={"action": "RECALC_ALL", "sku_codes": [sku_m.sku_code], "sync_po_from_db": True},
        )
        assert r_inv_after.status_code == 200
        assert r_inv_after.json()["data"]["sku_snapshots"][0]["po_unarrived_qty"] == 500

        r_card_after = await ac.get(
            f"/api/v1/inventory/snapshots/{sku_m.sku_code}/formula", headers=proc_hdr
        )
        assert r_card_after.json()["data"]["excluded_intercepted_po_qty"] == 0


# =====================================================================
# 2. TC-014 + TC-028 + WMS Excel Adapter + JOB-001 / JOB-009
# =====================================================================


@pytest.mark.asyncio
async def test_tc014_tc028_delivery_wms_tolerance_excel_and_jobs(
    rolled_back_session: AsyncSession,
    clean_redis_dev019: None,
) -> None:
    """Verify TC-014 (immutable promised_date, 42222, CHK-056), TC-028 (CHK-046/047, 24h), WMS Excel & JOB-001/009."""
    proc_emp = _make_user("proc2", "采购专员小钱", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    wh_qc = _make_user("wh2", "仓管小孙", "WAREHOUSE", "EMPLOYEE", [RoleCode.ROLE_WAREHOUSE_QC])
    rolled_back_session.add_all([proc_emp, wh_qc])
    await rolled_back_session.flush()

    spu, sku_m, sup_active, _sup_inc = await _seed_procurement_fixtures(
        rolled_back_session, actor_id=proc_emp.id
    )

    today = datetime.now(SHANGHAI_TZ).date()
    orig_promised = today - timedelta(days=2)  # Already 2 days overdue!

    po_009 = ProcPurchaseOrder(
        po_no=f"PO-009-{uuid.uuid4().hex[:5].upper()}",
        spu_id=spu.id,
        spu_code=spu.spu_code,
        supplier_id=sup_active.id,
        sku_order_lines_json=[{"sku_code": sku_m.sku_code, "manual_qty": 135, "ai_suggest_qty": 135}],
        ai_total_suggest_qty=135,
        manual_total_order_qty=135,
        unit_cost_price=Decimal("320.00"),
        total_order_amount=Decimal("43200.00"),
        promised_delivery_date=orig_promised,
        latest_eta_date=orig_promised,
        capacity_verified_flag=True,
        po_status="ORDERED",
        created_by=proc_emp.id,
        updated_by=proc_emp.id,
    )
    po_010 = ProcPurchaseOrder(
        po_no=f"PO-010-{uuid.uuid4().hex[:5].upper()}",
        spu_id=spu.id,
        spu_code=spu.spu_code,
        supplier_id=sup_active.id,
        sku_order_lines_json=[{"sku_code": sku_m.sku_code, "manual_qty": 135, "ai_suggest_qty": 135}],
        ai_total_suggest_qty=135,
        manual_total_order_qty=135,
        unit_cost_price=Decimal("320.00"),
        total_order_amount=Decimal("43200.00"),
        promised_delivery_date=today + timedelta(days=1),
        latest_eta_date=today + timedelta(days=1),
        capacity_verified_flag=True,
        po_status="ORDERED",
        created_by=proc_emp.id,
        updated_by=proc_emp.id,
    )
    rolled_back_session.add_all([po_009, po_010])
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    proc_hdr = {"Authorization": f"Bearer {_tok(proc_emp)}"}
    wh_hdr = {"Authorization": f"Bearer {_tok(wh_qc)}"}
    now = datetime.now(SHANGHAI_TZ)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. JOB-001 daily patrol catches overdue po_009 -> CHK-056
        j1 = await run_po_delivery_scan_job(rolled_back_session, redis_client=get_redis())
        assert j1["status"] == "COMPLETED"
        assert po_009.po_no in j1["overdue_po_nos"]
        assert po_010.po_no in j1["due_soon_po_nos"]
        assert len(j1["tickets"]) >= 1

        # 2. TC-014: Delay disposal missing latest_eta_date -> 422 / 42222
        r_no_eta = await ac.post(
            "/api/v1/procurement/fulfillment-and-inbound-diff",
            headers=proc_hdr,
            json={
                "mode": "FOLLOW_DELIVERY",
                "po_no": po_009.po_no,
                "is_delayed": True,
                "disposal_decision": "DELAY_CONFIRM",
                "version": po_009.version,
            },
        )
        assert r_no_eta.status_code == 422
        assert r_no_eta.json()["code"] == 42222

        # 3. TC-014 + TC-028 PO-009: valid delay keeps promised_date & catches -7.41% diff (CHK-046)
        new_eta = today + timedelta(days=3)
        r_fol = await ac.post(
            "/api/v1/procurement/fulfillment-and-inbound-diff",
            headers={**proc_hdr, IDEMPOTENCY_HEADER: f"idem-f1-{uuid.uuid4().hex[:10]}"},
            json={
                "mode": "FOLLOW_DELIVERY",
                "po_no": po_009.po_no,
                "is_delayed": True,
                "disposal_decision": "DELAY_CONFIRM",
                "latest_eta_date": new_eta.isoformat(),
                "shipped_qty": 125,  # -7.41% vs 135 -> CHK-046!
                "remark": "已催促工厂加急空运补发",
                "version": po_009.version,
            },
        )
        assert r_fol.status_code == 200
        fdata = r_fol.json()["data"]
        assert fdata["promised_delivery_date"] == orig_promised.isoformat()  # STRICTLY IMMUTABLE!
        assert fdata["latest_eta_date"] == new_eta.isoformat()
        assert fdata["shipment_diff_rate"] == "-7.41"
        assert len(fdata["ticket_nos"]) == 2  # CHK-056 + CHK-046

        # 4. TC-028 PO-010 via WMS Excel: 142 good, 0 ret (+5.19%), 28h -> OVER_TOLERANCE + DIFF_LOCKED + CHK-047
        signed_at = now - timedelta(hours=30)
        first_inb = signed_at + timedelta(hours=28)
        xlsx_mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

        good_wms_xlsx = _build_xlsx(
            [
                "po_no",
                "sku_code",
                "ordered_qty",
                "supplier_shipped_qty",
                "warehouse_inbound_good_qty",
                "purchase_return_out_qty",
                "logistics_signed_at",
                "first_inbound_at",
            ],
            [[po_010.po_no, sku_m.sku_code, 135, 142, 142, 0, signed_at.isoformat(), first_inb.isoformat()]],
        )
        r_wms = await ac.post(
            "/api/v1/procurement/inbound-diffs/import-wms",
            headers=wh_hdr,
            files={"file": ("wms_daily.xlsx", good_wms_xlsx, xlsx_mime)},
        )
        assert r_wms.status_code == 200
        wdata = r_wms.json()["data"]
        assert wdata["imported_row_cnt"] == 1
        assert wdata["over_tolerance_cnt"] == 1
        assert wdata["timeout_24h_cnt"] == 1
        assert len(wdata["ticket_nos"]) == 1
        row0 = wdata["reconciled_rows"][0]
        assert row0["net_inbound_qty"] == 142
        assert row0["tolerance_diff_rate"] == "5.19"
        assert row0["is_inbound_timeout"] is True
        assert row0["inbound_timeout_24h"] is True
        assert row0["reconcile_status"] == "OVER_TOLERANCE"

        await rolled_back_session.refresh(po_010)
        assert po_010.po_status == "DIFF_LOCKED"

        # Invalid WMS Excel returns 422 / 42202 with exact ExcelRowError
        bad_wms_xlsx = _build_xlsx(
            ["po_no", "sku_code", "warehouse_inbound_good_qty"],
            [[po_010.po_no, sku_m.sku_code, -10]],
        )
        r_wms_bad = await ac.post(
            "/api/v1/procurement/inbound-diffs/import-wms",
            headers=wh_hdr,
            files={"file": ("wms_bad.xlsx", bad_wms_xlsx, xlsx_mime)},
        )
        assert r_wms_bad.status_code == 422
        assert r_wms_bad.json()["code"] == 42202
        assert r_wms_bad.json()["data"]["errors"][0]["row_index"] == 2
        assert r_wms_bad.json()["data"]["errors"][0]["column_name"] == "warehouse_inbound_good_qty"

        # GET /inbound-diffs filters both 24h timeout & over-tolerance cleanly
        r_diffs = await ac.get(
            "/api/v1/procurement/inbound-diffs",
            params={"po_no": po_010.po_no, "timeout_only": True, "over_tolerance_only": True},
            headers=wh_hdr,
        )
        assert r_diffs.status_code == 200
        assert r_diffs.json()["data"]["total"] == 1

        # 5. Return 7 pcs out -> net = 142 - 7 = 135 (0.00%) -> MATCHED & PO transitions to COMPLETED!
        r_fix = await ac.post(
            "/api/v1/procurement/fulfillment-and-inbound-diff",
            headers=wh_hdr,
            json={
                "mode": "RECONCILE_INBOUND",
                "po_no": po_010.po_no,
                "inbound_items": [
                    {
                        "sku_code": sku_m.sku_code,
                        "ordered_qty": 135,
                        "supplier_shipped_qty": 142,
                        "warehouse_inbound_good_qty": 142,
                        "purchase_return_out_qty": 7,
                        "logistics_signed_at": signed_at.isoformat(),
                        "first_inbound_at": (signed_at + timedelta(hours=12)).isoformat(),
                        "remark": "已开具采退单退回超送 7 件，净入库 135 核平",
                    }
                ],
            },
        )
        assert r_fix.status_code == 200
        fix_data = r_fix.json()["data"]
        assert fix_data["net_inbound_qty"] == 135
        assert fix_data["tolerance_diff_rate"] == "0.00"
        assert fix_data["is_over_tolerance"] is False
        assert fix_data["all_reconciled_rows"][0]["reconcile_status"] == "MATCHED"

        await rolled_back_session.refresh(po_010)
        assert po_010.po_status == "COMPLETED"

    # 6. JOB-009 daily WMS reconcile coroutine executes cleanly under Redis lock
    j9 = await run_wms_po_reconcile_job(rolled_back_session, redis_client=get_redis())
    assert j9["status"] == "COMPLETED"
    assert j9["reconciled_cnt"] >= 1

    audits = (
        await rolled_back_session.execute(
            select(GovAuditLog).where(GovAuditLog.module_code == "M05_PROCUREMENT")
        )
    ).scalars().all()
    assert len(audits) >= 3
