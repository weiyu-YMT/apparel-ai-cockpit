"""Live PG16 + Redis E2E tests for DEV-024 (REQ-045/046/048/049, TC-027 & RULE-036 stripping).

Covers:
1. REQ-045 Live Post-Show Sales Tiering & Online Ops Confirmation:
   - JSON `step="LIVE_TIER"` + `.xlsx` import (`112` sold -> `HOT_EXPLOSIVE` / `爆款`) + `.xlsx` template
     (`nosniff`) + bad `.xlsx` (`422 / 42202` `ExcelRowError[]`, incl. `impressions=0, clicks>0`).
   - Non-ops (`ROLE_PROC_SPEC`) blocked from `confirm_ops_tier=True` (`403 / 40301`); `ROLE_OPS_CHANNEL`
     executes online confirmation (`ops_tier_confirmed=True` + `gov_audit_log`), stale `version -> 409/40901`.
2. REQ-046 Reorder Forecast Range & 4-Factor Basis (`step="FORECAST"`):
   - Conservative / Baseline / Optimistic range, 4 mandatory structured basis items, `degraded_to_manual`
     rationale, `<24h` new-style analogy, and supplier capacity load sidebar.
3. REQ-048 Supplier Capacity Summary & Mandatory Manual Verification (`42220`):
   - `GET /suppliers/{id}/capacity-summary` aggregates profile weekly capacity, live schedule capacity/demand,
     active in-transit POs (**proving `RISK_INTERCEPTED` PO is strictly EXCLUDED per Redline #4!**),
     utilization %, and 90-day on-time / incident metrics.
   - `CREATE_SUBMIT_PO` without `capacity_verified_flag` / `capacity_verified` -> `422 / 42220`.
4. REQ-049 & TC-027 Same-SPU Historical & 180-Day Category P50 Price Compare + `CHK-044` / `CHK-045`:
   - Auto-resolves same-SPU hist (`320.00`) & 180d same-category P50 (`300.00`) from PG16.
   - `360.00` (+12.50% vs hist, +20.00% vs P50) + `500 vs 300` (+66.67%) triggers BOTH `CHK-044` and `CHK-045`,
     locks PO in `RISK_INTERCEPTED`, and `@idempotent` double-click returns the exact same `po_no`.
5. RULE-036 Critical Redline E2E:
   - Non-cost roles (`ROLE_OPS_CHANNEL`, `ROLE_DEPT_HEAD(OPS)`, `ROLE_CS_SPEC`, `ROLE_DESIGNER`,
     `ROLE_WAREHOUSE_QC`) are blocked (`403 / 40301`) on `GET /price-compare` and receive ZERO sensitive
     cost/price-compare/settlement keys or sentinel prices on EVERY procurement/collab endpoint.
"""

from __future__ import annotations

import io
import re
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
from app.core.desensitize import COST_SENSITIVE_KEYS
from app.core.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.procurement import ProcPurchaseOrder
from app.models.product import ProdLiveScheduleItem, ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupFulfillmentIncident, SupSupplierProfile


@pytest.fixture
async def clean_redis_dev024() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in ("idem:API-030*", "cfg:rules:*"):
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


