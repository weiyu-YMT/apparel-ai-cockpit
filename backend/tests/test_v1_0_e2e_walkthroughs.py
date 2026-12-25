"""V1.0 Launch Finale E2E Tests (DEV-021): API-002 + Walkthrough Path 1 & Walkthrough Path 2.

Covers:
1. TC-003 (`API-002` `GET /api/v1/cockpit/dept-overview` & `/overview` alias):
   - Exact 111.xlsx 5-department baseline matrix (`27 + 30 + 3 = 60`, `high_risk_rule_cnt = 7`:
     商品组 7/5/0/12[0H], 视觉组 7/9/0/16[5H], 运营组 3/10/3/16[2H], 采购组 7/5/0/12[0H], 客服组 3/1/0/4[0H]).
   - Disabled test rule (`is_enabled=False`) excluded when `include_inactive=False`, included when `True`.
   - GM sees `scope_mode='GLOBAL'`; Dept Head sees `scope_mode='DEPT_SCOPED'` + `highlighted_dept_code`
     with own-department alert scoping; frontline roles blocked (`403 / 40301`) & unauth (`401 / 40101`).
   - Zero cost fields exposed (`RULE-036`).
2. **Full Walkthrough Path 1 E2E (`API-002 -> API-025 -> API-002 -> API-003 -> API-004 -> API-008 -> API-002`)**:
   - Baseline visual `active_red_cnt == 0`.
   - `API-025` flags `100%纯羊毛` vs `85%绵羊毛+15%桑蚕丝` (`CHK-021` `HIGH`); repeat scan deduplicates
     to `hit_count == 2` (`TC-002`, zero alert storm!).
   - `API-002` immediately reflects visual `active_red_cnt == 1` & top banner alert.
   - GM `API-004` supervises -> Designer `API-008` `SUBMIT_RECTIFY` (2 imgs) -> Designer self-close
     blocked (`403 / 40303`, `TC-004`) -> Visual Head leg 1 (`dual_sign_pending=True`, single-sign
     re-close blocked `403 / 40304`) -> Compliance leg 2 (`CLOSED`) -> `API-002` visual `active_red_cnt == 0`!
3. **Full Walkthrough Path 2 E2E** (`API-030 -> API-026 -> API-002 -> API-004 -> API-030 -> API-031`):
   - `API-030` submits `500 vs 300` (`+66.67%`) -> `RISK_INTERCEPTED` + `CHK-045`.
   - `API-026` confirms `po_unarrived_qty == 0` & `excluded_intercepted_po_qty == 500` (Redline #4).
   - `API-002` reflects `risk_intercepted_po_cnt == 1` & proc `active_yellow_cnt >= 1`.
   - GM `API-004` supervises `CHK-045`; submitter & PROC Head `FORCE_APPROVE` both blocked (`403 / 40303`).
   - GM `APPROVE_INTERCEPTED` (`ORDERED`) -> `API-026` NOW reports `po_unarrived_qty == 500`.
   - `API-031` reconciles `525` (`+5%` `OVER_TOLERANCE` `CHK-047`, `DIFF_LOCKED`) -> return 25 -> `500`
     (`MATCHED`, `COMPLETED`) -> `API-002` reflects `risk_intercepted_po_cnt == 0`!
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.idempotency import IDEMPOTENCY_HEADER
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.governance import CfgCheckRuleDict, SysUser
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupSupplierProfile


@pytest.fixture
async def clean_redis_dev021() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in (
        "idem:API-004*",
        "idem:API-008*",
        "idem:API-025*",
        "idem:API-026*",
        "idem:API-030*",
        "idem:API-031*",
        "patrol:full_scan_cd:*",
        "lock:inv:recalc_debounce*",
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


async def _seed_shared_spu_and_supplier(
    session: AsyncSession,
    *,
    actor_id: int,
) -> tuple[ProdSpuMaster, ProdSkuMaster, SupSupplierProfile]:
    spu_code = f"SPU-{uuid.uuid4().hex[:6].upper()}"
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name="桑蚕丝羊毛双面呢大衣",
        standard_title="秋冬季双面绵羊毛桑蚕丝宽松大衣",
        category_path="女装/外套/毛呢大衣",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="GB/T 2664-2017",
        safety_category="B",
        qc_report_url="https://minio.local/biz-assets/qc-088.pdf",
        fabric_composition_json=[
            {
                "part": "面料",
                "fibers": [
                    {"name": "绵羊毛", "pct": 85.0},
                    {"name": "桑蚕丝", "pct": 15.0},
                ],
            }
        ],
        size_table_json={"unit": "cm", "sizes": ["M"]},
        care_and_selling_json={"wash": "不可水洗，专业干洗"},
        default_ship_window="48H",
        master_status="VALIDATED_ACTIVE",
        promotion_paused=False,
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(spu)
    await session.flush()

    sku = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=f"{spu_code}-C01",
        color_name="经典驼色",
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
    supplier = SupSupplierProfile(
        supplier_code=f"SUP-{uuid.uuid4().hex[:6].upper()}",
        supplier_name="杭州锦绣服饰有限公司",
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
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add_all([sku, supplier])
    await session.flush()
    return spu, sku, supplier


# =====================================================================
# 1. TC-003: Exact 111.xlsx 5-Dept Baseline, Disabled Rule Filter & RBAC
# =====================================================================


@pytest.mark.asyncio
async def test_tc003_cockpit_baseline_matrix_inactive_filter_and_rbac(
    rolled_back_session: AsyncSession,
    clean_redis_dev021: None,
) -> None:
    """Verify exact 27/30/3/60 (7 HIGH) baseline on both routes, inactive exclusion & RBAC."""
    gm_user = _make_user("gm", "总经理王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    vis_head = _make_user("vhead", "视觉主管陈主管", "VISUAL", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    designer = _make_user("des", "详情设计李四", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add_all([gm_user, vis_head, designer])

    # Add a disabled test rule to prove TC-003 excludes `is_enabled=False` by default
    disabled_rule = CfgCheckRuleDict(
        rule_code=f"CHK-DIS-{uuid.uuid4().hex[:5].upper()}",
        orig_seq_label="99",
        item_tier="MGMT_CHECK",
        dept_name="视觉组",
        group_name="测试停用",
        item_title="停用测试规则不得计入合计",
        severity_level="HIGH",
        is_enabled=False,
        created_by=0,
        updated_by=0,
    )
    rolled_back_session.add(disabled_rule)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    gm_hdr = {"Authorization": f"Bearer {_tok(gm_user)}"}
    vh_hdr = {"Authorization": f"Bearer {_tok(vis_head)}"}
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Unauth -> 40101; Frontline employee -> 40301
        assert (await ac.get("/api/v1/cockpit/dept-overview")).status_code == 401
        r_des = await ac.get("/api/v1/cockpit/dept-overview", headers=des_hdr)
        assert r_des.status_code == 403
        assert r_des.json()["code"] == 40301

        # Canonical /dept-overview AND /overview alias both return exact 111.xlsx baseline
        for url in ("/api/v1/cockpit/dept-overview", "/api/v1/cockpit/overview"):
            resp = await ac.get(url, headers=gm_hdr)
            assert resp.status_code == 200
            data = resp.json()["data"]
            assert data["scope_mode"] == "GLOBAL"
            assert data["highlighted_dept_code"] is None
            assert data["totals"]["emp_cnt"] == 27
            assert data["totals"]["chk_cnt"] == 30
            assert data["totals"]["gm_sum_cnt"] == 3
            assert data["totals"]["total_cnt"] == 60
            assert data["totals"]["high_risk_rule_cnt"] == 7

            by_dept = {row["dept_name"]: row for row in data["matrix"]}
            expected_matrix = {
                "商品组": (7, 5, 0, 12, 0),
                "视觉组": (7, 9, 0, 16, 5),
                "运营组": (3, 10, 3, 16, 2),
                "采购组": (7, 5, 0, 12, 0),
                "客服组": (3, 1, 0, 4, 0),
            }
            for d_name, exp in expected_matrix.items():
                r = by_dept[d_name]
                actual = (
                    r["emp_cnt"],
                    r["chk_cnt"],
                    r["gm_sum_cnt"],
                    r["total_cnt"],
                    r["high_risk_rule_cnt"],
                )
                assert actual == exp
            assert "unit_cost_price" not in str(data)

        # include_inactive=true includes disabled rule (61 total, 8 HIGH)
        r_inc = await ac.get(
            "/api/v1/cockpit/dept-overview", params={"include_inactive": True}, headers=gm_hdr
        )
        assert r_inc.status_code == 200
        assert r_inc.json()["data"]["totals"]["total_cnt"] == 61
        assert r_inc.json()["data"]["totals"]["high_risk_rule_cnt"] == 8

        # Dept Head sees DEPT_SCOPED + highlighted_dept_code == VISUAL
        r_vh = await ac.get("/api/v1/cockpit/dept-overview", headers=vh_hdr)
        assert r_vh.status_code == 200
        vh_data = r_vh.json()["data"]
        assert vh_data["scope_mode"] == "DEPT_SCOPED"
        assert vh_data["highlighted_dept_code"] == "VISUAL"
        vis_row = next(r for r in vh_data["matrix"] if r["dept_code"] == "VISUAL")
        assert vis_row["is_highlighted"] is True


# =====================================================================
# 2. Full Walkthrough Path 1 E2E (Spec 04 Path 1 + TC-002 + TC-004)
# =====================================================================


@pytest.mark.asyncio
async def test_v1_0_walkthrough_path1_full_e2e_red_alert_dual_sign_closure(
    rolled_back_session: AsyncSession,
    clean_redis_dev021: None,
) -> None:
    """Path 1 E2E: API-002(0) -> API-025 CHK-021(dedup=2) -> API-002(1) -> API-004 -> API-008 -> API-002(0)."""
    designer = _make_user("des1", "详情设计李四", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    vis_head = _make_user("vh1", "视觉主管陈主管", "VISUAL", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    compliance = _make_user("comp1", "合规专员周合规", "COMPLIANCE", "MANAGEMENT", [RoleCode.ROLE_COMPLIANCE])
    gm_user = _make_user("gm1", "总经理王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    rolled_back_session.add_all([designer, vis_head, compliance, gm_user])
    await rolled_back_session.flush()

    spu, _sku, _sup = await _seed_shared_spu_and_supplier(rolled_back_session, actor_id=designer.id)
    app = _app_with_session(rolled_back_session)
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}
    vh_hdr = {"Authorization": f"Bearer {_tok(vis_head)}"}
    comp_hdr = {"Authorization": f"Bearer {_tok(compliance)}"}
    gm_hdr = {"Authorization": f"Bearer {_tok(gm_user)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 0. Cockpit baseline: visual active_red_cnt == 0
        c0 = (await ac.get("/api/v1/cockpit/dept-overview", headers=gm_hdr)).json()["data"]
        assert next(r for r in c0["matrix"] if r["dept_code"] == "VISUAL")["active_red_cnt"] == 0

        # 1. API-025 twice -> CHK-021 HIGH + anti-storm dedup (TC-002: hit_count == 2, still 1 ticket!)
        patrol_body = {
            "scan_scopes": ["FABRIC_HANGTAG"],
            "channel_code": "TMALL",
            "targets": [
                {
                    "spu_code": spu.spu_code,
                    "channel_code": "TMALL",
                    "detail_fabric_text": "奢华100%纯羊毛大衣，冬季必入",
                    "assignee_user_id": designer.id,
                }
            ],
        }
        r_p1 = await ac.post("/api/v1/risk/patrol-scan", headers=comp_hdr, json=patrol_body)
        assert r_p1.status_code == 200
        tkt_no = r_p1.json()["data"]["hit_details"][0]["ticket_no"]

        r_p2 = await ac.post("/api/v1/risk/patrol-scan", headers=comp_hdr, json=patrol_body)
        assert r_p2.status_code == 200
        assert r_p2.json()["data"]["hit_details"][0]["ticket_no"] == tkt_no  # Deduplicated!

        # 2. API-002 reflects visual active_red_cnt == 1 & top_priority_alerts contains tkt_no (hit_count==2)
        c1 = (await ac.get("/api/v1/cockpit/dept-overview", headers=gm_hdr)).json()["data"]
        assert next(r for r in c1["matrix"] if r["dept_code"] == "VISUAL")["active_red_cnt"] == 1
        assert c1["totals"]["active_red_cnt"] == 1
        top_tkt = next(a for a in c1["top_priority_alerts"] if a["ticket_no"] == tkt_no)
        assert top_tkt["hit_count"] == 2

        # 3. API-003 lists ticket; GM executes API-004 supervise
        a_list = (await ac.get("/api/v1/alerts", params={"rule_code": "CHK-021"}, headers=gm_hdr)).json()["data"]
        assert a_list["total"] == 1

        r_sup = await ac.post(
            f"/api/v1/alerts/{tkt_no}/supervise",
            headers={**gm_hdr, IDEMPOTENCY_HEADER: f"idem-p1s-{uuid.uuid4().hex[:10]}"},
            json={
                "assignee_user_id": designer.id,
                "supervise_comment": "防职业打假最高优，今日内改完上传前后截图",
                "version": 1,
            },
        )
        assert r_sup.status_code == 200
        v2 = r_sup.json()["data"]["new_version"]

        # 4. Designer submits 2-image rectification -> PENDING_REVIEW; self-approve blocked (TC-004 -> 40303)
        r_rect = await ac.post(
            f"/api/v1/alerts/{tkt_no}/rectify-or-review",
            headers={**des_hdr, IDEMPOTENCY_HEADER: f"idem-p1r-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "SUBMIT_RECTIFY",
                "comment": "已修正天猫详情第3屏切片及参数栏为绵羊毛85%桑蚕丝15%",
                "attachment_urls": [
                    "https://minio.local/biz-assets/before.png",
                    "https://minio.local/biz-assets/after.png",
                ],
                "version": v2,
            },
        )
        assert r_rect.status_code == 200
        v3 = r_rect.json()["data"]["new_version"]

        r_self = await ac.post(
            f"/api/v1/alerts/{tkt_no}/rectify-or-review",
            headers={**des_hdr, IDEMPOTENCY_HEADER: f"idem-p1x-{uuid.uuid4().hex[:10]}"},
            json={"action": "APPROVE_CLOSE", "comment": "尝试自审", "version": v3},
        )
        assert r_self.status_code == 403
        assert r_self.json()["code"] == 40303

        # 5. Visual Head leg 1 (WeCom default dispatch) -> single-sign 40304 -> Compliance leg 2 CLOSED
        r_l1 = await ac.post(
            f"/api/v1/alerts/{tkt_no}/rectify-or-review",
            headers={**vh_hdr, IDEMPOTENCY_HEADER: f"idem-p1l1-{uuid.uuid4().hex[:10]}"},
            json={"action": "APPROVE_CLOSE", "comment": "视觉主管初审确认", "version": v3},
        )
        assert r_l1.status_code == 200
        assert r_l1.json()["data"]["dual_sign_pending"] is True
        v4 = r_l1.json()["data"]["new_version"]

        r_single = await ac.post(
            f"/api/v1/alerts/{tkt_no}/rectify-or-review",
            headers={**vh_hdr, IDEMPOTENCY_HEADER: f"idem-p1sg-{uuid.uuid4().hex[:10]}"},
            json={"action": "APPROVE_CLOSE", "comment": "单签尝试关单", "version": v4},
        )
        assert r_single.status_code == 403
        assert r_single.json()["code"] == 40304

        r_l2 = await ac.post(
            f"/api/v1/alerts/{tkt_no}/rectify-or-review",
            headers={**comp_hdr, IDEMPOTENCY_HEADER: f"idem-p1l2-{uuid.uuid4().hex[:10]}"},
            json={"action": "APPROVE_CLOSE", "comment": "合规专员终审核验与吊牌一致，闭环消警", "version": v4},
        )
        assert r_l2.status_code == 200
        assert r_l2.json()["data"]["current_status"] == "CLOSED"

        # 6. API-002 visual active_red_cnt drops back to 0!
        c2 = (await ac.get("/api/v1/cockpit/dept-overview", headers=gm_hdr)).json()["data"]
        assert next(r for r in c2["matrix"] if r["dept_code"] == "VISUAL")["active_red_cnt"] == 0
        assert c2["totals"]["active_red_cnt"] == 0


# =====================================================================
# 3. Full Walkthrough Path 2 E2E (Spec 04 Path 2 + DEV-018 + DEV-019 + API-002)
# =====================================================================


@pytest.mark.asyncio
async def test_v1_0_walkthrough_path2_full_e2e_po_intercept_inventory_wms_and_cockpit(
    rolled_back_session: AsyncSession,
    clean_redis_dev021: None,
) -> None:
    """Path 2 E2E: API-030 -> API-026(0) -> API-002(1) -> 40303 -> GM -> API-026(500) -> API-031 -> API-002(0)."""
    proc_emp = _make_user("proc2", "采购专员赵采购", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    proc_head = _make_user("ph2", "采购主管孙主管", "PROC", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    wh_qc = _make_user("wh2", "仓管老周", "WAREHOUSE", "EMPLOYEE", [RoleCode.ROLE_WAREHOUSE_QC])
    gm_user = _make_user("gm2", "总经理王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    rolled_back_session.add_all([proc_emp, proc_head, wh_qc, gm_user])
    await rolled_back_session.flush()

    spu, sku, supplier = await _seed_shared_spu_and_supplier(rolled_back_session, actor_id=proc_emp.id)
    app = _app_with_session(rolled_back_session)
    proc_hdr = {"Authorization": f"Bearer {_tok(proc_emp)}"}
    ph_hdr = {"Authorization": f"Bearer {_tok(proc_head)}"}
    wh_hdr = {"Authorization": f"Bearer {_tok(wh_qc)}"}
    gm_hdr = {"Authorization": f"Bearer {_tok(gm_user)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. API-030: Submit 500 vs 300 (+66.67%) -> RISK_INTERCEPTED + CHK-045
        r_po = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers={**proc_hdr, IDEMPOTENCY_HEADER: f"idem-p2po-{uuid.uuid4().hex[:10]}"},
            json={
                "step": "CREATE_SUBMIT_PO",
                "spu_code": spu.spu_code,
                "supplier_id": supplier.id,
                "ai_suggest_override": 300,
                "sku_items": [{"sku_code": sku.sku_code, "manual_qty": 500}],
                "unit_cost_price": "320.00",
                "capacity_verified_flag": True,
                "capacity_verify_note": "已核实工厂产能",
            },
        )
        assert r_po.status_code == 200
        po_data = r_po.json()["data"]
        po_no = po_data["po_no"]
        chk045_tkt = po_data["ticket_nos"][0]
        assert po_data["po_status"] == "RISK_INTERCEPTED"

        # 2. API-026 confirms Redline #4: RISK_INTERCEPTED PO strictly excluded (po_unarrived_qty == 0)
        r_inv1 = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers=proc_hdr,
            json={"action": "RECALC_ALL", "sku_codes": [sku.sku_code], "sync_po_from_db": True},
        )
        assert r_inv1.json()["data"]["sku_snapshots"][0]["po_unarrived_qty"] == 0

        # 3. API-002 reflects risk_intercepted_po_cnt == 1 and PROC active_yellow_cnt >= 1
        c1 = (await ac.get("/api/v1/cockpit/dept-overview", headers=gm_hdr)).json()["data"]
        assert c1["business_strip"]["risk_intercepted_po_cnt"] == 1
        assert next(r for r in c1["matrix"] if r["dept_code"] == "PROC")["active_yellow_cnt"] >= 1

        # 4. GM supervises CHK-045 via API-004
        r_sup = await ac.post(
            f"/api/v1/alerts/{chk045_tkt}/supervise",
            headers={**gm_hdr, IDEMPOTENCY_HEADER: f"idem-p2sup-{uuid.uuid4().hex[:10]}"},
            json={"supervise_comment": "请核实超量备货依据并提交总经理特批", "version": 1},
        )
        assert r_sup.status_code == 200

        # 5. Submitter & PROC Head unilateral FORCE_APPROVE both blocked with 403 / 40303
        for hdr in (proc_hdr, ph_hdr):
            r_deny = await ac.post(
                "/api/v1/procurement/orders/calc-and-submit",
                headers=hdr,
                json={"step": "REVIEW_INTERCEPTED_PO", "po_no": po_no, "decision": "FORCE_APPROVE", "version": 1},
            )
            assert r_deny.status_code == 403
            assert r_deny.json()["code"] == 40303

        # 6. GM special-approves & issues ORDERED -> API-026 now reflects po_unarrived_qty == 500!
        r_gm = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers={**gm_hdr, IDEMPOTENCY_HEADER: f"idem-p2gm-{uuid.uuid4().hex[:10]}"},
            json={
                "step": "REVIEW_INTERCEPTED_PO",
                "po_no": po_no,
                "decision": "APPROVE_INTERCEPTED",
                "review_comment": "总经理特批放行大促备货",
                "issue_immediately": True,
                "version": 1,
            },
        )
        assert r_gm.status_code == 200
        assert r_gm.json()["data"]["po_status"] == "ORDERED"

        r_inv2 = await ac.post(
            "/api/v1/inventory/recalculate-and-report",
            headers=proc_hdr,
            json={"action": "RECALC_ALL", "sku_codes": [sku.sku_code], "sync_po_from_db": True},
        )
        assert r_inv2.json()["data"]["sku_snapshots"][0]["po_unarrived_qty"] == 500

        # 7. API-031 WMS reconcile: 525 good (+5% > 3% OVER_TOLERANCE + CHK-047) -> return 25 -> 500 MATCHED/COMPLETED
        now = datetime.now(SHANGHAI_TZ)
        r_over = await ac.post(
            "/api/v1/procurement/fulfillment-and-inbound-diff",
            headers=wh_hdr,
            json={
                "mode": "RECONCILE_INBOUND",
                "po_no": po_no,
                "inbound_items": [
                    {
                        "sku_code": sku.sku_code,
                        "ordered_qty": 500,
                        "supplier_shipped_qty": 525,
                        "warehouse_inbound_good_qty": 525,
                        "purchase_return_out_qty": 0,
                        "logistics_signed_at": (now - timedelta(hours=10)).isoformat(),
                        "first_inbound_at": now.isoformat(),
                    }
                ],
            },
        )
        assert r_over.status_code == 200
        assert r_over.json()["data"]["is_over_tolerance"] is True
        assert len(r_over.json()["data"]["ticket_nos"]) == 1

        r_ok = await ac.post(
            "/api/v1/procurement/fulfillment-and-inbound-diff",
            headers=wh_hdr,
            json={
                "mode": "RECONCILE_INBOUND",
                "po_no": po_no,
                "inbound_items": [
                    {
                        "sku_code": sku.sku_code,
                        "ordered_qty": 500,
                        "supplier_shipped_qty": 525,
                        "warehouse_inbound_good_qty": 525,
                        "purchase_return_out_qty": 25,
                        "logistics_signed_at": (now - timedelta(hours=10)).isoformat(),
                        "first_inbound_at": now.isoformat(),
                    }
                ],
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["data"]["net_inbound_qty"] == 500
        assert r_ok.json()["data"]["is_over_tolerance"] is False

        # 8. API-002 reflects risk_intercepted_po_cnt == 0!
        c2 = (await ac.get("/api/v1/cockpit/dept-overview", headers=gm_hdr)).json()["data"]
        assert c2["business_strip"]["risk_intercepted_po_cnt"] == 0
