"""Live PG16 + Redis E2E tests for DEV-018: API-026, API-027(ORDER_OVERDUE), JOB-005/006.

Covers:
1. TC-024 & Redline #4 (`API-026`):
   - SKU A (`PURCHASE_UNARRIVED`): seeded with 1 `ORDERED` PO (+100) AND 1 `RISK_INTERCEPTED` PO (+500)
     -> verifies `po_unarrived_qty == 100` (500 strictly excluded!), `raw=10 < 15` -> `CHK-006` (`MEDIUM`),
     formula inspect card reports `excluded_intercepted_po_qty == 500`.
   - SKU B (`NEW_INBOUND`): `120*3 - 180 - 90 = 90` -> `45/27/11/7`, NORMAL (0 alert).
   - SKU C (`OLD_RETURN_STOCK`): `(10+20)*3 - 110 = -20` -> `raw=-20`, 4 channels strictly `0/0/0/0`,
     `abnormal_stock_report_status == 'NEED_REPORT'`, `CHK-006` triggered.
   - `SUBMIT_ABNORMAL_REPORT`: missing `disposal_plan` -> `422 / 42217`; valid payload -> `REPORTED` + audit.
   - OPS & PROC see identical same-source snapshots; `RULE-036` zero cost leakage; `cs:spu_card:*` invalidated.
   - 30s Redis debounce on consecutive unforced global `RECALC_ALL`.
2. TC-025 Order Branch (`API-027`):
   - 4 orders (`24H` 3h / `48H` 6h / `3D` 15h / `7D` 50h) -> first 3 trigger `CHK-007`, 7D stays `NORMAL`.
   - Missing `promise_latest_ship_at` -> `422 / 40003`.
   - `URGE_FEEDBACK` writeback (`URGED_SHIPPED` + tracking no) + optimistic lock `40901` + snap bucket sync.
3. Excel `.xlsx` imports (inventory snapshot & pending orders): happy path + `ExcelRowError[]` on invalid rows.
4. `JOB-005` & `JOB-006` coroutines under Redis locks + RBAC (`40101` / `40301`).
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
from app.models.channel import OpsChannelInventorySnap
from app.models.governance import GovAlertTicket, SysUser
from app.models.procurement import ProcPurchaseOrder
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupSupplierProfile
from app.tasks.inventory_tasks import run_inventory_recalc_job, run_order_aging_patrol_job


@pytest.fixture
async def clean_redis_dev018() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in (
        "idem:API-026*",
        "idem:API-027*",
        "lock:inv:recalc_debounce*",
        "lock:job:inv_recalc*",
        "lock:job:order_aging*",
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


async def _seed_three_stage_skus(
    session: AsyncSession,
    *,
    actor_id: int,
) -> tuple[ProdSpuMaster, ProdSkuMaster, ProdSkuMaster, ProdSkuMaster]:
    spu_code = f"SPU-{uuid.uuid4().hex[:6].upper()}"
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name="三态库存测试双面呢大衣",
        standard_title="秋冬季羊毛双面呢大衣",
        category_path="女装/外套/毛呢大衣",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 81007-2022",
        safety_category="B",
        qc_report_url="https://minio.local/biz-assets/qc.pdf",
        fabric_composition_json=[
            {"part": "面料", "fibers": [{"name": "绵羊毛", "pct": 100.0}]}
        ],
        size_table_json={"unit": "cm", "sizes": ["S", "M", "L"]},
        care_and_selling_json={"wash": "干洗"},
        default_ship_window="48H",
        master_status="VALIDATED_ACTIVE",
        promotion_paused=False,
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(spu)
    await session.flush()

    sku_a = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=f"{spu_code}-A",
        color_name="驼色",
        size_code="S",
        sku_code=f"{spu_code}-A-S",
        stock_stage_type="PURCHASE_UNARRIVED",
        oversell_factor_k=Decimal("3.00"),
        safety_stock_threshold=15,
        tag_orig_price=Decimal("1699.00"),
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("1099.00"),
        unit_cost_price=Decimal("320.00"),
        created_by=actor_id,
        updated_by=actor_id,
    )
    sku_b = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=f"{spu_code}-B",
        color_name="藏青",
        size_code="M",
        sku_code=f"{spu_code}-B-M",
        stock_stage_type="NEW_INBOUND",
        oversell_factor_k=Decimal("3.00"),
        safety_stock_threshold=15,
        tag_orig_price=Decimal("1699.00"),
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("1099.00"),
        unit_cost_price=Decimal("320.00"),
        created_by=actor_id,
        updated_by=actor_id,
    )
    sku_c = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=f"{spu_code}-C",
        color_name="黑色",
        size_code="L",
        sku_code=f"{spu_code}-C-L",
        stock_stage_type="OLD_RETURN_STOCK",
        oversell_factor_k=Decimal("3.00"),
        safety_stock_threshold=15,
        tag_orig_price=Decimal("1699.00"),
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("1099.00"),
        unit_cost_price=Decimal("320.00"),
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add_all([sku_a, sku_b, sku_c])
    await session.flush()
    return spu, sku_a, sku_b, sku_c


# =====================================================================
# 1. TC-024 + Redline #4 (RISK_INTERCEPTED PO exclusion) + API-026
# =====================================================================


@pytest.mark.asyncio
async def test_tc024_three_stage_inventory_redline4_and_abnormal_report(
    rolled_back_session: AsyncSession,
    clean_redis_dev018: None,
) -> None:
    """Verify TC-024 (A=10/B=90/C=-20), Redline #4 PO exclusion, CHK-006, 42217, debounce & RBAC."""
    data_spec = _make_user("data", "数据专员小陈", "OPS", "EMPLOYEE", [RoleCode.ROLE_DATA_SPEC])
    proc_spec = _make_user("proc", "采购专员赵采购", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    designer = _make_user("des", "详情设计小李", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add_all([data_spec, proc_spec, designer])
    await rolled_back_session.flush()

    spu, sku_a, sku_b, sku_c = await _seed_three_stage_skus(
        rolled_back_session, actor_id=data_spec.id
    )

    # Seed supplier + 2 POs for sku_a: 1 ORDERED (100) + 1 RISK_INTERCEPTED (500, MUST BE EXCLUDED!)
    sup = SupSupplierProfile(
        supplier_code=f"SUP-{uuid.uuid4().hex[:6].upper()}",
        supplier_name="杭州锦绣服饰测试厂",
        credit_code=f"913301{uuid.uuid4().hex[:12].upper()}",
        supplier_type="EXISTING",
        license_url=["https://minio.local/biz-assets/lic.pdf"],
        license_expire_date=date(2028, 12, 31),
        main_category="外套",
        weekly_capacity_qty=800,
        standard_lead_days=7,
        settlement_terms_json={"mode": "月结30天"},
        qc_contact_info="13800001111",
        completeness_rate=100,
        profile_status="ACTIVE",
        created_by=proc_spec.id,
        updated_by=proc_spec.id,
    )
    rolled_back_session.add(sup)
    await rolled_back_session.flush()

    po_valid = ProcPurchaseOrder(
        po_no=f"PO-OK-{uuid.uuid4().hex[:6].upper()}",
        spu_id=spu.id,
        spu_code=spu.spu_code,
        supplier_id=sup.id,
        sku_order_lines_json=[{"sku_code": sku_a.sku_code, "manual_qty": 100}],
        ai_total_suggest_qty=100,
        manual_total_order_qty=100,
        unit_cost_price=Decimal("320.00"),
        total_order_amount=Decimal("32000.00"),
        promised_delivery_date=date(2026, 12, 30),
        latest_eta_date=date(2026, 12, 30),
        po_status="ORDERED",
        created_by=proc_spec.id,
        updated_by=proc_spec.id,
    )
    po_intercepted = ProcPurchaseOrder(
        po_no=f"PO-INT-{uuid.uuid4().hex[:6].upper()}",
        spu_id=spu.id,
        spu_code=spu.spu_code,
        supplier_id=sup.id,
        sku_order_lines_json=[{"sku_code": sku_a.sku_code, "manual_qty": 500}],
        ai_total_suggest_qty=100,
        manual_total_order_qty=500,
        over_order_rate=Decimal("400.00"),
        unit_cost_price=Decimal("320.00"),
        total_order_amount=Decimal("160000.00"),
        promised_delivery_date=date(2026, 12, 30),
        latest_eta_date=date(2026, 12, 30),
        po_status="RISK_INTERCEPTED",  # Redline #4: MUST NOT BE COUNTED!
        created_by=proc_spec.id,
        updated_by=proc_spec.id,
    )
    rolled_back_session.add_all([po_valid, po_intercepted])

    # Pre-seed unshipped/inbound/return factors on snaps (leave sku_a.po_unarrived_qty=0 so DB sync proves Redline #4!)
    rolled_back_session.add_all(
        [
            OpsChannelInventorySnap(
                sku_id=sku_a.id,
                sku_code=sku_a.sku_code,
                spu_code=spu.spu_code,
                po_unarrived_qty=0,
                unshipped_valid_order_qty=290,
                created_by=data_spec.id,
                updated_by=data_spec.id,
            ),
            OpsChannelInventorySnap(
                sku_id=sku_b.id,
                sku_code=sku_b.sku_code,
                spu_code=spu.spu_code,
                new_inbound_total_qty=120,
                shipped_order_qty=180,
                unshipped_valid_order_qty=90,
                created_by=data_spec.id,
                updated_by=data_spec.id,
            ),
            OpsChannelInventorySnap(
                sku_id=sku_c.id,
                sku_code=sku_c.sku_code,
                spu_code=spu.spu_code,
                return_in_transit_qty=10,
                return_in_warehouse_qty=20,
                unshipped_valid_order_qty=110,
                created_by=data_spec.id,
                updated_by=data_spec.id,
            ),
        ]
    )
    await rolled_back_session.flush()

    # Pre-warm CS SPU card cache to prove API-026 invalidates it
    redis = get_redis()
    cs_key = f"cs:spu_card:{spu.spu_code}"
    await redis.set(cs_key, '{"stale":true}', ex=60)

    app = _app_with_session(rolled_back_session)
    data_hdr = {"Authorization": f"Bearer {_tok(data_spec)}"}
    proc_hdr = {"Authorization": f"Bearer {_tok(proc_spec)}"}
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # RBAC: unauthenticated 40101, designer 40301
        assert (await ac.get("/api/v1/inventory/snapshots")).status_code == 401
        r_des = await ac.get("/api/v1/inventory/snapshots", headers=des_hdr)
        assert r_des.status_code == 403
        assert r_des.json()["code"] == 40301

        # 1. API-026 RECALC_ALL across the 3 SKUs with sync_po_from_db=True
        idem_k = f"idem-inv-{uuid.uuid4().hex[:10]}"
        r_calc = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers={**data_hdr, IDEMPOTENCY_HEADER: idem_k},
            json={
                "action": "RECALC_ALL",
                "sku_codes": [sku_a.sku_code, sku_b.sku_code, sku_c.sku_code],
                "sync_po_from_db": True,
            },
        )
        assert r_calc.status_code == 200
        assert r_calc.headers.get(REPLAY_HEADER) == "false"
        cdata = r_calc.json()["data"]
        assert cdata["updated_sku_cnt"] == 3
        assert cdata["low_stock_alert_cnt"] == 2  # A and C; B is NORMAL!
        assert cdata["negative_pool_cnt"] == 1  # C only
        assert len(cdata["chk006_tickets"]) == 2
        assert await redis.get(cs_key) is None  # Cache actively evicted!

        by_sku = {it["sku_code"]: it for it in cdata["sku_snapshots"]}
        # SKU A: Redline #4 -> po_unarrived_qty MUST be 100 (NOT 600!), raw = 10 -> CHK-006
        assert by_sku[sku_a.sku_code]["po_unarrived_qty"] == 100
        assert by_sku[sku_a.sku_code]["raw_sellable_pool_qty"] == 10
        assert by_sku[sku_a.sku_code]["is_low_stock"] is True
        assert by_sku[sku_a.sku_code]["chk006_ticket_no"] is not None
        assert "unit_cost_price" not in by_sku[sku_a.sku_code]  # RULE-036

        # SKU B: raw = 90 -> 45/27/11/7, NORMAL
        assert by_sku[sku_b.sku_code]["raw_sellable_pool_qty"] == 90
        assert by_sku[sku_b.sku_code]["channel_sellable_json"] == {
            "DOUYIN": 45,
            "TMALL": 27,
            "WECHAT_VIDEO": 11,
            "XIAOHONGSHU": 7,
        }
        assert by_sku[sku_b.sku_code]["is_low_stock"] is False

        # SKU C: raw = -20, 4 channels clamped strictly to 0, abnormal_stock_report_status == NEED_REPORT
        assert by_sku[sku_c.sku_code]["raw_sellable_pool_qty"] == -20
        assert by_sku[sku_c.sku_code]["channel_sellable_json"] == {
            "DOUYIN": 0,
            "TMALL": 0,
            "WECHAT_VIDEO": 0,
            "XIAOHONGSHU": 0,
        }
        assert by_sku[sku_c.sku_code]["abnormal_stock_report_status"] == "NEED_REPORT"

        # Verify CHK-006 alerts persisted in PG16
        tkts = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(
                    GovAlertTicket.ticket_no.in_(cdata["chk006_tickets"])
                )
            )
        ).scalars().all()
        assert len(tkts) == 2
        assert all(t.rule_code == "CHK-006" and t.severity_level == "MEDIUM" for t in tkts)

        # 2. Formula Inspect Card confirms Redline #4 excluded_intercepted_po_qty == 500
        r_card = await ac.get(
            f"/api/v1/inventory/snapshots/{sku_a.sku_code}/formula", headers=proc_hdr
        )
        assert r_card.status_code == 200
        card = r_card.json()["data"]
        assert card["po_unarrived_qty"] == 100
        assert card["excluded_intercepted_po_qty"] == 500
        assert card["raw_sellable_pool_qty"] == 10

        # Same-source parity: DATA_SPEC & PROC_SPEC read identical snapshot totals
        r_ops_v = await ac.get(
            "/api/v1/inventory/snapshots", params={"keyword": spu.spu_code}, headers=data_hdr
        )
        r_proc_v = await ac.get(
            "/api/v1/inventory/snapshots", params={"keyword": spu.spu_code}, headers=proc_hdr
        )
        assert r_ops_v.json()["data"]["records"] == r_proc_v.json()["data"]["records"]

        # 3. SUBMIT_ABNORMAL_REPORT: missing disposal_plan -> 422 / 42217; valid -> REPORTED
        r_bad_ab = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers={**proc_hdr, IDEMPOTENCY_HEADER: f"idem-ab0-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "SUBMIT_ABNORMAL_REPORT",
                "sku_codes": [sku_c.sku_code],
                "abnormal_reason": "老品集中销退未入库造成负库存",
                "disposal_plan": "",
            },
        )
        assert r_bad_ab.status_code == 422
        assert r_bad_ab.json()["code"] == 42217

        r_ok_ab = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers={**proc_hdr, IDEMPOTENCY_HEADER: f"idem-ab1-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "SUBMIT_ABNORMAL_REPORT",
                "sku_codes": [sku_c.sku_code],
                "abnormal_reason": "老品集中销退未入库造成负库存",
                "disposal_plan": "已暂停推广并安排仓库48h内优先质检上架",
            },
        )
        assert r_ok_ab.status_code == 200
        assert r_ok_ab.json()["data"]["sku_snapshots"][0]["abnormal_stock_report_status"] == "REPORTED"

        # 4. 30s Redis debounce on consecutive unforced global RECALC_ALL
        r_g1 = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers=data_hdr,
            json={"action": "RECALC_ALL"},
        )
        assert r_g1.status_code == 200
        assert r_g1.json()["data"]["debounced"] is False

        r_g2 = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers=data_hdr,
            json={"action": "RECALC_ALL"},
        )
        assert r_g2.status_code == 200
        assert r_g2.json()["data"]["debounced"] is True

        # 5. Excel import happy path + ExcelRowError on bad row
        good_xlsx = _build_xlsx(
            ["sku_code", "stock_stage_type", "new_inbound_total_qty", "shipped_order_qty", "unshipped_valid_order_qty"],
            [[sku_b.sku_code, "NEW_INBOUND", 100, 100, 50]],
        )
        xlsx_mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        r_imp_ok = await ac.post(
            "/api/v1/inventory/import-snapshot",
            headers=data_hdr,
            files={"file": ("inv.xlsx", good_xlsx, xlsx_mime)},
        )
        assert r_imp_ok.status_code == 200
        assert r_imp_ok.json()["data"]["imported_sku_cnt"] == 1

        bad_xlsx = _build_xlsx(
            ["sku_code", "po_unarrived_qty"],
            [[sku_a.sku_code, -5]],
        )
        r_imp_bad = await ac.post(
            "/api/v1/inventory/import-snapshot",
            headers=data_hdr,
            files={"file": ("bad_inv.xlsx", bad_xlsx, xlsx_mime)},
        )
        assert r_imp_bad.status_code == 422
        assert r_imp_bad.json()["code"] == 42202
        assert r_imp_bad.json()["data"]["errors"][0]["row_index"] == 2
        assert r_imp_bad.json()["data"]["errors"][0]["column_name"] == "po_unarrived_qty"


