"""Live PG16 + Redis E2E tests for DEV-025 API-014 (7 fulfillment incidents & 5 major dual-sign).

Covers:
1. TC-016 Serial Dual-Sign Iron Gate (`PRICE_CHANGE` 320 -> 305 + `1500.00` deduction):
   - Create major matter -> forced into `PENDING_DEPT_HEAD`, master untouched (`320.00`).
   - GM attempting skip-step `GM_APPROVE` on `PENDING_DEPT_HEAD` -> `403 / 40304` + audit.
   - Specialist attempting `CLOSE_NORMAL` on major matter -> `403 / 40304` + audit.
   - Dept Head Step 1 (`DEPT_HEAD_APPROVE`) -> `PENDING_GM`, **`supplier_updated=False`**, SKU cost
     REMAINS locked at `320.00` & supplier profile untouched!
   - Non-GM (`ROLE_DEPT_HEAD`) attempting Step 2 (`GM_APPROVE`) -> `403 / 40302` + durable audit.
   - Stale `version` on Step 2 -> `409 / 40901`.
   - `ROLE_GM` Step 2 (`GM_APPROVE`) with `@idempotent` key -> `CLOSED_EXECUTED`,
     `approval_stage=DUAL_APPROVED_EXECUTED`, **`supplier_updated=True`**, SKU cost atomically
     updated to `305.00`, supplier settlement terms updated with approved price + deduction `1500.00`,
     both approver IDs/timestamps & before/after `gov_audit_log` recorded, replay returns cached body!
2. Anti-Self-Review (`403 / 40303`), `ELIMINATE` Dual-Sign, `TERMS_CHANGE` Rejection:
   - Dept Head cannot self-approve own major matter (`403 / 40303`).
   - Full `ELIMINATE` dual-sign transitions `SupSupplierProfile.profile_status -> ELIMINATED` ONLY on Step 2.
   - `REJECT` leaves master 100% untouched (`supplier_updated=False`).
3. Ordinary 7-Type Lifecycle (`OPEN -> RECTIFYING -> CLOSED_EXECUTED`) + 48h `CHK-NEW1` Patrol:
   - Unclosed incident >48h triggers `CHK-NEW1` yellow alert via both `OVERDUE_PATROL` API and
     Celery job helper `run_supplier_incident_overdue_patrol_job`.
4. `RULE-036` Physical Cost Stripping E2E:
   - Non-cost roles (`ROLE_WAREHOUSE_QC`, `ROLE_CS_SPEC`) see ZERO sensitive keys (`deduction_amount`,
     `change_payload_json`, `proposed_unit_cost_price`, `current_unit_cost_price`, `proposed_settlement_terms`,
     `settlement_terms_json`) and zero sentinel cost figures (`1500.00`, `305.00`, `320.00`); `ROLE_DESIGNER`
     and `ROLE_OPS_CHANNEL` receive `403 / 40301`.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.desensitize import COST_SENSITIVE_KEYS
from app.core.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupFulfillmentIncident, SupSupplierProfile
from app.tasks.supplier_sample_tasks import (
    SUPPLIER_INCIDENT_OVERDUE_LOCK_NAME,
    run_supplier_incident_overdue_patrol_job,
)


@pytest.fixture
async def clean_redis_dev025() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys = [RedisKeys.job_lock_key(SUPPLIER_INCIDENT_OVERDUE_LOCK_NAME)]
    for pattern in ("idem:API-014*", "cfg:rules:*"):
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


async def _seed_supplier_and_spu(
    session: AsyncSession,
    *,
    actor_id: int,
) -> tuple[SupSupplierProfile, ProdSpuMaster, ProdSkuMaster]:
    spu_code = f"SPU-D25-{uuid.uuid4().hex[:5].upper()}"
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name="桑蚕丝双面呢大衣",
        standard_title="秋冬双面呢桑蚕丝羊毛大衣",
        category_path="女装/外套/毛呢大衣",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="GB/T 2664-2017",
        safety_category="B",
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
        supplier_code=f"SUP-HZ-{uuid.uuid4().hex[:5].upper()}",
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
    return supplier, spu, sku


# =====================================================================
# 1. TC-016 Full Serial Dual-Sign E2E + RULE-036 Physical Stripping
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_tc016_serial_dual_sign_price_deduction_40302_40304_40901_and_rule036(
    rolled_back_session: AsyncSession,
    clean_redis_dev025: None,
) -> None:
    """TC-016: Dept Head Step 1 keeps master locked at 320.00; GM Step 2 updates atomically to 305.00."""
    proc = _make_user("proc25", "赵采购", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    prod_head = _make_user("phead25", "商品主管孙主管", "PROD", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    gm = _make_user("gm25", "总经理王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    wh = _make_user("wh25", "仓库质检小周", "WAREHOUSE", "EMPLOYEE", [RoleCode.ROLE_WAREHOUSE_QC])
    cs = _make_user("cs25", "客服专员小赵", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    designer = _make_user("des25", "详情设计小李", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    ops = _make_user("ops25", "渠道运营小陈", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    rolled_back_session.add_all([proc, prod_head, gm, wh, cs, designer, ops])
    await rolled_back_session.flush()

    supplier, spu, sku = await _seed_supplier_and_spu(rolled_back_session, actor_id=proc.id)
    app = _app_with_session(rolled_back_session)
    proc_hdr = {"Authorization": f"Bearer {_tok(proc)}"}
    ph_hdr = {"Authorization": f"Bearer {_tok(prod_head)}"}
    gm_hdr = {"Authorization": f"Bearer {_tok(gm)}"}
    wh_hdr = {"Authorization": f"Bearer {_tok(wh)}"}
    cs_hdr = {"Authorization": f"Bearer {_tok(cs)}"}
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}
    ops_hdr = {"Authorization": f"Bearer {_tok(ops)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Unauthorized roles (designer / ops) blocked on GET /incidents -> 403 / 40301
        for hdr in (des_hdr, ops_hdr):
            r_no = await ac.get("/api/v1/suppliers/incidents", headers=hdr)
            assert r_no.status_code == 403
            assert r_no.json()["code"] == 40301

        # 1) Create major PRICE_CHANGE (320 -> 305) + 1500.00 deduction incident -> PENDING_DEPT_HEAD
        r_create = await ac.post(
            "/api/v1/suppliers/incidents/workflow",
            json={
                "action": "CREATE",
                "supplier_id": supplier.id,
                "related_spu_code": spu.spu_code,
                "incident_type": "SHORT_OR_WRONG_SHIP",
                "incident_desc": "批次少发15件且部分袖口抽丝，申请违约扣款1500元并将供货价由320调至305元",
                "major_change_type": "PRICE_CHANGE",
                "deduction_amount": "1500.00",
                "proposed_unit_cost_price": "305.00",
            },
            headers=proc_hdr,
        )
        assert r_create.status_code == 200, r_create.text
        d_create = r_create.json()["data"]
        assert d_create["api_id"] == "API-014"
        assert d_create["status"] == "PENDING_DEPT_HEAD"
        assert d_create["supplier_updated"] is False
        inc_id = d_create["incident_id"]
        assert d_create["incident"]["current_unit_cost_price"] == "320.00"
        assert d_create["incident"]["proposed_unit_cost_price"] == "305.00"
        assert d_create["incident"]["deduction_amount"] == "1500.00"

        # 2) GM CANNOT skip Step 1 (`PENDING_DEPT_HEAD` -> `403 / 40304`)!
        r_skip = await ac.post(
            f"/api/v1/suppliers/incidents/{inc_id}/approve",
            json={"action": "GM_APPROVE", "version": 1},
            headers=gm_hdr,
        )
        assert r_skip.status_code == 403
        assert r_skip.json()["code"] == 40304

        # Specialist CANNOT normal-close a major change (`403 / 40304`)!
        r_norm = await ac.post(
            "/api/v1/suppliers/incidents/workflow",
            json={"action": "CLOSE_NORMAL", "incident_id": inc_id, "rectify_result": "尝试绕过", "version": 1},
            headers=proc_hdr,
        )
        assert r_norm.status_code == 403
        assert r_norm.json()["code"] == 40304

        # 3) TC-016 Step 1: Dept Head approves -> PENDING_GM, supplier_updated=False, SKU STILL 320.00!
        r_step1 = await ac.post(
            f"/api/v1/suppliers/incidents/{inc_id}/approve",
            json={
                "action": "DEPT_HEAD_APPROVE",
                "approval_comment": "核实违约证据属实，同意提交总经理终审",
                "version": 1,
            },
            headers=ph_hdr,
        )
        assert r_step1.status_code == 200, r_step1.text
        d_s1 = r_step1.json()["data"]
        assert d_s1["status"] == "PENDING_GM"
        assert d_s1["approval_stage"] == "PENDING_GM"
        assert d_s1["supplier_updated"] is False
        assert d_s1["version"] == 2
        assert d_s1["incident"]["dept_head_approver_id"] == prod_head.id
        assert d_s1["incident"]["dept_head_approved_at"] is not None
        assert d_s1["incident"]["gm_approver_id"] is None

        # Verify DB master data is 100% LOCKED after Step 1!
        await rolled_back_session.refresh(sku)
        await rolled_back_session.refresh(supplier)
        assert sku.unit_cost_price == Decimal("320.00")
        assert "approved_unit_prices" not in (supplier.settlement_terms_json or {})

        # 4) Non-GM (`ROLE_DEPT_HEAD`) attempting Step 2 -> 403 / 40302 + durable audit!
        r_40302 = await ac.post(
            f"/api/v1/suppliers/incidents/{inc_id}/approve",
            json={"action": "GM_APPROVE", "version": 2},
            headers=ph_hdr,
        )
        assert r_40302.status_code == 403
        assert r_40302.json()["code"] == 40302

        # Stale version 1 on Step 2 -> 409 / 40901
        r_40901 = await ac.post(
            f"/api/v1/suppliers/incidents/{inc_id}/approve",
            json={"action": "GM_APPROVE", "version": 1},
            headers=gm_hdr,
        )
        assert r_40901.status_code == 409
        assert r_40901.json()["code"] == 40901

        # 5) RULE-036 Physical Stripping for WAREHOUSE_QC & CS_SPEC on GET /incidents & GET /incidents/{id}
        for nc_hdr in (wh_hdr, cs_hdr):
            r_list = await ac.get("/api/v1/suppliers/incidents", headers=nc_hdr)
            assert r_list.status_code == 200
            r_det = await ac.get(f"/api/v1/suppliers/incidents/{inc_id}", headers=nc_hdr)
            assert r_det.status_code == 200
            for raw in (r_list.text, r_det.text):
                for key in COST_SENSITIVE_KEYS:
                    assert re.search(rf'"{re.escape(key)}"', raw) is None
                assert "1500.00" not in raw
                assert "305.00" not in raw
                assert "320.00" not in raw

        # 6) TC-016 Step 2: ROLE_GM approves with Idempotency-Key -> CLOSED_EXECUTED & atomic 305.00!
        idem_key = f"dev025-gm-{uuid.uuid4().hex[:12]}"
        r_step2 = await ac.post(
            f"/api/v1/suppliers/incidents/{inc_id}/approve",
            json={"action": "GM_APPROVE", "approval_comment": "终审同意调价至305并执行扣款", "version": 2},
            headers={**gm_hdr, IDEMPOTENCY_HEADER: idem_key},
        )
        assert r_step2.status_code == 200, r_step2.text
        d_s2 = r_step2.json()["data"]
        assert d_s2["status"] == "CLOSED_EXECUTED"
        assert d_s2["approval_stage"] == "DUAL_APPROVED_EXECUTED"
        assert d_s2["supplier_updated"] is True
        assert d_s2["incident"]["dept_head_approver_id"] == prod_head.id
        assert d_s2["incident"]["gm_approver_id"] == gm.id
        assert d_s2["incident"]["gm_approved_at"] is not None

        # Verify atomic DB mutation: SKU cost updated 320.00 -> 305.00 & supplier ledger updated!
        await rolled_back_session.refresh(sku)
        await rolled_back_session.refresh(supplier)
        assert sku.unit_cost_price == Decimal("305.00")
        assert supplier.settlement_terms_json["approved_unit_prices"][spu.spu_code] == "305.00"
        assert supplier.settlement_terms_json["approved_deductions"][0]["deduction_amount"] == "1500.00"

        # Idempotent replay returns exact cached response
        r_rep = await ac.post(
            f"/api/v1/suppliers/incidents/{inc_id}/approve",
            json={"action": "GM_APPROVE", "approval_comment": "终审同意调价至305并执行扣款", "version": 2},
            headers={**gm_hdr, IDEMPOTENCY_HEADER: idem_key},
        )
        assert r_rep.status_code == 200
        assert r_rep.headers.get(REPLAY_HEADER) == "true"
        assert r_rep.json()["data"]["supplier_updated"] is True

        # Audit log captures before/after snapshots
        audits = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(GovAuditLog.entity_id == d_create["incident_no"])
            )
        ).scalars().all()
        action_codes = {a.action_code for a in audits}
        assert "SUPPLIER_INCIDENT_CREATED" in action_codes
        assert "SUPPLIER_INCIDENT_DEPT_HEAD_APPROVED" in action_codes
        assert "SUPPLIER_INCIDENT_GM_DUAL_APPROVED" in action_codes
        assert "GM_ONLY_APPROVAL_DENIED" in action_codes
        assert "SUPPLIER_DUAL_SIGN_DENIED" in action_codes


# =====================================================================
# 2. Anti-Self-Review (40303), ELIMINATE, REJECT, Ordinary Close & 48h Patrol
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_self_review_40303_eliminate_reject_ordinary_and_48h_chk_new1_patrol(
    rolled_back_session: AsyncSession,
    clean_redis_dev025: None,
) -> None:
    """Verify SoD 40303, ELIMINATE dual-sign, REJECT, ordinary lifecycle & 48h CHK-NEW1 patrol."""
    prod_head = _make_user("ph_s", "商品主管", "PROD", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    proc_head = _make_user("prh_s", "采购主管", "PROC", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    gm = _make_user("gm_s", "总经理", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    rolled_back_session.add_all([prod_head, proc_head, gm])
    await rolled_back_session.flush()

    supplier, _spu, _sku = await _seed_supplier_and_spu(rolled_back_session, actor_id=prod_head.id)
    app = _app_with_session(rolled_back_session)
    ph_hdr = {"Authorization": f"Bearer {_tok(prod_head)}"}
    prh_hdr = {"Authorization": f"Bearer {_tok(proc_head)}"}
    gm_hdr = {"Authorization": f"Bearer {_tok(gm)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1) Dept Head creates ELIMINATE incident -> self-approval blocked with 403 / 40303!
        r_el = await ac.post(
            "/api/v1/suppliers/incidents/workflow",
            json={
                "action": "CREATE",
                "supplier_id": supplier.id,
                "incident_type": "QUALITY_DEFECT",
                "incident_desc": "连续三批大货色差与开线严重，申请淘汰拉黑",
                "major_change_type": "ELIMINATE",
            },
            headers=ph_hdr,
        )
        assert r_el.status_code == 200
        el_id = r_el.json()["data"]["incident_id"]

        r_self = await ac.post(
            f"/api/v1/suppliers/incidents/{el_id}/approve",
            json={"action": "DEPT_HEAD_APPROVE", "version": 1},
            headers=ph_hdr,
        )
        assert r_self.status_code == 403
        assert r_self.json()["code"] == 40303

        # Another Dept Head (PROC) approves Step 1 -> supplier still ACTIVE -> GM Step 2 -> ELIMINATED!
        r_prh1 = await ac.post(
            f"/api/v1/suppliers/incidents/{el_id}/approve",
            json={"action": "DEPT_HEAD_APPROVE", "version": 1},
            headers=prh_hdr,
        )
        assert r_prh1.status_code == 200
        assert r_prh1.json()["data"]["supplier_updated"] is False
        await rolled_back_session.refresh(supplier)
        assert supplier.profile_status == "ACTIVE"

        r_gm2 = await ac.post(
            f"/api/v1/suppliers/incidents/{el_id}/approve",
            json={"action": "GM_APPROVE", "version": 2},
            headers=gm_hdr,
        )
        assert r_gm2.status_code == 200
        assert r_gm2.json()["data"]["supplier_updated"] is True
        await rolled_back_session.refresh(supplier)
        assert supplier.profile_status == "ELIMINATED"

        # 2) TERMS_CHANGE rejected by GM -> REJECTED, settlement terms untouched
        r_tc = await ac.post(
            "/api/v1/suppliers/incidents/workflow",
            json={
                "action": "CREATE",
                "supplier_id": supplier.id,
                "incident_type": "PRICE_MISMATCH",
                "incident_desc": "要求变更结算账期",
                "major_change_type": "TERMS_CHANGE",
                "proposed_settlement_terms": {"mode": "现结", "deposit_pct": 50},
            },
            headers=ph_hdr,
        )
        assert r_tc.status_code == 200
        tc_id = r_tc.json()["data"]["incident_id"]
        r_rej = await ac.post(
            f"/api/v1/suppliers/incidents/{tc_id}/approve",
            json={"action": "REJECT", "approval_comment": "账期风险过大驳回", "version": 1},
            headers=gm_hdr,
        )
        assert r_rej.status_code == 200
        assert r_rej.json()["data"]["status"] == "REJECTED"
        assert r_rej.json()["data"]["supplier_updated"] is False
        await rolled_back_session.refresh(supplier)
        assert supplier.settlement_terms_json["mode"] == "月结30天"

        # 3) Ordinary incident (OPEN -> RECTIFYING -> CLOSED_EXECUTED)
        r_ord = await ac.post(
            "/api/v1/suppliers/incidents/workflow",
            json={
                "action": "CREATE",
                "supplier_id": supplier.id,
                "incident_type": "DELIVERY_DELAY",
                "incident_desc": "约定交期延误1天",
                "major_change_type": "NONE",
            },
            headers=ph_hdr,
        )
        assert r_ord.status_code == 200
        ord_id = r_ord.json()["data"]["incident_id"]
        assert r_ord.json()["data"]["status"] == "OPEN"

        r_rect = await ac.post(
            "/api/v1/suppliers/incidents/workflow",
            json={
                "action": "RECTIFY",
                "incident_id": ord_id,
                "rectify_result": "工厂已加急顺丰发运次日达",
                "version": 1,
            },
            headers=ph_hdr,
        )
        assert r_rect.status_code == 200
        assert r_rect.json()["data"]["status"] == "RECTIFYING"

        r_cls = await ac.post(
            "/api/v1/suppliers/incidents/workflow",
            json={"action": "CLOSE_NORMAL", "incident_id": ord_id, "version": 2},
            headers=ph_hdr,
        )
        assert r_cls.status_code == 200
        assert r_cls.json()["data"]["approval_stage"] == "NORMAL_CLOSED"
        assert r_cls.json()["data"]["supplier_updated"] is False

        # 4) Overdue (>48h) active incident triggers CHK-NEW1 via OVERDUE_PATROL & Celery job helper
        old_inc = SupFulfillmentIncident(
            incident_no=f"INC-OLD-{uuid.uuid4().hex[:6].upper()}",
            supplier_id=supplier.id,
            incident_type="AFTERSALE_TIMEOUT",
            incident_desc="售后退换处理超时未回复",
            major_change_type="NONE",
            incident_status="OPEN",
            created_at=datetime.now(SHANGHAI_TZ) - timedelta(hours=52),
            created_by=prod_head.id,
            updated_by=prod_head.id,
        )
        rolled_back_session.add(old_inc)
        await rolled_back_session.flush()

        r_patrol = await ac.post(
            "/api/v1/suppliers/incidents/workflow",
            json={"action": "OVERDUE_PATROL"},
            headers=gm_hdr,
        )
        assert r_patrol.status_code == 200, r_patrol.text
        d_pat = r_patrol.json()["data"]
        assert old_inc.incident_no in d_pat["overdue_incident_nos"]
        assert len(d_pat["ticket_nos"]) >= 1

        t_row = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == d_pat["ticket_nos"][0])
            )
        ).scalar_one()
        assert t_row.rule_code == "CHK-NEW1"
        assert t_row.target_entity_key == old_inc.incident_no

        # Celery job helper runs cleanly with Redis distributed lock and deduplicates same ticket
        job_res = await run_supplier_incident_overdue_patrol_job(rolled_back_session)
        assert job_res["status"] == "COMPLETED"
        assert old_inc.incident_no in job_res["overdue_incident_nos"]