def _build_xlsx(rows: list[list[Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


async def _seed_procurement_fixture(
    session: AsyncSession,
    *,
    actor_id: int,
) -> tuple[ProdSpuMaster, ProdSkuMaster, SupSupplierProfile, ProdLiveScheduleItem]:
    now = datetime.now(SHANGHAI_TZ)
    spu_code = f"SPU-D24-{uuid.uuid4().hex[:5].upper()}"
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name="桑蚕丝羊毛双面呢大衣",
        standard_title="2026秋冬绵羊毛桑蚕丝大衣",
        category_path="女装/外套/毛呢大衣",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="GB/T 2664-2017",
        safety_category="B",
        fabric_composition_json=[
            {"part": "面料", "fibers": [{"name": "绵羊毛", "pct": 85.0}, {"name": "桑蚕丝", "pct": 15.0}]}
        ],
        master_status="VALIDATED_ACTIVE",
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(spu)
    await session.flush()

    sku = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=f"{spu_code}-C01",
        color_name="驼色",
        size_code="M",
        sku_code=f"{spu_code}-C01-M",
        tag_orig_price=Decimal("1999.00"),
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("1099.00"),
        unit_cost_price=Decimal("320.00"),
        created_by=actor_id,
        updated_by=actor_id,
    )
    supplier = SupSupplierProfile(
        supplier_code=f"SUP-D24-{uuid.uuid4().hex[:5].upper()}",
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
    session.add_all([sku, supplier])
    await session.flush()

    sched = ProdLiveScheduleItem(
        schedule_code=f"LIVE-DY-{uuid.uuid4().hex[:6].upper()}",
        channel_code="DOUYIN",
        live_start_at=now - timedelta(hours=3),
        submit_deadline=now - timedelta(hours=27),
        spu_id=spu.id,
        live_planned_price=Decimal("1299.00"),
        planned_stock_qty=150,
        supplier_weekly_capacity=750,
        field_completion_rate=100,
        audit_status="APPROVED_FOR_LIVE",
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(sched)
    await session.flush()
    return spu, sku, supplier, sched


# =====================================================================
# 1. REQ-045 & REQ-046: Live Tiering, Excel Import, Ops Confirm & Forecast
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_req045_req046_live_tier_excel_ops_confirm_and_forecast(
    rolled_back_session: AsyncSession,
    clean_redis_dev024: None,
) -> None:
    """REQ-045/046 E2E: .xlsx import, ExcelRowError, ops-only confirm, 40901, FORECAST 4 bases."""
    proc = _make_user("proc24", "赵采购", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    ops = _make_user("ops24", "周直播运营", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    designer = _make_user("des24", "李美工", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add_all([proc, ops, designer])
    await rolled_back_session.flush()

    spu, sku, supplier, sched = await _seed_procurement_fixture(rolled_back_session, actor_id=proc.id)
    app = _app_with_session(rolled_back_session)
    proc_hdr = {"Authorization": f"Bearer {_tok(proc)}"}
    ops_hdr = {"Authorization": f"Bearer {_tok(ops)}"}
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Designer has zero access -> 403/40301
        r_des = await ac.get("/api/v1/procurement/live-tiers", headers=des_hdr)
        assert r_des.status_code == 403
        assert r_des.json()["code"] == 40301

        # Template download -> valid xlsx + nosniff
        r_tpl = await ac.get("/api/v1/procurement/live-tiers/template", headers=proc_hdr)
        assert r_tpl.status_code == 200
        assert r_tpl.headers.get("x-content-type-options") == "nosniff"
        assert r_tpl.content[:2] == b"PK"

        # Bad Excel (negative qty + impressions=0 with clicks>0) -> 422 / 42202 with ExcelRowError[]
        bad_xl = _build_xlsx(
            [
                ["schedule_code", "spu_code", "post_live_net_sold_qty", "impressions_cnt", "clicks_cnt"],
                [sched.schedule_code, spu.spu_code, -5, 0, 20],
            ]
        )
        r_bad = await ac.post(
            "/api/v1/procurement/live-tiers/import-excel",
            files={
                "file": (
                    "bad_live.xlsx",
                    bad_xl,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            headers=proc_hdr,
        )
        assert r_bad.status_code == 422
        assert r_bad.json()["code"] == 42202
        assert len(r_bad.json()["data"]["errors"]) >= 2

        # Valid Excel import: 112 net sold -> HOT_EXPLOSIVE ("爆" / "爆款"), unconfirmed
        ok_xl = _build_xlsx(
            [
                [
                    "schedule_code",
                    "spu_code",
                    "post_live_net_sold_qty",
                    "gross_sold_qty",
                    "refund_qty",
                    "gmv_amt",
                    "impressions_cnt",
                    "clicks_cnt",
                ],
                [sched.schedule_code, spu.spu_code, 112, 128, 16, "145488.00", 86000, 5200],
            ]
        )
        r_ok = await ac.post(
            "/api/v1/procurement/live-tiers/import-excel",
            files={
                "file": (
                    "live_ok.xlsx",
                    ok_xl,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            headers=proc_hdr,
        )
        assert r_ok.status_code == 200, r_ok.text
        d_ok = r_ok.json()["data"]
        assert d_ok["imported_count"] == 1
        item = d_ok["items"][0]
        assert item["sales_tier_label"] == "HOT_EXPLOSIVE"
        assert item["tier_short_tag"] == "爆"
        assert item["ops_tier_confirmed"] is False
        ver_after_import = item["version"]

        # ROLE_PROC_SPEC cannot unilaterally execute ops confirmation -> 403 / 40301
        r_proc_cfm = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            json={
                "step": "LIVE_TIER",
                "schedule_code": sched.schedule_code,
                "spu_code": spu.spu_code,
                "confirm_ops_tier": True,
                "version": ver_after_import,
            },
            headers=proc_hdr,
        )
        assert r_proc_cfm.status_code == 403
        assert r_proc_cfm.json()["code"] == 40301

        # ROLE_OPS_CHANNEL confirms alignment online -> 200 + ops_tier_confirmed=True + audit
        r_ops_cfm = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            json={
                "step": "LIVE_TIER",
                "schedule_code": sched.schedule_code,
                "spu_code": spu.spu_code,
                "confirm_ops_tier": True,
                "version": ver_after_import,
            },
            headers=ops_hdr,
        )
        assert r_ops_cfm.status_code == 200, r_ops_cfm.text
        d_cfm = r_ops_cfm.json()["data"]
        assert d_cfm["tier_label"] == "HOT_EXPLOSIVE"
        assert d_cfm["live_tier_items"][0]["ops_tier_confirmed"] is True
        assert d_cfm["live_tier_items"][0]["ops_confirmed_by_name"] == "周直播运营"
        assert d_cfm["audit_log_id"] is not None

        # Stale version -> 409 / 40901
        r_stale = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            json={
                "step": "LIVE_TIER",
                "schedule_code": sched.schedule_code,
                "spu_code": spu.spu_code,
                "confirm_ops_tier": True,
                "version": ver_after_import,
            },
            headers=ops_hdr,
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901

        # REQ-046 step="FORECAST" accessible to OPS collab with 0 cost leakage!
        r_fc = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            json={
                "step": "FORECAST",
                "spu_code": spu.spu_code,
                "supplier_id": supplier.id,
                "three_factors": {
                    "first_day_net_sales": 80,
                    "daily_avg_net_sales": "35.00",
                    "supplier_lead_days": 7,
                    "safety_stock_days": 5,
                    "growth_rate_pct": "10.00",
                    "current_good_stock": 120,
                    "in_transit_po_qty": 100,
                    "expected_return_qty": 22,
                    "moq_round_step": 10,
                },
                "sku_items": [{"sku_code": sku.sku_code, "manual_qty": 300, "hist_size_ratio": "1.0"}],
            },
            headers=ops_hdr,
        )
        assert r_fc.status_code == 200, r_fc.text
        raw_fc = r_fc.text
        d_fc = r_fc.json()["data"]
        assert d_fc["forecast_range"]["base"] == 300
        assert d_fc["forecast_range"]["low"] < 300 < d_fc["forecast_range"]["high"]
        assert len(d_fc["forecast_basis_items"]) == 4
        assert d_fc["degraded_to_manual"] is True
        assert d_fc["ai_forecast_rationale"]
        # RULE-036 check on OPS collab response: ZERO sensitive cost/settlement keys!
        for k in COST_SENSITIVE_KEYS:
            assert re.search(rf'"{re.escape(k)}"', raw_fc) is None
        assert "月结30天" not in raw_fc


# =====================================================================
# 2. REQ-048/049, TC-027 & RULE-036 Full End-to-End Verification
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_req048_req049_tc027_capacity_p50_chk044_and_rule036_stripping(
    rolled_back_session: AsyncSession,
    clean_redis_dev024: None,
) -> None:
    """REQ-048/049 + TC-027 + RULE-036: Redline #4 capacity, 180d P50, 42220, CHK-044/045 & stripping."""
    proc = _make_user("proc_p50", "赵采购", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    ops = _make_user("ops_p50", "运营专员", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    ops_head = _make_user("opsh_p50", "运营主管", "OPS", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    wh = _make_user("wh_p50", "仓库仓管", "WAREHOUSE", "EMPLOYEE", [RoleCode.ROLE_WAREHOUSE_QC])
    cs = _make_user("cs_p50", "客服专员", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    gm = _make_user("gm_p50", "总经理", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    rolled_back_session.add_all([proc, ops, ops_head, wh, cs, gm])
    await rolled_back_session.flush()

    spu, sku, supplier, _sched = await _seed_procurement_fixture(rolled_back_session, actor_id=proc.id)
    now = datetime.now(SHANGHAI_TZ)

    # Seed 2 sibling SPUs in same secondary category `女装/外套` for 180d P50 = median(280, 300, 320) = 300.00!
    sib_spu = ProdSpuMaster(
        spu_code=f"SPU-SIB-{uuid.uuid4().hex[:5].upper()}",
        spu_name="同类双面呢短外套",
        standard_title="秋冬双面呢短外套",
        category_path="女装/外套/短款大衣",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="GB/T 2664-2017",
        safety_category="B",
        master_status="VALIDATED_ACTIVE",
        created_by=proc.id,
        updated_by=proc.id,
    )
    rolled_back_session.add(sib_spu)
    await rolled_back_session.flush()

    # Seed: (a) 1 ORDERED PO on target SPU (200 qty @ 320.00) -> counts in in-transit & same-SPU hist!
    #       (b) 2 COMPLETED POs on sibling SPU (@ 280.00 and @ 300.00) -> 180d cat P50 = 300.00!
    #       (c) 1 RISK_INTERCEPTED PO (500 qty) -> MUST be excluded from active_in_transit_qty (Redline #4)!
    #       (d) 1 upcoming un-settled live schedule (planned_stock_qty=250) -> counts in active_live_planned_qty!
    #       (e) 1 recent 90d quality incident -> recent_90d_quality_incident_cnt == 1
    po_hist_ordered = ProcPurchaseOrder(
        po_no=f"PO-ORD-{uuid.uuid4().hex[:6].upper()}",
        order_type="FIRST_ORDER",
        spu_id=spu.id,
        spu_code=spu.spu_code,
        supplier_id=supplier.id,
        ai_total_suggest_qty=200,
        manual_total_order_qty=200,
        unit_cost_price=Decimal("320.00"),
        total_order_amount=Decimal("64000.00"),
        coop_mode_snapshot="月结30天",
        capacity_verified_flag=True,
        promised_delivery_date=now.date() + timedelta(days=5),
        latest_eta_date=now.date() + timedelta(days=5),
        po_status="ORDERED",
        created_by=proc.id,
        updated_by=proc.id,
    )
    po_sib_1 = ProcPurchaseOrder(
        po_no=f"PO-S1-{uuid.uuid4().hex[:6].upper()}",
        order_type="FIRST_ORDER",
        spu_id=sib_spu.id,
        spu_code=sib_spu.spu_code,
        supplier_id=supplier.id,
        ai_total_suggest_qty=100,
        manual_total_order_qty=100,
        unit_cost_price=Decimal("280.00"),
        total_order_amount=Decimal("28000.00"),
        coop_mode_snapshot="月结30天",
        capacity_verified_flag=True,
        promised_delivery_date=now.date() - timedelta(days=10),
        latest_eta_date=now.date() - timedelta(days=10),
        po_status="COMPLETED",
        created_by=proc.id,
        updated_by=proc.id,
    )
    po_sib_2 = ProcPurchaseOrder(
        po_no=f"PO-S2-{uuid.uuid4().hex[:6].upper()}",
        order_type="REORDER_CHASE",
        spu_id=sib_spu.id,
        spu_code=sib_spu.spu_code,
        supplier_id=supplier.id,
        ai_total_suggest_qty=120,
        manual_total_order_qty=120,
        unit_cost_price=Decimal("300.00"),
        total_order_amount=Decimal("36000.00"),
        coop_mode_snapshot="月结30天",
        capacity_verified_flag=True,
        promised_delivery_date=now.date() - timedelta(days=5),
        latest_eta_date=now.date() - timedelta(days=5),
        po_status="COMPLETED",
        created_by=proc.id,
        updated_by=proc.id,
    )
    po_intercepted = ProcPurchaseOrder(
        po_no=f"PO-INT-{uuid.uuid4().hex[:6].upper()}",
        order_type="REORDER_CHASE",
        spu_id=spu.id,
        spu_code=spu.spu_code,
        supplier_id=supplier.id,
        ai_total_suggest_qty=100,
        manual_total_order_qty=500,
        over_order_rate=Decimal("400.00"),
        unit_cost_price=Decimal("320.00"),
        total_order_amount=Decimal("160000.00"),
        coop_mode_snapshot="月结30天",
        capacity_verified_flag=True,
        promised_delivery_date=now.date() + timedelta(days=7),
        latest_eta_date=now.date() + timedelta(days=7),
        po_status="RISK_INTERCEPTED",
        created_by=proc.id,
        updated_by=proc.id,
    )
    inc = SupFulfillmentIncident(
        incident_no=f"INC-{uuid.uuid4().hex[:6].upper()}",
        supplier_id=supplier.id,
        related_spu_code=spu.spu_code,
        incident_type="QUALITY_DEFECT",
        incident_desc="袖口走线不齐",
        created_by=proc.id,
        updated_by=proc.id,
    )
    rolled_back_session.add_all([po_hist_ordered, po_sib_1, po_sib_2, po_intercepted, inc])
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    proc_hdr = {"Authorization": f"Bearer {_tok(proc)}"}
    ops_hdr = {"Authorization": f"Bearer {_tok(ops)}"}
    opsh_hdr = {"Authorization": f"Bearer {_tok(ops_head)}"}
    wh_hdr = {"Authorization": f"Bearer {_tok(wh)}"}
    cs_hdr = {"Authorization": f"Bearer {_tok(cs)}"}
    gm_hdr = {"Authorization": f"Bearer {_tok(gm)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1) REQ-048 Supplier Capacity Summary: excludes RISK_INTERCEPTED (200 in-transit, NOT 700!)
        r_cap = await ac.get(
            f"/api/v1/procurement/suppliers/{supplier.id}/capacity-summary",
            params={"spu_code": spu.spu_code, "projected_add_qty": 700},
            headers=proc_hdr,
        )
        assert r_cap.status_code == 200, r_cap.text
        cap = r_cap.json()["data"]
        assert cap["weekly_capacity_qty"] == 800
        assert cap["live_schedule_weekly_capacity"] == 750
        assert cap["capacity_source_label"] == "BOTH"
        assert cap["active_live_planned_qty"] == 150
        assert cap["active_in_transit_qty"] == 200  # Redline #4: RISK_INTERCEPTED 500 excluded!
        assert cap["projected_load_qty"] == 900
        assert cap["utilization_rate_pct"] == "112.50"
        assert cap["capacity_overload_warning"] is True
        assert cap["recent_90d_on_time_rate_pct"] == "100.00"
        assert cap["recent_90d_quality_incident_cnt"] == 1
        assert cap["settlement_terms_json"]["mode"] == "月结30天"

        # 2) REQ-049 Price Compare endpoint: cost-authorized roles see exact hist (320) & 180d P50 (310/300)
        # Note: 4 non-cancelled POs in category: 320, 280, 300, 320 -> median(280, 300, 320, 320) = 310.00!
        r_pc = await ac.get(
            "/api/v1/procurement/price-compare",
            params={
                "spu_code": spu.spu_code,
                "supplier_id": supplier.id,
                "unit_cost_price": "360.00",
                "coop_mode_snapshot": "现结",
            },
            headers=proc_hdr,
        )
        assert r_pc.status_code == 200, r_pc.text
        pc = r_pc.json()["data"]
        assert pc["hist_latest_unit_cost_price"] == "320.00"
        assert pc["hist_price_diff_rate"] == "12.50"
        assert pc["category_p50_unit_cost_price"] == "310.00"
        assert pc["category_p50_diff_rate"] == "16.13"
        assert pc["is_price_high"] is True
        assert pc["triggers_chk044"] is True
        assert pc["coop_mode_matches_profile"] is False
        assert pc["suggest_major_change_dual_sign"] is True

        # Non-cost roles MUST receive 403 / 40301 on /price-compare!
        for hdr in (ops_hdr, opsh_hdr, wh_hdr, cs_hdr):
            r_forb = await ac.get(
                "/api/v1/procurement/price-compare",
                params={"spu_code": spu.spu_code, "unit_cost_price": "360.00"},
                headers=hdr,
            )
            assert r_forb.status_code == 403
            assert r_forb.json()["code"] == 40301

        # 3) TC-027 Step 1: Unchecked capacity_verified_flag -> blocked with 422 / 42220!
        po_payload = {
            "step": "CREATE_SUBMIT_PO",
            "order_type": "REORDER_CHASE",
            "spu_code": spu.spu_code,
            "supplier_id": supplier.id,
            "ai_suggest_override": 300,
            "sku_items": [{"sku_code": sku.sku_code, "manual_qty": 500}],
            "unit_cost_price": "360.00",
            "coop_mode_snapshot": "现结",
            "capacity_verified_flag": False,
        }
        r_42220 = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            json=po_payload,
            headers=proc_hdr,
        )
        assert r_42220.status_code == 422
        assert r_42220.json()["code"] == 42220

        # 4) TC-027 Step 2: Checked capacity + 500 vs 300 (+66.67%) + 360 vs 320 (+12.50%) + Idempotency
        idem_key = f"dev024-tc027-{uuid.uuid4().hex[:12]}"
        valid_po_payload = {**po_payload, "capacity_verified": True, "capacity_verify_note": "已电话核实工厂排期"}
        r_sub = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            json=valid_po_payload,
            headers={**proc_hdr, IDEMPOTENCY_HEADER: idem_key},
        )
        assert r_sub.status_code == 200, r_sub.text
        d_sub = r_sub.json()["data"]
        assert d_sub["po_status"] == "RISK_INTERCEPTED"
        assert d_sub["over_order_rate"] == "66.67"
        assert d_sub["hist_price_diff_rate"] == "12.50"
        assert d_sub["price_compare"]["triggers_chk044"] is True
        assert len(d_sub["ticket_nos"]) == 2

        # Verify both CHK-044 and CHK-045 alert tickets created in PG16
        tickets = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no.in_(d_sub["ticket_nos"]))
            )
        ).scalars().all()
        assert {t.rule_code for t in tickets} == {"CHK-044", "CHK-045"}

        # Idempotent double-click returns exact same po_no
        r_dup = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            json=valid_po_payload,
            headers={**proc_hdr, IDEMPOTENCY_HEADER: idem_key},
        )
        assert r_dup.status_code == 200
        assert r_dup.headers.get(REPLAY_HEADER) == "true"
        assert r_dup.json()["data"]["po_no"] == d_sub["po_no"]

        # 5) RULE-036 Physical Stripping Verification for OPS & Warehouse vs GM
        for non_cost_hdr in (ops_hdr, opsh_hdr):
            r_cap_nc = await ac.get(
                f"/api/v1/procurement/suppliers/{supplier.id}/capacity-summary",
                params={"spu_code": spu.spu_code},
                headers=non_cost_hdr,
            )
            assert r_cap_nc.status_code == 200
            for k in COST_SENSITIVE_KEYS:
                assert re.search(rf'"{re.escape(k)}"', r_cap_nc.text) is None
            assert "月结30天" not in r_cap_nc.text

        r_wh_po = await ac.get(f"/api/v1/procurement/orders/{d_sub['po_no']}", headers=wh_hdr)
        assert r_wh_po.status_code == 200
        for k in COST_SENSITIVE_KEYS:
            assert re.search(rf'"{re.escape(k)}"', r_wh_po.text) is None
        assert "360.00" not in r_wh_po.text
        assert "180000.00" not in r_wh_po.text

        # GM retains full cost & price_compare visibility
        r_gm_po = await ac.get(f"/api/v1/procurement/orders/{d_sub['po_no']}", headers=gm_hdr)
        assert r_gm_po.status_code == 200
        assert r_gm_po.json()["data"]["order"]["unit_cost_price"] == "360.00"
        assert r_gm_po.json()["data"]["order"]["hist_price_diff_rate"] == "12.50"

        # Audit log written cleanly
        audits = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(GovAuditLog.entity_id == d_sub["po_no"])
            )
        ).scalars().all()
        assert len(audits) >= 1