# =====================================================================
# 2. TC-025 Order Branch (`API-027` ORDER_OVERDUE & URGE_FEEDBACK) + JOB-005/006
# =====================================================================


@pytest.mark.asyncio
async def test_tc025_pending_order_aging_urge_feedback_excel_and_jobs(
    rolled_back_session: AsyncSession,
    clean_redis_dev018: None,
) -> None:
    """Verify TC-025 4-tier aging, 40003 missing ship timestamp, URGE_FEEDBACK + 40901, Excel & JOB-005/006."""
    cs_ship = _make_user("csship", "客服发货岗小王", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    ops_emp = _make_user("ops", "渠道运营小周", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    rolled_back_session.add_all([cs_ship, ops_emp])
    await rolled_back_session.flush()

    spu, sku_a, sku_b, _sku_c = await _seed_three_stage_skus(
        rolled_back_session, actor_id=ops_emp.id
    )
    snap_a = OpsChannelInventorySnap(
        sku_id=sku_a.id,
        sku_code=sku_a.sku_code,
        spu_code=spu.spu_code,
        po_unarrived_qty=10,
        unshipped_valid_order_qty=20,
        created_by=ops_emp.id,
        updated_by=ops_emp.id,
    )
    rolled_back_session.add(snap_a)
    await rolled_back_session.flush()

    now = datetime.now(SHANGHAI_TZ)
    app = _app_with_session(rolled_back_session)
    cs_hdr = {"Authorization": f"Bearer {_tok(cs_ship)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Missing promise_latest_ship_at triggers 422 / 40003
        r_missing = await ac.post(
            "/api/v1/ops/shop-health-monitor",
            headers=cs_hdr,
            json={
                "monitor_type": "ORDER_OVERDUE",
                "orders": [
                    {
                        "channel_code": "DOUYIN",
                        "platform_order_no": "DY-MISS-001",
                        "sku_code": sku_a.sku_code,
                        "order_qty": 1,
                        "paid_at": (now - timedelta(hours=5)).isoformat(),
                    }
                ],
            },
        )
        assert r_missing.status_code == 422
        assert r_missing.json()["code"] == 40003

        # 2. TC-025 4 buckets: 24H(3h), 48H(6h), 3D(15h) -> NEAR_OVERDUE + CHK-007; 7D(50h) -> NORMAL
        r_mon = await ac.post(
            "/api/v1/ops/shop-health-monitor",
            headers={**cs_hdr, IDEMPOTENCY_HEADER: f"idem-ord-{uuid.uuid4().hex[:10]}"},
            json={
                "monitor_type": "ORDER_OVERDUE",
                "orders": [
                    {
                        "channel_code": "DOUYIN",
                        "platform_order_no": "DY-24H-001",
                        "sku_code": sku_a.sku_code,
                        "order_qty": 1,
                        "paid_at": (now - timedelta(hours=21)).isoformat(),
                        "promise_latest_ship_at": (now + timedelta(hours=3)).isoformat(),
                    },
                    {
                        "channel_code": "TMALL",
                        "platform_order_no": "TM-48H-002",
                        "sku_code": sku_a.sku_code,
                        "order_qty": 2,
                        "paid_at": (now - timedelta(hours=42)).isoformat(),
                        "promise_latest_ship_at": (now + timedelta(hours=6)).isoformat(),
                    },
                    {
                        "channel_code": "WECHAT_VIDEO",
                        "platform_order_no": "WX-3D-003",
                        "sku_code": sku_b.sku_code,
                        "order_qty": 1,
                        "paid_at": (now - timedelta(hours=57)).isoformat(),
                        "promise_latest_ship_at": (now + timedelta(hours=15)).isoformat(),
                    },
                    {
                        "channel_code": "XIAOHONGSHU",
                        "platform_order_no": "XHS-7D-004",
                        "sku_code": sku_b.sku_code,
                        "order_qty": 1,
                        "paid_at": (now - timedelta(hours=118)).isoformat(),
                        "promise_latest_ship_at": (now + timedelta(hours=50)).isoformat(),
                    },
                ],
            },
        )
        assert r_mon.status_code == 200
        mdata = r_mon.json()["data"]
        assert mdata["processed_cnt"] == 4
        assert mdata["alert_triggered_cnt"] == 3  # Only first 3 buckets trigger CHK-007!
        assert len(mdata["chk007_tickets"]) == 3
        buckets = mdata["overdue_buckets"]
        assert buckets["H24"]["near_overdue_cnt"] == 1
        assert buckets["H48"]["near_overdue_cnt"] == 1
        assert buckets["D3"]["near_overdue_cnt"] == 1
        assert buckets["D7"]["normal_cnt"] == 1
        assert buckets["D7"]["near_overdue_cnt"] == 0

        # Confirm snap_a synced overdue_order_buckets_json
        await rolled_back_session.refresh(snap_a)
        assert snap_a.overdue_order_buckets_json["H24"] == 1
        assert snap_a.overdue_order_buckets_json["H48"] == 1

        # 3. GET /api/v1/ops/pending-orders list & URGE_FEEDBACK + 40901 optimistic lock
        r_list = await ac.get(
            "/api/v1/ops/pending-orders",
            params={"sla_bucket": "24H"},
            headers=cs_hdr,
        )
        assert r_list.status_code == 200
        ord_24 = r_list.json()["data"]["records"][0]
        assert ord_24["platform_order_no"] == "DY-24H-001"
        ord_id = ord_24["order_id"]
        ord_ver = ord_24["version"]

        r_fb = await ac.post(
            "/api/v1/ops/shop-health-monitor",
            headers={**cs_hdr, IDEMPOTENCY_HEADER: f"idem-fb1-{uuid.uuid4().hex[:10]}"},
            json={
                "monitor_type": "URGE_FEEDBACK",
                "feedback_items": [
                    {
                        "order_id": ord_id,
                        "urge_status": "URGED_SHIPPED",
                        "tracking_no_feedback": "SF168899001122",
                        "version": ord_ver,
                    }
                ],
            },
        )
        assert r_fb.status_code == 200
        assert r_fb.json()["data"]["orders"][0]["urge_status"] == "URGED_SHIPPED"
        assert r_fb.json()["data"]["overdue_buckets"]["H24"]["urged_shipped_cnt"] == 1

        # Stale version triggers 409 / 40901
        r_stale = await ac.post(
            "/api/v1/ops/shop-health-monitor",
            headers={**cs_hdr, IDEMPOTENCY_HEADER: f"idem-fb2-{uuid.uuid4().hex[:10]}"},
            json={
                "monitor_type": "URGE_FEEDBACK",
                "feedback_items": [
                    {
                        "order_id": ord_id,
                        "urge_status": "REPORTED_DELAY",
                        "tracking_no_feedback": "已与买家报备延期",
                        "version": ord_ver,
                    }
                ],
            },
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901

        # 4. Pending orders Excel import (missing promise_latest_ship_at -> 40003 + ExcelRowError)
        bad_ord_xlsx = _build_xlsx(
            ["channel_code", "platform_order_no", "sku_code", "order_qty", "paid_at", "promise_latest_ship_at"],
            [["DOUYIN", "DY-XLS-BAD", sku_a.sku_code, 1, (now - timedelta(hours=2)).isoformat(), ""]],
        )
        xlsx_mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        r_bad_xls = await ac.post(
            "/api/v1/ops/pending-orders/import",
            headers=cs_hdr,
            files={"file": ("orders_bad.xlsx", bad_ord_xlsx, xlsx_mime)},
        )
        assert r_bad_xls.status_code == 422
        assert r_bad_xls.json()["code"] == 40003
        assert r_bad_xls.json()["data"]["errors"][0]["column_name"] == "promise_latest_ship_at"

        good_ord_xlsx = _build_xlsx(
            ["channel_code", "platform_order_no", "sku_code", "order_qty", "paid_at", "promise_latest_ship_at"],
            [[
                "TMALL",
                "TM-XLS-OK1",
                sku_b.sku_code,
                1,
                (now - timedelta(hours=22)).isoformat(),
                (now + timedelta(hours=2)).isoformat(),
            ]],
        )
        r_ok_xls = await ac.post(
            "/api/v1/ops/pending-orders/import",
            headers=cs_hdr,
            files={"file": ("orders_ok.xlsx", good_ord_xlsx, xlsx_mime)},
        )
        assert r_ok_xls.status_code == 200
        assert r_ok_xls.json()["data"]["imported_cnt"] == 1
        assert r_ok_xls.json()["data"]["alert_triggered_cnt"] >= 1

    # 5. JOB-005 & JOB-006 coroutine execution under Redis locks
    j5 = await run_inventory_recalc_job(rolled_back_session, redis_client=get_redis())
    assert j5["status"] == "COMPLETED"
    assert j5["updated_sku_cnt"] >= 3

    j6 = await run_order_aging_patrol_job(rolled_back_session, redis_client=get_redis())
    assert j6["status"] == "COMPLETED"
    assert j6["processed_cnt"] >= 5
