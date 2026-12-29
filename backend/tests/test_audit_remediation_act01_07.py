"""Comprehensive regression test suite for independent audit remediation (ACT-01 ~ ACT-07).

Covers every reproducer from `independent_acceptance_audit_report.md`:
- P0-01 (ACT-01): CHK-044 free-text cost leak & RULE-036 21st key (`supplier_default_coop_mode`)
- P0-02 (ACT-02): Official idempotent `app.cli.bootstrap_users` (`prod-admin` & `demo-sandbox`)
- P1-01 (ACT-03): Buyer PII regex bypass (`+86`/`(0571)`/`vx:`/`+V:`) pre-persistence PG16 check
- P1-02 (ACT-04A): Light-grey + 36.25% ivory + 4.06% navy collar washout -> MANUAL_DESIGNER
- P1-03 (ACT-04B): Listing gates (`API-020/021/022`) block `REJECTED_RED_ALERT`/`UNAUDITED`/SSIM break
- P1-04 (ACT-05A): 3 sequential `asyncio.run()` Celery cross-loop calls with 0 `Event loop is closed`
- P1-05 (ACT-05B): `JOB-008` (`CHK-009/010`) & Monday `JOB-011` (`CHK-005`) scheduled patrols
- P1-06 (ACT-06): Strict `@idempotent(..., required=True)` across all write routes (`422 / 40001`)
- P1-07: Editable package import (`import app` from repo root)
- P2-01: `ROLE_GM` access to `GET /api/v1/samples` (`200 OK`)
- P2-02: `GET /api/v1/healthz` returns `expected_table_count == 23`
- P2-05: Production `Settings` rejects non-empty `DATABASE_ADMIN_URL`
"""

from __future__ import annotations

import asyncio
import io
import json
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.color_fidelity_engine import measure_color_fidelity_sync
from app.ai_engine.white_bg_pipeline import run_white_bg_pipeline_sync
from app.cli.bootstrap_users import (
    DEMO_SANDBOX_ACCOUNTS,
    bootstrap_demo_sandbox,
    bootstrap_prod_admin,
)
from app.core.config import Settings, get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.desensitize import (
    COST_SENSITIVE_KEYS,
    SimpleUserContext,
    mask_phone_numbers,
    strip_sensitive_fields,
)
from app.core.logging import SHANGHAI_TZ
from app.core.pii_masking import contains_raw_pii, mask_pii_text
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.channel import (
    OpsChannelInventorySnap,
    OpsReviewCompetitorInsight,
)
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.procurement import ProcPurchaseOrder
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupSupplierProfile
from app.models.visual import VisAssetPackage
from app.services.cs_service import invalidate_cs_spu_card_cache
from app.tasks.ops_progress_tasks import (
    MONDAY_BENCHMARK_CHK005_LOCK_NAME,
    run_monday_competitor_benchmark_chk005_job,
)
from app.tasks.risk_patrol_tasks import (
    DAILY_COMPLIANCE_PATROL_LOCK_NAME,
    run_daily_compliance_patrol_job,
)
from tests._http_helpers import make_idempotent_async_client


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


@pytest.fixture
async def clean_audit_redis() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys = [
        RedisKeys.job_lock_key(DAILY_COMPLIANCE_PATROL_LOCK_NAME),
        RedisKeys.job_lock_key(MONDAY_BENCHMARK_CHK005_LOCK_NAME),
    ]
    for pat in (
        "idem:API-*",
        "cfg:rules:*",
        "cs:spu_card:SPU-LOOP-*",
        "patrol:full_scan_cd:*",
        "audit:loop_test:*",
    ):
        keys.extend([k async for k in client.scan_iter(match=pat)])
    if keys:
        await client.delete(*keys)
    await close_redis()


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
        managed_channels_json=["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"],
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


# =====================================================================
# P0-01 / ACT-01: CHK-044 Free-Text Cost Leak & RULE-036 21st Key
# =====================================================================


@pytest.mark.unit
def test_p0_01_rule036_21_keys_include_supplier_default_coop_mode() -> None:
    """RULE-036 COST_SENSITIVE_KEYS contains exactly 21 keys including supplier_default_coop_mode."""
    assert len(COST_SENSITIVE_KEYS) == 21
    assert "supplier_default_coop_mode" in COST_SENSITIVE_KEYS
    payload = {
        "po_no": "PO-1",
        "supplier_default_coop_mode": "月结30天",
        "price_reasons": ["含税单价360.00元"],
        "unit_cost_price": "360.00",
    }
    comp_ctx = SimpleUserContext(user_id=9, dept_code="COMPLIANCE", roles=("ROLE_COMPLIANCE",))
    stripped = strip_sensitive_fields(payload, comp_ctx)
    assert stripped == {"po_no": "PO-1"}


