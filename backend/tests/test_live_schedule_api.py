"""Integration & security tests for DEV-013 API-012 live schedule admission audit (REQ-012 / TC-011).

Covers:
1. TC-011 partial-pass isolation (valid SPU -> APPROVED_FOR_LIVE while missing-stock/under-priced
   & handcard-fraud/over-stock SPUs -> RETURNED_FIX + CHK-054 LOW alert to 商品主管+总经理),
   atomic sup_supplier_profile.weekly_capacity_qty writeback (REQ-048), & RULE-036 cost stripping.
2. Hard 422 / 42211 gate blocking promotion_paused=True SPUs with 0 DB writes, active unexpired
   welfare price exemption vs expired welfare rejection, and negative stock pool clamped to 0.
3. DEADLINE_PATROL + Celery task (`run_live_schedule_deadline_patrol_job`) idempotent CHK-054
   sweep, allow_late_override head approval, optimistic lock 409/40901, & @idempotent replay.
4. RBAC matrix (`401/40101`, `403/40301` + `RBAC_FORBIDDEN` audit for PROD_SPEC on HEAD_AUDIT
   and DESIGNER/CS_SPEC/SYS_ADMIN on all endpoints).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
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
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.product import ProdLiveScheduleItem, ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupSupplierProfile
from app.tasks.live_schedule_tasks import run_live_schedule_deadline_patrol_job


@pytest.fixture
async def clean_redis_dev013() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in ("idem:API-012*", "lock:job:live_schedule_deadline*", "cfg:rules:*"):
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


async def _seed_spu_with_sku_and_inv(
    session: AsyncSession,
    *,
    spu_code: str,
    spu_name: str,
    actor_id: int,
    supplier_id: int | None = None,
    promotion_paused: bool = False,
    master_status: str = "VALIDATED_ACTIVE",
    daily_sell_price: Decimal = Decimal("1299.00"),
    promo_floor_price: Decimal = Decimal("1099.00"),
    welfare_registered: bool = False,
    welfare_price: Decimal | None = None,
    welfare_valid_until: datetime | None = None,
    raw_stock_qty: int | None = 90,
) -> ProdSpuMaster:
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name=spu_name,
        standard_title=f"秋冬新款{spu_name}",
        category_path="女装/外套/毛呢大衣",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 81007-2022",
        safety_category="C",
        fabric_composition_json=[
            {
                "part": "面料",
                "fibers": [
                    {"name": "绵羊毛", "pct": 85.0},
                    {"name": "桑蚕丝", "pct": 15.0},
                ],
            }
        ],
        size_table_json={"unit": "cm", "sizes": ["S", "M", "L"]},
        care_and_selling_json={"wash": "专业干洗"},
        primary_supplier_id=supplier_id,
        promotion_paused=promotion_paused,
        master_status=master_status,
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
        sku_code=f"SKU-{spu_code}-M",
        tag_orig_price=Decimal("1699.00"),
        daily_sell_price=daily_sell_price,
        promo_floor_price=promo_floor_price,
        unit_cost_price=Decimal("188.50"),
        welfare_registered=welfare_registered,
        welfare_price=welfare_price,
        welfare_valid_until=welfare_valid_until,
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(sku)
    await session.flush()

    if raw_stock_qty is not None:
        snap = OpsChannelInventorySnap(
            sku_id=sku.id,
            sku_code=sku.sku_code,
            spu_code=spu_code,
            raw_sellable_pool_qty=raw_stock_qty,
            channel_sellable_json=(
                {"DOUYIN": raw_stock_qty, "TMALL": 0, "WECHAT_VIDEO": 0, "XIAOHONGSHU": 0}
                if raw_stock_qty > 0
                else {"DOUYIN": raw_stock_qty, "TMALL": 0, "WECHAT_VIDEO": 0, "XIAOHONGSHU": 0}
            ),
            last_calc_at=datetime.now(SHANGHAI_TZ),
            created_by=actor_id,
            updated_by=actor_id,
        )
        session.add(snap)
        await session.flush()

    return spu


@pytest.mark.asyncio
async def test_tc011_live_schedule_partial_pass_chk054_and_supplier_capacity_sync(
    rolled_back_session: AsyncSession,
    clean_redis_dev013: None,
) -> None:
    prod_spec = _make_user("prod", "张商品", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    prod_head = _make_user("phead", "李商主", "PROD", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    ops_user = _make_user("ops", "周运营", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    rolled_back_session.add_all([prod_spec, prod_head, ops_user])
    await rolled_back_session.flush()

    supplier = SupSupplierProfile(
        supplier_code=f"SUP-LV-{uuid.uuid4().hex[:5].upper()}",
        supplier_name="杭州锦绣毛纺厂",
        supplier_type="EXISTING",
        credit_code=f"91330100MA2LV{uuid.uuid4().hex[:5].upper()}",
        license_url=["https://minio.local/biz-assets/lic.png"],
        main_category="女装/外套/毛呢大衣",
        weekly_capacity_qty=500,
        standard_lead_days=7,
        settlement_terms_json={"deposit_pct": 30, "rebate": "5%"},
        qc_contact_info="质检王工 13800001111",
        completeness_rate=100,
        profile_status="ACTIVE",
        created_by=prod_spec.id,
        updated_by=prod_spec.id,
    )
    rolled_back_session.add(supplier)
    await rolled_back_session.flush()

    suffix = uuid.uuid4().hex[:5].upper()
    spu_ok = await _seed_spu_with_sku_and_inv(
        rolled_back_session,
        spu_code=f"SPU-OK-{suffix}",
        spu_name="合规双面绵羊毛大衣",
        actor_id=prod_spec.id,
        supplier_id=supplier.id,
        raw_stock_qty=90,
    )
    spu_tc011 = await _seed_spu_with_sku_and_inv(
        rolled_back_session,
        spu_code=f"SPU-92-{suffix}",
        spu_name="缺库存破价款大衣",
        actor_id=prod_spec.id,
        supplier_id=supplier.id,
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("1299.00"),
        raw_stock_qty=80,
    )
    spu_fraud = await _seed_spu_with_sku_and_inv(
        rolled_back_session,
        spu_code=f"SPU-FR-{suffix}",
        spu_name="手卡违规超库存款",
        actor_id=prod_spec.id,
        supplier_id=supplier.id,
        raw_stock_qty=60,
    )

    now = datetime.now(SHANGHAI_TZ)
    live_start = (now + timedelta(days=2)).replace(microsecond=0)
    deadline = (now + timedelta(days=1)).replace(microsecond=0)
    sched_code = f"LIVE-DY-{suffix}"
    app = _app_with_session(rolled_back_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Product spec submits mixed batch via API-012 (SUBMIT_CHECK)
        r_sub = await client.post(
            "/api/v1/live-schedules/submit-and-audit",
            headers={
                "Authorization": f"Bearer {_tok(prod_spec)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={
                "action": "SUBMIT_CHECK",
                "schedule_code": sched_code,
                "channel_code": "DOUYIN",
                "live_start_at": live_start.isoformat(),
                "submit_deadline": deadline.isoformat(),
                "items": [
                    {
                        "spu_code": spu_ok.spu_code,
                        "live_planned_price": "1199.00",
                        "planned_stock_qty": 50,
                        "handcard_selling_points": "85%绵羊毛+15%桑蚕丝柔润光泽，双面手工缝制挺括显瘦",
                        "supplier_weekly_capacity": 800,
                    },
                    {
                        "spu_code": spu_tc011.spu_code,
                        "live_planned_price": "999.00",  # Below 1299.00 floor without welfare!
                        "planned_stock_qty": None,  # Missing required field!
                        "handcard_selling_points": "双面呢大衣保暖显瘦",
                        "supplier_weekly_capacity": 800,
                    },
                    {
                        "spu_code": spu_fraud.spu_code,
                        "live_planned_price": "1199.00",
                        "planned_stock_qty": 120,  # Exceeds 60 available sellable pool!
                        "handcard_selling_points": "全网第一100%纯山羊绒双面呢大衣",
                        "supplier_weekly_capacity": 800,
                    },
                ],
            },
        )
        assert r_sub.status_code == 200, r_sub.text
        body = r_sub.json()
        assert body["code"] == 0
        data = body["data"]
        assert data["schedule_code"] == sched_code
        assert data["passed_spus"] == [spu_ok.spu_code]
        assert len(data["rejected_spus"]) == 2
        assert data["filling_count"] == 1
        assert data["returned_count"] == 2
        assert data["audit_log_id"] is not None

        # Verify REQ-048 supplier weekly capacity writeback (500 -> 800)
        assert len(data["synced_supplier_capacities"]) == 1
        cap_sync = data["synced_supplier_capacities"][0]
        assert cap_sync["previous_weekly_capacity"] == 500
        assert cap_sync["new_weekly_capacity"] == 800
        await rolled_back_session.refresh(supplier)
        assert supplier.weekly_capacity_qty == 800

        # Verify exact TC-011 rejection reasons & CHK-054 tickets
        rej_map = {r["spu_code"]: r for r in data["rejected_spus"]}
        tc011_rej = rej_map[spu_tc011.spu_code]
        assert tc011_rej["audit_status"] == "RETURNED_FIX"
        assert tc011_rej["field_completion_rate"] == 75
        assert tc011_rej["ticket_no"]
        assert any("计划上播库存" in m for m in tc011_rej["reject_reasons"])
        assert any("低于价格台账核准底价" in m for m in tc011_rej["reject_reasons"])

        fraud_rej = rej_map[spu_fraud.spu_code]
        assert fraud_rej["ticket_no"]
        assert any("超出当前可售库存池" in m for m in fraud_rej["reject_reasons"])
        assert any("违禁极限词" in m for m in fraud_rej["reject_reasons"])
        assert any("受控材质词" in m for m in fraud_rej["reject_reasons"])

        # Verify CHK-054 ticket persisted as LOW notifying 商品主管+总经理
        ticket = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == tc011_rej["ticket_no"])
            )
        ).scalar_one()
        assert ticket.rule_code == "CHK-054"
        assert ticket.severity_level == "LOW"
        assert "商品主管" in ticket.notify_roles_snapshot
        assert "总经理" in ticket.notify_roles_snapshot

        # 2. Product Dept Head runs whole-session HEAD_AUDIT (partial-pass isolation!)
        r_audit = await client.post(
            "/api/v1/live-schedules/submit-and-audit",
            headers={
                "Authorization": f"Bearer {_tok(prod_head)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={
                "action": "HEAD_AUDIT",
                "schedule_code": sched_code,
            },
        )
        assert r_audit.status_code == 200, r_audit.text
        audit_data = r_audit.json()["data"]
        assert audit_data["passed_spus"] == [spu_ok.spu_code]
        assert audit_data["approved_count"] == 1
        assert audit_data["returned_count"] == 2
        assert len(audit_data["rejected_spus"]) == 2

        ok_row = (
            await rolled_back_session.execute(
                select(ProdLiveScheduleItem).where(
                    ProdLiveScheduleItem.schedule_code == sched_code,
                    ProdLiveScheduleItem.spu_id == spu_ok.id,
                )
            )
        ).scalar_one()
        assert ok_row.audit_status == "APPROVED_FOR_LIVE"

        # 3. Verify GET list & detail + RULE-036 zero cost/settlement leakage for non-cost role
        r_list = await client.get(
            "/api/v1/live-schedules",
            headers={"Authorization": f"Bearer {_tok(ops_user)}"},
            params={"keyword": sched_code},
        )
        assert r_list.status_code == 200
        records = r_list.json()["data"]["records"]
        assert len(records) == 1
        assert records[0]["approved_count"] == 1
        assert records[0]["returned_count"] == 2

        r_det = await client.get(
            f"/api/v1/live-schedules/{sched_code}",
            headers={"Authorization": f"Bearer {_tok(ops_user)}"},
        )
        assert r_det.status_code == 200
        for forbidden in ("unit_cost_price", "settlement_terms_json", "188.50", "deposit_pct"):
            assert forbidden not in r_det.text
            assert forbidden not in r_sub.text


@pytest.mark.asyncio
async def test_live_schedule_promotion_paused_42211_and_welfare_price_guard(
    rolled_back_session: AsyncSession,
    clean_redis_dev013: None,
) -> None:
    prod_head = _make_user("phead", "李商主", "PROD", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    rolled_back_session.add(prod_head)
    await rolled_back_session.flush()

    now = datetime.now(SHANGHAI_TZ)
    live_start = (now + timedelta(days=2)).replace(microsecond=0)
    deadline = (now + timedelta(days=1)).replace(microsecond=0)
    suffix = uuid.uuid4().hex[:5].upper()

    spu_paused = await _seed_spu_with_sku_and_inv(
        rolled_back_session,
        spu_code=f"SPU-PZ-{suffix}",
        spu_name="ERP异常暂停推广款",
        actor_id=prod_head.id,
        promotion_paused=True,
        raw_stock_qty=50,
    )
    spu_welfare_ok = await _seed_spu_with_sku_and_inv(
        rolled_back_session,
        spu_code=f"SPU-WF-{suffix}",
        spu_name="有效福利款大衣",
        actor_id=prod_head.id,
        promo_floor_price=Decimal("1299.00"),
        welfare_registered=True,
        welfare_price=Decimal("999.00"),
        welfare_valid_until=now + timedelta(days=5),
        raw_stock_qty=50,
    )
    spu_welfare_exp = await _seed_spu_with_sku_and_inv(
        rolled_back_session,
        spu_code=f"SPU-WX-{suffix}",
        spu_name="过期福利款大衣",
        actor_id=prod_head.id,
        promo_floor_price=Decimal("1299.00"),
        welfare_registered=True,
        welfare_price=Decimal("999.00"),
        welfare_valid_until=now - timedelta(hours=2),
        raw_stock_qty=50,
    )
    spu_neg_stock = await _seed_spu_with_sku_and_inv(
        rolled_back_session,
        spu_code=f"SPU-NG-{suffix}",
        spu_name="负可售库存池款",
        actor_id=prod_head.id,
        raw_stock_qty=-15,  # Clamped to 0!
    )

    sched_paused = f"LIVE-PZ-{suffix}"
    sched_welfare = f"LIVE-WF-{suffix}"
    app = _app_with_session(rolled_back_session)
    headers = {"Authorization": f"Bearer {_tok(prod_head)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Hard gate: promotion_paused=True -> HTTP 422 / 42211, ZERO rows inserted
        r_pz = await client.post(
            "/api/v1/live-schedules/submit-and-audit",
            headers={**headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())},
            json={
                "action": "SUBMIT_CHECK",
                "schedule_code": sched_paused,
                "live_start_at": live_start.isoformat(),
                "submit_deadline": deadline.isoformat(),
                "items": [
                    {
                        "spu_code": spu_paused.spu_code,
                        "live_planned_price": "1199.00",
                        "planned_stock_qty": 10,
                        "handcard_selling_points": "绵羊毛桑蚕丝大衣",
                        "supplier_weekly_capacity": 200,
                    },
                    {
                        "spu_code": spu_welfare_ok.spu_code,
                        "live_planned_price": "999.00",
                        "planned_stock_qty": 10,
                        "handcard_selling_points": "绵羊毛桑蚕丝大衣",
                        "supplier_weekly_capacity": 200,
                    },
                ],
            },
        )
        assert r_pz.status_code == 422
        assert r_pz.json()["code"] == 42211
        assert spu_paused.spu_code in r_pz.json()["data"]["paused_spu_codes"]

        persisted_pz = (
            await rolled_back_session.execute(
                select(ProdLiveScheduleItem).where(
                    ProdLiveScheduleItem.schedule_code == sched_paused
                )
            )
        ).scalars().all()
        assert len(persisted_pz) == 0

        # 2. Valid welfare passes HEAD_AUDIT; expired welfare & negative-stock rejected
        r_wf = await client.post(
            "/api/v1/live-schedules/submit-and-audit",
            headers={**headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())},
            json={
                "action": "HEAD_AUDIT",
                "schedule_code": sched_welfare,
                "live_start_at": live_start.isoformat(),
                "submit_deadline": deadline.isoformat(),
                "items": [
                    {
                        "spu_code": spu_welfare_ok.spu_code,
                        "live_planned_price": "999.00",
                        "planned_stock_qty": 20,
                        "handcard_selling_points": "85%绵羊毛+15%桑蚕丝限时福利价",
                        "supplier_weekly_capacity": 300,
                    },
                    {
                        "spu_code": spu_welfare_exp.spu_code,
                        "live_planned_price": "999.00",
                        "planned_stock_qty": 20,
                        "handcard_selling_points": "85%绵羊毛+15%桑蚕丝大衣",
                        "supplier_weekly_capacity": 300,
                    },
                    {
                        "spu_code": spu_neg_stock.spu_code,
                        "live_planned_price": "1199.00",
                        "planned_stock_qty": 5,
                        "handcard_selling_points": "85%绵羊毛+15%桑蚕丝大衣",
                        "supplier_weekly_capacity": 300,
                    },
                ],
            },
        )
        assert r_wf.status_code == 200, r_wf.text
        wf_data = r_wf.json()["data"]
        assert wf_data["passed_spus"] == [spu_welfare_ok.spu_code]
        assert wf_data["approved_count"] == 1
        rej_by_spu = {r["spu_code"]: r for r in wf_data["rejected_spus"]}
        assert any("低于价格台账核准底价" in m for m in rej_by_spu[spu_welfare_exp.spu_code]["reject_reasons"])
        assert any("可售库存池(0件)" in m for m in rej_by_spu[spu_neg_stock.spu_code]["reject_reasons"])


@pytest.mark.asyncio
async def test_live_schedule_deadline_patrol_optimistic_lock_40901_and_idempotency(
    rolled_back_session: AsyncSession,
    clean_redis_dev013: None,
) -> None:
    prod_spec = _make_user("prod", "张商品", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    prod_head = _make_user("phead", "李商主", "PROD", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    rolled_back_session.add_all([prod_spec, prod_head])
    await rolled_back_session.flush()

    now = datetime.now(SHANGHAI_TZ)
    suffix = uuid.uuid4().hex[:5].upper()
    spu = await _seed_spu_with_sku_and_inv(
        rolled_back_session,
        spu_code=f"SPU-DL-{suffix}",
        spu_name="截止巡检测试款",
        actor_id=prod_spec.id,
        raw_stock_qty=100,
    )

    sched_code = f"LIVE-DL-{suffix}"
    overdue_item = ProdLiveScheduleItem(
        schedule_code=sched_code,
        channel_code="DOUYIN",
        live_start_at=now + timedelta(hours=12),
        submit_deadline=now - timedelta(minutes=15),  # Already past deadline!
        spu_id=spu.id,
        live_planned_price=Decimal("1199.00"),
        planned_stock_qty=30,
        handcard_selling_points="85%绵羊毛+15%桑蚕丝经典款",
        supplier_weekly_capacity=400,
        field_completion_rate=100,
        audit_status="FILLING",
        created_by=prod_spec.id,
        updated_by=prod_spec.id,
    )
    rolled_back_session.add(overdue_item)
    await rolled_back_session.flush()

    # 1. Celery deadline patrol sweeps overdue FILLING item -> RETURNED_FIX + CHK-054 (idempotent!)
    res1 = await run_live_schedule_deadline_patrol_job(rolled_back_session, now=now)
    assert res1["status"] == "COMPLETED"
    assert spu.spu_code in res1["rejected_spus"]
    assert len(res1["tickets"]) == 1
    first_ticket_no = res1["tickets"][0]

    await rolled_back_session.refresh(overdue_item)
    assert overdue_item.audit_status == "RETURNED_FIX"

    res2 = await run_live_schedule_deadline_patrol_job(rolled_back_session, now=now)
    assert res2["status"] == "COMPLETED"
    assert res2["tickets"] == [first_ticket_no]  # Anti-storm UPSERT deduplication!
    tkt = (
        await rolled_back_session.execute(
            select(GovAlertTicket).where(GovAlertTicket.ticket_no == first_ticket_no)
        )
    ).scalar_one()
    assert tkt.hit_count == 2

    app = _app_with_session(rolled_back_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 2. Head approves late remediated item with allow_late_override=True + Idempotency replay
        idem_key = str(uuid.uuid4())
        payload = {
            "action": "HEAD_AUDIT",
            "schedule_code": sched_code,
            "allow_late_override": True,
            "items": [
                {
                    "spu_code": spu.spu_code,
                    "live_planned_price": "1199.00",
                    "planned_stock_qty": 30,
                    "handcard_selling_points": "85%绵羊毛+15%桑蚕丝经典款",
                    "supplier_weekly_capacity": 400,
                    "version": overdue_item.version,
                }
            ],
        }
        r_ok = await client.post(
            "/api/v1/live-schedules/submit-and-audit",
            headers={"Authorization": f"Bearer {_tok(prod_head)}", IDEMPOTENCY_HEADER: idem_key},
            json=payload,
        )
        assert r_ok.status_code == 200, r_ok.text
        assert r_ok.json()["data"]["approved_count"] == 1
        assert r_ok.headers.get(REPLAY_HEADER) == "false"

        r_replay = await client.post(
            "/api/v1/live-schedules/submit-and-audit",
            headers={"Authorization": f"Bearer {_tok(prod_head)}", IDEMPOTENCY_HEADER: idem_key},
            json=payload,
        )
        assert r_replay.status_code == 200
        assert r_replay.headers.get(REPLAY_HEADER) == "true"

        # 3. Stale optimistic lock version -> HTTP 409 / 40901
        r_stale = await client.post(
            "/api/v1/live-schedules/submit-and-audit",
            headers={
                "Authorization": f"Bearer {_tok(prod_spec)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={
                "action": "SUBMIT_CHECK",
                "schedule_code": sched_code,
                "items": [
                    {
                        "spu_code": spu.spu_code,
                        "live_planned_price": "1249.00",
                        "planned_stock_qty": 25,
                        "handcard_selling_points": "85%绵羊毛+15%桑蚕丝经典款",
                        "supplier_weekly_capacity": 400,
                        "version": 1,  # Stale! Current version is >= 2
                    }
                ],
            },
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901


@pytest.mark.asyncio
async def test_live_schedule_rbac_enforcement_and_audit_trail(
    rolled_back_session: AsyncSession,
    clean_redis_dev013: None,
) -> None:
    prod_spec = _make_user("prod", "张商品", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    ops = _make_user("ops", "周运营", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    gm = _make_user("gm", "王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    designer = _make_user("des", "吴设计", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    cs_spec = _make_user("cs", "林客服", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    admin = _make_user("adm", "系管", "IT", "ADMIN", [RoleCode.ROLE_SYS_ADMIN])
    rolled_back_session.add_all([prod_spec, ops, gm, designer, cs_spec, admin])
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Unauthenticated -> 401 / 40101
        r_unauth = await client.get("/api/v1/live-schedules")
        assert r_unauth.status_code == 401
        assert r_unauth.json()["code"] == 40101

        # 2. ROLE_PROD_SPEC & ROLE_OPS_CHANNEL blocked from HEAD_AUDIT (403 / 40301 + audit)
        for non_auditor in (prod_spec, ops):
            r_no_audit = await client.post(
                "/api/v1/live-schedules/submit-and-audit",
                headers={
                    "Authorization": f"Bearer {_tok(non_auditor)}",
                    IDEMPOTENCY_HEADER: str(uuid.uuid4()),
                },
                json={"action": "HEAD_AUDIT", "schedule_code": "LIVE-DY-RBAC1"},
            )
            assert r_no_audit.status_code == 403
            assert r_no_audit.json()["code"] == 40301

        # 3. ROLE_DESIGNER, ROLE_CS_SPEC, ROLE_SYS_ADMIN blocked from GET & POST (403 / 40301)
        for blocked in (designer, cs_spec, admin):
            r_get = await client.get(
                "/api/v1/live-schedules",
                headers={"Authorization": f"Bearer {_tok(blocked)}"},
            )
            assert r_get.status_code == 403
            assert r_get.json()["code"] == 40301

            r_post = await client.post(
                "/api/v1/live-schedules/submit-and-audit",
                headers={
                    "Authorization": f"Bearer {_tok(blocked)}",
                    IDEMPOTENCY_HEADER: str(uuid.uuid4()),
                },
                json={"action": "SUBMIT_CHECK", "schedule_code": "LIVE-DY-RBAC2"},
            )
            assert r_post.status_code == 403
            assert r_post.json()["code"] == 40301

        # 4. ROLE_GM allowed GET and DEADLINE_PATROL
        r_gm_get = await client.get(
            "/api/v1/live-schedules",
            headers={"Authorization": f"Bearer {_tok(gm)}"},
        )
        assert r_gm_get.status_code == 200

        r_gm_patrol = await client.post(
            "/api/v1/live-schedules/submit-and-audit",
            headers={
                "Authorization": f"Bearer {_tok(gm)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={"action": "DEADLINE_PATROL"},
        )
        assert r_gm_patrol.status_code == 200

        audit_rows = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(
                    GovAuditLog.action_code == "RBAC_FORBIDDEN",
                    GovAuditLog.operator_id == prod_spec.id,
                )
            )
        ).scalars().all()
        assert len(audit_rows) >= 1