@pytest.mark.integration
@pytest.mark.asyncio
async def test_p0_01_chk044_zero_cost_leak_for_compliance_and_sys_admin(
    rolled_back_session: AsyncSession,
    clean_audit_redis: None,
) -> None:
    """ROLE_COMPLIANCE and ROLE_SYS_ADMIN see ZERO cost figures on live & legacy CHK-044 alerts."""
    gm = _make_user("gm", "林总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    proc_spec = _make_user("proc", "吴采购", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    compliance = _make_user("comp", "沈合规", "COMPLIANCE", "MANAGEMENT", [RoleCode.ROLE_COMPLIANCE])
    sys_admin = _make_user("admin", "陆管", "IT", "ADMIN", [RoleCode.ROLE_SYS_ADMIN])
    rolled_back_session.add_all([gm, proc_spec, compliance, sys_admin])
    await rolled_back_session.flush()

    suf = uuid.uuid4().hex[:6].upper()
    sup = SupSupplierProfile(
        supplier_code=f"SUP-A01-{suf}",
        supplier_name="杭州测价服饰厂",
        supplier_type="EXISTING",
        weekly_capacity_qty=1000,
        standard_lead_days=7,
        settlement_terms_json={"mode": "月结30天"},
        completeness_rate=100,
        profile_status="ACTIVE",
        created_by=proc_spec.id,
        updated_by=proc_spec.id,
    )
    rolled_back_session.add(sup)
    await rolled_back_session.flush()

    spu = ProdSpuMaster(
        spu_code=f"SPU-A01-{suf}",
        spu_name="比价测试羊绒衫",
        standard_title="比价测试羊绒衫",
        category_path="女装/针织衫/羊绒衫",
        primary_supplier_id=sup.id,
        master_status="VALIDATED_ACTIVE",
        created_by=proc_spec.id,
        updated_by=proc_spec.id,
    )
    rolled_back_session.add(spu)
    await rolled_back_session.flush()

    sku = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu.spu_code,
        skc_color_code=f"SKC-{suf}",
        color_name="米白",
        size_code="M",
        sku_code=f"SKU-A01-{suf}-M",
        tag_orig_price=Decimal("1299.00"),
        daily_sell_price=Decimal("899.00"),
        promo_floor_price=Decimal("799.00"),
        unit_cost_price=Decimal("320.00"),
        created_by=proc_spec.id,
        updated_by=proc_spec.id,
    )
    rolled_back_session.add(sku)
    await rolled_back_session.flush()

    # Seed historical PO at 320.00 so submitting 360.00 (+12.50%) triggers CHK-044
    hist_po = ProcPurchaseOrder(
        po_no=f"PO-HIST-{suf}",
        order_type="FIRST_ORDER",
        spu_id=spu.id,
        spu_code=spu.spu_code,
        supplier_id=sup.id,
        ai_total_suggest_qty=100,
        manual_total_order_qty=100,
        unit_cost_price=Decimal("320.00"),
        total_order_amount=Decimal("32000.00"),
        promised_delivery_date=date.today() + timedelta(days=7),
        latest_eta_date=date.today() + timedelta(days=9),
        po_status="COMPLETED",
        created_by=proc_spec.id,
        updated_by=proc_spec.id,
    )
    rolled_back_session.add(hist_po)

    # Also seed a LEGACY dirty CHK-044 ticket with raw cost text & `reasons` key for defense-in-depth check
    legacy_tkt_no = f"TKT-LEG44-{suf}"
    rolled_back_session.add(
        GovAlertTicket(
            ticket_no=legacy_tkt_no,
            rule_code="CHK-044",
            dept_name="采购组",
            severity_level="MEDIUM",
            target_entity_type="PO",
            target_entity_key=f"PO-LEG-{suf}",
            error_summary="历史脏工单：本次含税单价(360.00元)高于历史最近采购价(¥320.00) +12.50%",
            ai_evidence_snapshot_json={
                "po_no": f"PO-LEG-{suf}",
                "reasons": ["本次含税单价(360.00元)高于历史(320.00元)"],
                "supplier_default_coop_mode": "月结30天",
            },
            assignee_user_id=proc_spec.id,
            notify_roles_snapshot="采购主管+总经理",
            sla_deadline=datetime.now(SHANGHAI_TZ) + timedelta(hours=24),
            ticket_status="DISPATCHED",
            created_by=proc_spec.id,
            updated_by=proc_spec.id,
        )
    )
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    async with make_idempotent_async_client(app) as ac:
        r_po = await ac.post(
            "/api/v1/procurement/orders/calc-and-submit",
            headers={"Authorization": f"Bearer {_tok(proc_spec)}"},
            json={
                "step": "CREATE_SUBMIT_PO",
                "order_type": "REORDER_CHASE",
                "spu_code": spu.spu_code,
                "supplier_id": sup.id,
                "unit_cost_price": "360.00",
                "coop_mode_snapshot": "月结30天",
                "capacity_verified_flag": True,
                "capacity_verify_note": "已电话核实本周产能",
                "promised_delivery_date": (date.today() + timedelta(days=7)).isoformat(),
                "three_factors": {
                    "avg_daily_sales": "10.00",
                    "lead_days": 7,
                    "safety_stock_days": 5,
                    "curr_sellable_qty": 20,
                },
                "sku_items": [
                    {
                        "sku_code": sku.sku_code,
                        "ai_suggest_qty": 100,
                        "manual_qty": 100,
                        "hist_size_ratio": "100.00",
                    }
                ],
            },
        )
        assert r_po.status_code == 200, r_po.text
        po_data = r_po.json()["data"]
        assert po_data["ticket_nos"], "Expected CHK-044 alert ticket"

        # Verify persisted fresh CHK-044 ticket stores sanitized summary & `price_reasons` (not `reasons`)
        fresh_tkt = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(
                    GovAlertTicket.ticket_no.in_(po_data["ticket_nos"]),
                    GovAlertTicket.rule_code == "CHK-044",
                )
            )
        ).scalar_one()
        assert "360.00" not in fresh_tkt.error_summary
        assert "320.00" not in fresh_tkt.error_summary
        assert "price_reasons" in fresh_tkt.ai_evidence_snapshot_json
        assert "reasons" not in fresh_tkt.ai_evidence_snapshot_json

        # Unauthorized roles:
        # - ROLE_COMPLIANCE has global alert visibility & can_view_cost=False -> 200 OK with ZERO cost figures!
        # - Pure ROLE_SYS_ADMIN lacks cockpit:alerts:read -> 403/40301 with ZERO cost figures!
        r_comp_list = await ac.get(
            "/api/v1/alerts",
            params={"rule_code": "CHK-044", "page_size": 50},
            headers={"Authorization": f"Bearer {_tok(compliance)}"},
        )
        assert r_comp_list.status_code == 200, r_comp_list.text
        for leak in ("360.00", "320.00", '"reasons"', '"price_reasons"', '"supplier_default_coop_mode"'):
            assert leak not in r_comp_list.text, f"Cost leak ({leak}) to compliance: {r_comp_list.text}"

        r_comp_det = await ac.get(
            f"/api/v1/alerts/{legacy_tkt_no}",
            headers={"Authorization": f"Bearer {_tok(compliance)}"},
        )
        assert r_comp_det.status_code == 200, r_comp_det.text
        for leak in ("360.00", "320.00", '"reasons"', '"price_reasons"', '"supplier_default_coop_mode"'):
            assert leak not in r_comp_det.text

        r_adm_list = await ac.get(
            "/api/v1/alerts",
            params={"rule_code": "CHK-044", "page_size": 50},
            headers={"Authorization": f"Bearer {_tok(sys_admin)}"},
        )
        assert r_adm_list.status_code == 403
        assert r_adm_list.json()["code"] == 40301
        assert "360.00" not in r_adm_list.text and "320.00" not in r_adm_list.text

        # Authorized GM still sees full price_reasons on fresh CHK-044 ticket
        r_gm = await ac.get(
            f"/api/v1/alerts/{fresh_tkt.ticket_no}",
            headers={"Authorization": f"Bearer {_tok(gm)}"},
        )
        assert r_gm.status_code == 200
        assert "price_reasons" in r_gm.json()["data"]["ai_evidence_snapshot_json"]


# =====================================================================
# P0-02 / ACT-02: Official Idempotent User Bootstrap CLI
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_p0_02_bootstrap_prod_admin_and_demo_sandbox_cli(
    rolled_back_session: AsyncSession,
) -> None:
    """prod-admin enforces strong password + audit; demo-sandbox blocks prod & creates 13 roles."""
    # 1. Weak prod passwords rejected
    with pytest.raises(ValueError, match="12"):
        await bootstrap_prod_admin(
            rolled_back_session,
            username="gm_weak",
            password="Short@1",
            commit=False,
        )
    with pytest.raises(ValueError, match="特殊符号"):
        await bootstrap_prod_admin(
            rolled_back_session,
            username="gm_nosym",
            password="LongPassword1234",
            commit=False,
        )

    # 2. Strong prod-admin bootstrap succeeds & is idempotent + login works
    admin_uname = f"prod_gm_{uuid.uuid4().hex[:6]}"
    strong_pw = "Prod#Adm1n!2026X"
    res1 = await bootstrap_prod_admin(
        rolled_back_session,
        username=admin_uname,
        password=strong_pw,
        real_name="生产初始林总",
        commit=False,
    )
    assert res1["result"] == "created"
    assert set(res1["roles"]) == {"ROLE_GM", "ROLE_SYS_ADMIN"}

    res2 = await bootstrap_prod_admin(
        rolled_back_session,
        username=admin_uname,
        password=strong_pw,
        real_name="生产初始林总",
        commit=False,
    )
    assert res2["user_id"] == res1["user_id"]

    # Audit log written with zero plaintext password
    audit_row = (
        await rolled_back_session.execute(
            select(GovAuditLog).where(GovAuditLog.id == res1["audit_log_id"])
        )
    ).scalar_one()
    assert audit_row.action_code == "BOOTSTRAP_PROD_ADMIN"
    assert strong_pw not in json.dumps(audit_row.after_snapshot_json, ensure_ascii=False)

    # Live /auth/login works with bootstrapped prod-admin account
    app = _app_with_session(rolled_back_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r_login = await ac.post(
            "/api/v1/auth/login",
            json={"username": admin_uname, "password": strong_pw},
        )
        assert r_login.status_code == 200, r_login.text
        assert "ROLE_GM" in r_login.json()["data"]["user"]["roles"]

    # 3. demo-sandbox hard-blocked in production
    prod_settings = Settings(
        APP_ENV="production",
        JWT_SECRET_KEY="p" * 40,
        DATABASE_ADMIN_URL="",
    )
    with pytest.raises(RuntimeError, match="production"):
        await bootstrap_demo_sandbox(
            rolled_back_session,
            settings=prod_settings,
            commit=False,
        )

    # 4. demo-sandbox succeeds in dev, covers all 13 RoleCodes, and is idempotent
    dev_settings = Settings(APP_ENV="development")
    sb1 = await bootstrap_demo_sandbox(rolled_back_session, settings=dev_settings, commit=False)
    assert sb1["total_accounts"] == len(DEMO_SANDBOX_ACCOUNTS)
    covered_roles = {role for spec in DEMO_SANDBOX_ACCOUNTS for role in spec.roles}
    assert covered_roles == {r.value for r in RoleCode}

    sb2 = await bootstrap_demo_sandbox(rolled_back_session, settings=dev_settings, commit=False)
    assert sb2["created"] == []
    assert sb2["updated"] == []
    assert len(sb2["unchanged"]) == len(DEMO_SANDBOX_ACCOUNTS)


# =====================================================================
# P1-01 / ACT-03: Buyer PII Regex Bypass (+86 / (0571) / vx: / +V:)
# =====================================================================


@pytest.mark.unit
def test_p1_01_pii_masking_catches_plus86_landline_and_vx_variants() -> None:
    """mask_pii_text & mask_phone_numbers redact +86, 86, (0571), （0571）, vx:, 威信, +V, 加v."""
    raw = (
        "联系 +8613987654321 或 8613812345678 或 +86 136-1111-2222，"
        "固话 (0571)88123456 / （0571）88123456 / 0571 88123456，"
        "加微信 vx: alice_hz2026 / VX：bob_2026 / 威信: carol_88 / +V: dave_99 / 加v: eve_77"
    )
    res = mask_pii_text(raw)
    for forbidden in (
        "13987654321",
        "8765",
        "13812345678",
        "136-1111-2222",
        "88123456",
        "alice_hz2026",
        "bob_2026",
        "carol_88",
        "dave_99",
        "eve_77",
    ):
        assert forbidden not in res.masked_text, f"Leaked {forbidden} in {res.masked_text}"
    assert contains_raw_pii(res.masked_text) is False
    assert "8765" not in mask_phone_numbers("+8613987654321")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_p1_01_api028_persists_zero_raw_pii_in_pg16(
    rolled_back_session: AsyncSession,
    clean_audit_redis: None,
) -> None:
    """API-028 masks +8613987654321, (0571)88123456, vx: alice_hz2026 BEFORE PG16 insert."""
    ops = _make_user("ops", "运营A", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    rolled_back_session.add(ops)
    await rolled_back_session.flush()

    suf = uuid.uuid4().hex[:6].upper()
    spu = ProdSpuMaster(
        spu_code=f"SPU-PII-{suf}",
        spu_name="隐私脱敏测试大衣",
        standard_title="隐私脱敏测试大衣",
        category_path="女装/外套",
        master_status="VALIDATED_ACTIVE",
        created_by=ops.id,
        updated_by=ops.id,
    )
    rolled_back_session.add(spu)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    async with make_idempotent_async_client(app) as ac:
        r = await ac.post(
            "/api/v1/ops/reviews/cluster-and-benchmark",
            headers={"Authorization": f"Bearer {_tok(ops)}"},
            json={
                "mode": "SELF_CLUSTER",
                "spu_code": spu.spu_code,
                "period_code": f"2026-W52-{suf[:2]}",
                "channel_codes": ["TMALL"],
                "reviews_payload": [
                    {
                        "channel_code": "TMALL",
                        "buyer_nick": "8613987654321",
                        "rating": 5,
                        "content": "面料很舒服！联系 +8613987654321 或 vx: alice_hz2026 或 (0571)88123456",
                    }
                ],
            },
        )
        assert r.status_code == 200, r.text
        insight_id = r.json()["data"]["insight_id"]

    db_row = (
        await rolled_back_session.execute(
            select(OpsReviewCompetitorInsight).where(OpsReviewCompetitorInsight.id == insight_id)
        )
    ).scalar_one()
    raw_db_json = json.dumps(db_row.selling_points_and_looks_json, ensure_ascii=False)
    for leak in ("13987654321", "88123456", "alice_hz2026"):
        assert leak not in raw_db_json, f"Raw PII leaked into PG16: {leak}"


# =====================================================================
# P1-02 / ACT-04A: Light-White Garment on Light-Grey Backdrop Washout
# =====================================================================


@pytest.mark.unit
def test_p1_02_ivory_garment_on_light_grey_degrades_to_manual_and_color_engine_catches_washout() -> None:
    """Exact 400x400 reproducer (grey 238 + 36.25% ivory 248 + 4.06% navy) degrades to MANUAL."""
    img = Image.new("RGB", (400, 400), (238, 238, 238))
    px = img.load()
    assert px is not None
    # 36.25% ivory body: 250 x 232 = 58,000 / 160,000 = 36.25%
    for y in range(100, 332):
        for x in range(75, 325):
            px[x, y] = (248, 247, 245)
    # 4.06% navy collar: 130 x 50 = 6,500 / 160,000 = 4.0625%
    for y in range(100, 150):
        for x in range(135, 265):
            px[x, y] = (35, 45, 70)

    raw_buf = io.BytesIO()
    img.save(raw_buf, format="PNG")
    raw_bytes = raw_buf.getvalue()

    pipe_out = run_white_bg_pipeline_sync(raw_bytes)
    assert pipe_out.degraded_to_manual is True
    assert pipe_out.edge_confidence_low is True
    assert len(pipe_out.crops) == 0

    # Simulate broken candidate that washed out the ivory body to pure white (255,255,255)
    washed = Image.new("RGB", (400, 400), (255, 255, 255))
    wpx = washed.load()
    assert wpx is not None
    for y in range(100, 150):
        for x in range(135, 265):
            wpx[x, y] = (35, 45, 70)
    w_buf = io.BytesIO()
    washed.save(w_buf, format="PNG")

    meas = measure_color_fidelity_sync(raw_bytes, w_buf.getvalue())
    assert meas.measured_delta_e is not None
    assert meas.measured_delta_e >= Decimal("1.50")
    assert meas.texture_ssim_score is not None
    assert meas.texture_ssim_score < Decimal("0.9800")


# =====================================================================
# P1-03 / ACT-04B: Listing Gates Block REJECTED_RED_ALERT / UNAUDITED / SSIM Break
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_p1_03_listing_apis_block_rejected_unaudited_and_ssim_broken_packages(
    rolled_back_session: AsyncSession,
    clean_audit_redis: None,
) -> None:
    """API-020, API-021, and API-022 hard-block non-APPROVED or ssim_circuit_broken packages (422/42214)."""
    ops = _make_user("ops", "运营B", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    lister = _make_user("list", "上架B", "OPS", "EMPLOYEE", [RoleCode.ROLE_LISTING_SPEC])
    rolled_back_session.add_all([ops, lister])
    await rolled_back_session.flush()

    suf = uuid.uuid4().hex[:6].upper()
    spu = ProdSpuMaster(
        spu_code=f"SPU-CLR-{suf}",
        spu_name="色差门禁测试衬衫",
        standard_title="色差门禁测试衬衫",
        category_path="女装/衬衫",
        exec_standard="GB/T 18132-2016",
        safety_category="B",
        qc_report_url="https://img.local/qc.pdf",
        fabric_composition_json=[{"fiber_name": "桑蚕丝", "ratio_pct": "100.0"}],
        size_table_json={"unit": "cm", "sizes": ["S", "M"]},
        master_status="VALIDATED_ACTIVE",
        created_by=ops.id,
        updated_by=ops.id,
    )
    rolled_back_session.add(spu)
    await rolled_back_session.flush()

    skc = f"SKC-{suf}"
    rolled_back_session.add(
        ProdSkuMaster(
            spu_id=spu.id,
            spu_code=spu.spu_code,
            skc_color_code=skc,
            color_name="白色",
            size_code="S",
            sku_code=f"SKU-CLR-{suf}-S",
            tag_orig_price=Decimal("999.00"),
            daily_sell_price=Decimal("699.00"),
            promo_floor_price=Decimal("599.00"),
            created_by=ops.id,
            updated_by=ops.id,
        )
    )
    pkg = VisAssetPackage(
        spu_id=spu.id,
        spu_code=spu.spu_code,
        main_1x1_urls_json=[{"url": "https://img.local/1.jpg", "width": 800, "height": 800}],
        main_3x4_urls_json=[{"url": "https://img.local/3.jpg", "width": 750, "height": 1000}],
        white_bg_urls_json={"800x800": {"url": "https://img.local/wb.jpg", "width": 800, "height": 800}},
        skc_color_imgs_json={skc: {"url": "https://img.local/skc.jpg", "detected_color": "白色"}},
        detail_slices_json=[{"url": "https://img.local/det.jpg", "is_size_chart": True}],
        color_audit_status="REJECTED_RED_ALERT",
        package_complete_status="COMPLETE",
        created_by=ops.id,
        updated_by=ops.id,
    )
    rolled_back_session.add(pkg)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    async with make_idempotent_async_client(app) as ac:
        # 1. REJECTED_RED_ALERT blocked on API-020
        r20_rej = await ac.post(
            "/api/v1/listings/drafts/batch-generate",
            headers={"Authorization": f"Bearer {_tok(ops)}"},
            json={"spu_codes": [spu.spu_code], "target_channels": ["TMALL"]},
        )
        assert r20_rej.status_code == 422
        assert r20_rej.json()["code"] == 42214

        # 2. UNAUDITED blocked on API-020
        pkg.color_audit_status = "UNAUDITED"
        await rolled_back_session.flush()
        r20_un = await ac.post(
            "/api/v1/listings/drafts/batch-generate",
            headers={"Authorization": f"Bearer {_tok(ops)}"},
            json={"spu_codes": [spu.spu_code], "target_channels": ["TMALL"]},
        )
        assert r20_un.status_code == 422
        assert r20_un.json()["code"] == 42214

        # 3. APPROVED + ssim_circuit_broken=True blocked on API-020
        pkg.color_audit_status = "APPROVED"
        pkg.lighting_benchmark_json = {"white_bg_pipeline_meta": {"ssim_circuit_broken": True}}
        await rolled_back_session.flush()
        r20_ssim = await ac.post(
            "/api/v1/listings/drafts/batch-generate",
            headers={"Authorization": f"Bearer {_tok(ops)}"},
            json={"spu_codes": [spu.spu_code], "target_channels": ["TMALL"]},
        )
        assert r20_ssim.status_code == 422
        assert r20_ssim.json()["code"] == 42214

        # 4. Clear ssim flag -> API-020 succeeds -> flip to REJECTED_RED_ALERT -> API-021 & API-022 blocked!
        pkg.lighting_benchmark_json = {"white_bg_pipeline_meta": {"ssim_circuit_broken": False}}
        await rolled_back_session.flush()
        r20_ok = await ac.post(
            "/api/v1/listings/drafts/batch-generate",
            headers={"Authorization": f"Bearer {_tok(ops)}"},
            json={"spu_codes": [spu.spu_code], "target_channels": ["TMALL"]},
        )
        assert r20_ok.status_code == 200, r20_ok.text
        lid = r20_ok.json()["data"]["created_drafts"][0]["listing_id"]

        pkg.color_audit_status = "REJECTED_RED_ALERT"
        await rolled_back_session.flush()

        r21_blk = await ac.post(
            "/api/v1/listings/precheck",
            headers={"Authorization": f"Bearer {_tok(lister)}"},
            json={"listing_ids": [lid]},
        )
        assert r21_blk.status_code == 422
        assert r21_blk.json()["code"] == 42214

        r22_blk = await ac.post(
            "/api/v1/listings/batch-publish",
            headers={"Authorization": f"Bearer {_tok(lister)}"},
            json={"mode": "PUBLISH_READY", "listing_ids": [lid]},
        )
        assert r22_blk.status_code == 422
        assert r22_blk.json()["code"] == 42214


# =====================================================================
# P1-04 / ACT-05A: Celery Cross-Event-Loop Redis Auto-Rebuild & Cleanup
# =====================================================================


@pytest.mark.integration
def test_p1_04_sequential_asyncio_run_loops_zero_event_loop_closed_errors() -> None:
    """3 sequential asyncio.run() loops (simulating Celery worker) work cleanly on live Redis."""
    spu_code = f"SPU-LOOP-{uuid.uuid4().hex[:6].upper()}"
    card_key = RedisKeys.cs_spu_card_key(spu_code)

    async def _round_with_invalidation(round_idx: int, *, call_close: bool) -> str:
        try:
            client = get_redis()
            await client.set(card_key, f"payload-{round_idx}", ex=60)
            val = await client.get(card_key)
            assert val == f"payload-{round_idx}"
            await invalidate_cs_spu_card_cache(spu_code)
            after = await client.get(card_key)
            assert after is None
            return f"ok-{round_idx}"
        finally:
            if call_close:
                await close_redis()

    # Round 1 omits close_redis() to verify stale-closed-loop auto-detection on Round 2!
    assert asyncio.run(_round_with_invalidation(1, call_close=False)) == "ok-1"
    assert asyncio.run(_round_with_invalidation(2, call_close=True)) == "ok-2"
    assert asyncio.run(_round_with_invalidation(3, call_close=True)) == "ok-3"


# =====================================================================
# P1-05 / ACT-05B: JOB-008 CHK-009/010 & Monday JOB-011 CHK-005 Patrols
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_p1_05_job008_chk009_chk010_and_monday_job011_chk005(
    rolled_back_session: AsyncSession,
    clean_audit_redis: None,
) -> None:
    """JOB-008 triggers CHK-009 & CHK-010 from snapshots; Monday JOB-011 triggers CHK-005."""
    ops = _make_user("ops", "运营巡检", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    rolled_back_session.add(ops)
    await rolled_back_session.flush()

    suf = uuid.uuid4().hex[:6].upper()
    spu = ProdSpuMaster(
        spu_code=f"SPU-J08-{suf}",
        spu_name="巡检测试毛衣",
        standard_title="巡检测试毛衣",
        category_path="女装/针织衫",
        master_status="VALIDATED_ACTIVE",
        created_by=ops.id,
        updated_by=ops.id,
    )
    rolled_back_session.add(spu)
    await rolled_back_session.flush()

    sku = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu.spu_code,
        skc_color_code=f"SKC-{suf}",
        color_name="灰",
        size_code="M",
        sku_code=f"SKU-J08-{suf}-M",
        tag_orig_price=Decimal("899.00"),
        daily_sell_price=Decimal("599.00"),
        promo_floor_price=Decimal("499.00"),
        created_by=ops.id,
        updated_by=ops.id,
    )
    rolled_back_session.add(sku)
    await rolled_back_session.flush()

    # Seed anomalous traffic (-45% UV) + high 7d return rate (62%) snapshot
    rolled_back_session.add(
        OpsChannelInventorySnap(
            sku_id=sku.id,
            sku_code=sku.sku_code,
            spu_code=spu.spu_code,
            raw_sellable_pool_qty=50,
            uv_7d_change_pct=Decimal("-45.00"),
            cvr_7d_change_pct=Decimal("-30.00"),
            refund_rate_7d=Decimal("50.00"),
            return_rate_7d=Decimal("62.00"),
            created_by=ops.id,
            updated_by=ops.id,
        )
    )
    # Seed recent SELF_REVIEW_LOOK (>= 20 reviews) with NO 7d COMPETITOR_EVAL_BENCH -> overdue CHK-005
    rolled_back_session.add(
        OpsReviewCompetitorInsight(
            insight_type="SELF_REVIEW_LOOK",
            period_code="2026-W52",
            target_key=spu.spu_code,
            channels_covered_json=["TMALL"],
            selling_points_and_looks_json={"total_reviews_cnt": 25},
            publish_status="PUBLISHED",
            created_by=ops.id,
            updated_by=ops.id,
        )
    )
    await rolled_back_session.flush()

    res_j08 = await run_daily_compliance_patrol_job(rolled_back_session)
    assert res_j08["status"] == "COMPLETED"
    assert len(res_j08["chk009_tickets"]) >= 1
    assert len(res_j08["chk010_tickets"]) >= 1

    res_mon05 = await run_monday_competitor_benchmark_chk005_job(rolled_back_session)
    assert res_mon05["status"] == "COMPLETED"
    assert spu.spu_code in res_mon05["overdue_spus"]
    assert len(res_mon05["generated_tickets"]) >= 1


# =====================================================================
# P1-06 / ACT-06: Strict @idempotent(..., required=True) Enforcement
# =====================================================================


@pytest.mark.unit
def test_p1_06_zero_required_false_idempotent_routes_in_codebase() -> None:
    """Static guard ensuring zero `@idempotent(..., required=False)` remain in app/api/v1/."""
    api_dir = Path(__file__).resolve().parents[1] / "app" / "api" / "v1"
    offenders: list[str] = []
    for py_file in sorted(api_dir.glob("*.py")):
        text = py_file.read_text(encoding="utf-8")
        if "required=False" in text:
            offenders.append(py_file.name)
    assert offenders == [], f"Found required=False in: {offenders}"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_p1_06_write_routes_reject_missing_idempotency_key(
    rolled_back_session: AsyncSession,
    clean_audit_redis: None,
) -> None:
    """Missing Idempotency-Key returns 422 / 40001 on PATCH /listings, POST /reuse, and write routes."""
    gm = _make_user("gm", "林总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    rolled_back_session.add(gm)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    auth = {"Authorization": f"Bearer {_tok(gm)}"}

    # Raw AsyncClient WITHOUT any auto-idempotency hook!
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as raw_ac:
        checks: list[tuple[str, str, dict[str, Any]]] = [
            ("PATCH", "/api/v1/listings/1", {"version": 1, "channel_title": "test"}),
            ("POST", "/api/v1/ops/knowledge-base/1/reuse", {}),
            (
                "POST",
                "/api/v1/reports/competitors/generate",
                {"period_type": "WEEKLY", "period_code": "2026-W52", "competitor_records": []},
            ),
            ("POST", "/api/v1/suppliers/incidents/workflow", {"action": "CREATE", "supplier_id": 1}),
            ("POST", "/api/v1/inventory/recalculate-and-report", {"action": "RECALCULATE"}),
            ("POST", "/api/v1/cs/assistant-and-qc-loop", {"action": "QUERY_SPU_CARD", "query_text": "SPU"}),
        ]
        for method, path, payload in checks:
            resp = await raw_ac.request(method, path, headers=auth, json=payload)
            assert resp.status_code == 422, f"{method} {path} returned {resp.status_code}: {resp.text}"
            assert resp.json()["code"] == 40001, f"{method} {path} code={resp.json()}"


# =====================================================================
# P1-07 / P2-01 / P2-02 / P2-05: Packaging, GM Sample Perm, Healthz, Prod Guard
# =====================================================================


@pytest.mark.unit
def test_p1_07_editable_package_importable_from_repo_root() -> None:
    """Running backend venv python from repo root cleanly resolves `import app`."""
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, "-c", "import app; print(app.__file__)"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"import app failed from repo root: {proc.stderr}"
    assert "backend/app/__init__.py" in proc.stdout.replace("\\", "/")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_p2_01_gm_can_access_samples_and_p2_02_healthz_expected_tables_23(
    rolled_back_session: AsyncSession,
) -> None:
    """ROLE_GM receives 200 on GET /api/v1/samples; /api/v1/healthz exposes expected_table_count=23."""
    gm = _make_user("gm", "林总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    rolled_back_session.add(gm)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r_smp = await ac.get(
            "/api/v1/samples",
            headers={"Authorization": f"Bearer {_tok(gm)}"},
        )
        assert r_smp.status_code == 200, r_smp.text

        r_hz = await ac.get("/api/v1/healthz")
        assert r_hz.status_code == 200, r_hz.text
        pg = r_hz.json()["data"]["dependencies"]["postgres"]
        assert pg["expected_table_count"] == 23
        assert pg["table_count"] >= 23


@pytest.mark.unit
def test_p2_05_production_settings_rejects_nonempty_database_admin_url() -> None:
    """APP_ENV=production rejects non-empty DATABASE_ADMIN_URL."""
    with pytest.raises(ValueError, match="DATABASE_ADMIN_URL"):
        Settings(
            APP_ENV="production",
            JWT_SECRET_KEY="s" * 40,
            DATABASE_ADMIN_URL="postgresql+asyncpg://postgres:pw@localhost:5432/apparel_cockpit",
        )
    ok = Settings(
        APP_ENV="production",
        JWT_SECRET_KEY="s" * 40,
        DATABASE_ADMIN_URL="",
    )
    assert ok.DATABASE_ADMIN_URL == ""
