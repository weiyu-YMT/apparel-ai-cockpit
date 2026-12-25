"""Live PG16 + Redis tests for API-013 supplier onboarding/CHK-NEW1 & API-015/016 sample borrow/CHK-NEW2."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.idempotency import IDEMPOTENCY_HEADER
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.base import Base
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.product import ProdSampleGarment, ProdSampleLoanLog, ProdSpuMaster
from app.models.supplier import SupSupplierProfile
from app.schemas.sample import SampleLoanAndPatrolRequest
from app.services.sample_service import execute_sample_loan_or_patrol
from app.tasks.supplier_sample_tasks import (
    SAMPLE_OVERDUE_LOCK_NAME,
    WEEKLY_SUPPLIER_LOCK_NAME,
    run_sample_overdue_patrol_job,
    run_weekly_supplier_patrol_job,
)

TEMP_SAMPLE_CONC_DB = "test_dev010_sample_conc"


def _replace_db_name(db_url: str, db_name: str) -> str:
    parsed = urlsplit(db_url)
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{db_name}", parsed.query, parsed.fragment))


@pytest.fixture
async def clean_dev010_redis() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys_to_del = [
        RedisKeys.RULES_ALL_ACTIVE,
        RedisKeys.job_lock_key(SAMPLE_OVERDUE_LOCK_NAME),
        RedisKeys.job_lock_key(WEEKLY_SUPPLIER_LOCK_NAME),
    ]
    for pattern in ("idem:API-013*", "idem:API-015*", "idem:API-016*"):
        keys_to_del.extend([k async for k in client.scan_iter(match=pattern)])
    if keys_to_del:
        await client.delete(*keys_to_del)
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


@pytest.mark.integration
async def test_api_013_tc015_supplier_7item_40903_rule036_and_weekly_chk_new1(
    clean_dev010_redis: None,
    rolled_back_session: AsyncSession,
) -> None:
    """TC-015: 7-item completeness, expired license, 40903 credit code, RULE-036 strip/preserve & CHK-NEW1."""
    proc_spec = _make_user("proc", "赵采购", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    prod_spec = _make_user("prod", "张商品", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    gm = _make_user("gm", "王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    rolled_back_session.add_all([proc_spec, prod_spec, gm])
    await rolled_back_session.flush()

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    valid_expire = (date.today() + timedelta(days=365)).isoformat()
    expired_date = (date.today() - timedelta(days=5)).isoformat()

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Incomplete new supplier SUP-NEW-05 (missing license & settlement terms -> INCOMPLETE_WARNING + CHK-NEW1)
        r_inc = await client.post(
            "/api/v1/suppliers/save-and-patrol",
            json={
                "mode": "SAVE_ONE",
                "supplier_code": "SUP-NEW-05",
                "supplier_name": "杭州新锐制衣厂",
                "supplier_type": "NEW",
                "credit_code": "91330100MA2ABCDE1X",
                "main_category": "毛呢大衣",
                "weekly_capacity_qty": 500,
                "standard_lead_days": 7,
                "qc_contact_info": "李质检 13800001111",
            },
            headers={"Authorization": f"Bearer {_tok(proc_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_inc.status_code == 200
        d_inc = r_inc.json()["data"]
        assert d_inc["status"] == "INCOMPLETE_WARNING"
        assert d_inc["completeness_rate"] == 71  # 5 / 7 = 71.43 -> 71
        assert len(d_inc["missing_fields"]) == 2
        assert d_inc["alert_ticket_no"] is not None

        # 2. Complete active supplier SUP-HZ-019 (7/7 -> ACTIVE 100%) with sensitive settlement_terms_json
        r_act = await client.post(
            "/api/v1/suppliers/save-and-patrol",
            json={
                "mode": "SAVE_ONE",
                "supplier_code": "SUP-HZ-019",
                "supplier_name": "杭州锦绣服饰有限公司",
                "supplier_type": "EXISTING",
                "credit_code": "91330100MA2XYT998K",
                "license_url": ["https://oss/biz-assets/license-019.pdf"],
                "license_expire_date": valid_expire,
                "main_category": "双面呢大衣",
                "weekly_capacity_qty": 800,
                "standard_lead_days": 7,
                "settlement_terms_json": {"pay_type": "月结30天", "rebate_pct": "3.5"},
                "qc_contact_info": "陈品控 13900002222",
            },
            headers={"Authorization": f"Bearer {_tok(proc_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_act.status_code == 200
        d_act = r_act.json()["data"]
        assert d_act["status"] == "ACTIVE"
        assert d_act["completeness_rate"] == 100
        assert d_act["profile"]["settlement_terms_json"]["pay_type"] == "月结30天"

        # 3. Duplicate credit_code -> HTTP 409 / 40903
        r_dup = await client.post(
            "/api/v1/suppliers/save-and-patrol",
            json={
                "mode": "SAVE_ONE",
                "supplier_code": "SUP-HZ-999",
                "supplier_name": "重复信用码厂",
                "credit_code": "91330100MA2XYT998K",
            },
            headers={"Authorization": f"Bearer {_tok(proc_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_dup.status_code == 409
        assert r_dup.json()["code"] == 40903

        # 4. RULE-036: ROLE_PROD_SPEC reading detail has settlement_terms_json physically stripped!
        r_prod_read = await client.get(
            "/api/v1/suppliers/SUP-HZ-019",
            headers={"Authorization": f"Bearer {_tok(prod_spec)}"},
        )
        assert r_prod_read.status_code == 200
        assert "settlement_terms_json" not in r_prod_read.json()["data"]
        assert "月结30天" not in r_prod_read.text

        # GM retains settlement_terms_json
        r_gm_read = await client.get(
            "/api/v1/suppliers/SUP-HZ-019",
            headers={"Authorization": f"Bearer {_tok(gm)}"},
        )
        assert r_gm_read.status_code == 200
        assert r_gm_read.json()["data"]["settlement_terms_json"]["pay_type"] == "月结30天"

        # 5. RULE-036 write protection: ROLE_PROD_SPEC edits SUP-HZ-019 without settlement_terms_json -> preserved!
        r_prod_edit = await client.post(
            "/api/v1/suppliers/save-and-patrol",
            json={
                "mode": "SAVE_ONE",
                "supplier_id": d_act["supplier_id"],
                "version": 1,
                "supplier_code": "SUP-HZ-019",
                "supplier_name": "杭州锦绣服饰有限公司",
                "supplier_type": "EXISTING",
                "weekly_capacity_qty": 900,
                "standard_lead_days": 7,
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_prod_edit.status_code == 200
        assert "月结30天" not in r_prod_edit.text
        sup_db = (
            await rolled_back_session.execute(
                select(SupSupplierProfile).where(SupSupplierProfile.supplier_code == "SUP-HZ-019")
            )
        ).scalar_one()
        assert sup_db.settlement_terms_json == {"pay_type": "月结30天", "rebate_pct": "3.5"}
        assert sup_db.weekly_capacity_qty == 900
        assert sup_db.profile_status == "ACTIVE"

        # 6. Simulate license expiration on SUP-HZ-019 -> WEEKLY_PATROL flags INCOMPLETE_WARNING + CHK-NEW1!
        sup_db.license_expire_date = date.fromisoformat(expired_date)
        await rolled_back_session.flush()

        r_patrol = await client.post(
            "/api/v1/suppliers/save-and-patrol",
            json={"mode": "WEEKLY_PATROL"},
            headers={"Authorization": f"Bearer {_tok(proc_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_patrol.status_code == 200
        d_pat = r_patrol.json()["data"]
        assert d_pat["checked_count"] == 2
        warn_codes = {w["supplier_code"] for w in d_pat["warning_items"]}
        assert warn_codes == {"SUP-NEW-05", "SUP-HZ-019"}

        chk_new1_tickets = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(
                    GovAlertTicket.rule_code == "CHK-NEW1",
                    GovAlertTicket.target_entity_key.in_(["SUP-NEW-05", "SUP-HZ-019"]),
                )
            )
        ).scalars().all()
        assert len(chk_new1_tickets) == 2
        assert all(t.severity_level == "MEDIUM" for t in chk_new1_tickets)

    # Weekly supplier patrol job lock check
    redis_client = get_redis()
    job_res = await run_weekly_supplier_patrol_job(rolled_back_session, redis_client=redis_client)
    assert job_res["status"] == "COMPLETED"
    assert await redis_client.exists(RedisKeys.job_lock_key(WEEKLY_SUPPLIER_LOCK_NAME)) == 0


@pytest.mark.integration
async def test_api_015_016_tc017_sample_lifecycle_damaged_24h_chk_new2_and_job002(
    clean_dev010_redis: None,
    rolled_back_session: AsyncSession,
) -> None:
    """TC-017: Inbound 40904, QR payload, append-only loan logs, damaged >24h -> CHK-NEW2 & JOB-002."""
    prod_spec = _make_user("prod", "张商品", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    designer = _make_user("des", "拍摄师A", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    ops = _make_user("ops", "直播运营B", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    rolled_back_session.add_all([prod_spec, designer, ops])
    await rolled_back_session.flush()

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Inbound sample garment SMP-202612-0088-1
        r_in = await client.post(
            "/api/v1/samples",
            json={
                "sample_code": "SMP-202612-0088-1",
                "temp_style_name": "桑蚕丝双面呢大衣 驼色 M",
                "storage_zone": "A区-03架",
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_in.status_code == 200
        d_in = r_in.json()["data"]
        assert d_in["sample_code"] == "SMP-202612-0088-1"
        assert d_in["status"] == "IN_LIBRARY"
        assert "SMP-202612-0088-1" in d_in["qr_label_payload"]

        # Duplicate sample_code -> HTTP 409 / 40904
        r_dup = await client.post(
            "/api/v1/samples",
            json={"sample_code": "SMP-202612-0088-1", "temp_style_name": "重复样衣"},
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_dup.status_code == 409
        assert r_dup.json()["code"] == 40904

        # 2. Designer borrows for SHOOTING -> PENDING_SHOOTING; Ops attempting borrow gets 409 / 40905!
        r_bor = await client.post(
            "/api/v1/samples/loan-and-patrol",
            json={
                "action": "BORROW",
                "sample_code": "SMP-202612-0088-1",
                "borrower_user_id": designer.id,
                "purpose": "SHOOTING",
                "remark": "棚拍白底图",
            },
            headers={"Authorization": f"Bearer {_tok(designer)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_bor.status_code == 200
        assert r_bor.json()["data"]["current_status"] == "PENDING_SHOOTING"

        r_bor2 = await client.post(
            "/api/v1/samples/loan-and-patrol",
            json={
                "action": "BORROW",
                "sample_code": "SMP-202612-0088-1",
                "borrower_user_id": ops.id,
                "purpose": "LIVE",
            },
            headers={"Authorization": f"Bearer {_tok(ops)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_bor2.status_code == 409
        assert r_bor2.json()["code"] == 40905
        assert r_bor2.json()["data"]["current_holder_name"] == "拍摄师A"

        # 3. Return intact -> IN_LIBRARY, then report DAMAGED -> DAMAGED
        r_ret = await client.post(
            "/api/v1/samples/loan-and-patrol",
            json={"action": "RETURN_OK", "sample_code": "SMP-202612-0088-1", "remark": "拍摄完毕完好归还"},
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_ret.status_code == 200
        assert r_ret.json()["data"]["current_status"] == "IN_LIBRARY"

        r_dmg = await client.post(
            "/api/v1/samples/loan-and-patrol",
            json={
                "action": "REPORT_ABNORMAL",
                "sample_code": "SMP-202612-0088-1",
                "abnormal_status": "DAMAGED",
                "remark": "领口勾丝破损待追责",
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_dmg.status_code == 200
        assert r_dmg.json()["data"]["current_status"] == "DAMAGED"

        # Verify detail & append-only loan logs (INBOUND, BORROW, RETURN, REPORT_DAMAGE = 4 rows)
        r_det = await client.get(
            "/api/v1/samples/SMP-202612-0088-1",
            headers={"Authorization": f"Bearer {_tok(designer)}"},
        )
        assert r_det.status_code == 200
        actions = [log["action_type"] for log in r_det.json()["data"]["loan_logs"]]
        assert set(actions) == {"INBOUND", "BORROW", "RETURN", "REPORT_DAMAGE"}
        assert len(actions) == 4

        # Verify ledger list + stats counters
        r_list = await client.get(
            "/api/v1/samples?abnormal_only=true",
            headers={"Authorization": f"Bearer {_tok(designer)}"},
        )
        assert r_list.status_code == 200
        assert r_list.json()["data"]["total"] == 1
        assert r_list.json()["data"]["stats"]["abnormal_count"] == 1

    # 4. Simulate 25 hours elapsed with no follow-up -> JOB-002 escalates to CHK-NEW2 (100% DoD!)
    sample_row = (
        await rolled_back_session.execute(
            select(ProdSampleGarment).where(ProdSampleGarment.sample_code == "SMP-202612-0088-1")
        )
    ).scalar_one()
    sample_row.abnormal_detected_at = datetime.now(SHANGHAI_TZ) - timedelta(hours=25)
    await rolled_back_session.flush()

    redis_client = get_redis()
    job_res = await run_sample_overdue_patrol_job(
        rolled_back_session,
        redis_client=redis_client,
        now=datetime.now(SHANGHAI_TZ),
    )
    assert job_res["status"] == "COMPLETED"
    assert job_res["escalated_sample_codes"] == ["SMP-202612-0088-1"]
    assert len(job_res["escalated_tickets"]) == 1

    await rolled_back_session.refresh(sample_row)
    assert sample_row.escalated_to_head is True

    chk_new2 = (
        await rolled_back_session.execute(
            select(GovAlertTicket).where(
                GovAlertTicket.rule_code == "CHK-NEW2",
                GovAlertTicket.target_entity_key == "SMP-202612-0088-1",
            )
        )
    ).scalar_one()
    assert chk_new2.severity_level == "LOW"
    assert chk_new2.dept_name == "商品组"

    # Re-running JOB-002 immediately does NOT duplicate-escalate (escalated_to_head=True guard)
    job_res2 = await run_sample_overdue_patrol_job(
        rolled_back_session,
        redis_client=redis_client,
        now=datetime.now(SHANGHAI_TZ),
    )
    assert job_res2["escalated_tickets"] == []
    assert await redis_client.exists(RedisKeys.job_lock_key(SAMPLE_OVERDUE_LOCK_NAME)) == 0

    # Lock guard when already held
    lock_key = RedisKeys.job_lock_key(SAMPLE_OVERDUE_LOCK_NAME)
    await redis_client.set(lock_key, "other-worker", ex=60)
    locked_res = await run_sample_overdue_patrol_job(rolled_back_session, redis_client=redis_client)
    assert locked_res["status"] == "SKIPPED_LOCKED"


@pytest.mark.integration
async def test_api_016_true_multi_connection_concurrent_borrow_returns_40905() -> None:
    """DEV-010 DoD: True 2-connection PG16 FOR UPDATE concurrent borrow -> 1 wins, 2nd gets 409 / 40905."""
    settings = get_settings()
    maint_url = _replace_db_name(settings.DATABASE_ADMIN_URL, "postgres")
    temp_admin_url = _replace_db_name(settings.DATABASE_ADMIN_URL, TEMP_SAMPLE_CONC_DB)
    temp_app_url = _replace_db_name(settings.DATABASE_APP_URL, TEMP_SAMPLE_CONC_DB)

    maint_engine = create_async_engine(maint_url, isolation_level="AUTOCOMMIT")
    admin_engine = None
    app_engine = None
    try:
        async with maint_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": TEMP_SAMPLE_CONC_DB},
            )
            await conn.execute(text(f"DROP DATABASE IF EXISTS {TEMP_SAMPLE_CONC_DB}"))
            await conn.execute(text(f"CREATE DATABASE {TEMP_SAMPLE_CONC_DB}"))

        admin_engine = create_async_engine(temp_admin_url)
        needed_tables = [
            SysUser.__table__,
            SupSupplierProfile.__table__,
            ProdSpuMaster.__table__,
            ProdSampleGarment.__table__,
            ProdSampleLoanLog.__table__,
            GovAuditLog.__table__,
        ]
        async with admin_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=needed_tables)
            for grant_sql in (
                "GRANT USAGE ON SCHEMA public TO app_rw_user",
                "GRANT SELECT, INSERT, UPDATE ON sys_user TO app_rw_user",
                "GRANT SELECT, INSERT, UPDATE ON prod_sample_garment TO app_rw_user",
                "GRANT SELECT, INSERT ON prod_sample_loan_log TO app_rw_user",
                "GRANT SELECT, INSERT ON gov_audit_log TO app_rw_user",
                "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_rw_user",
            ):
                await conn.execute(text(grant_sql))

        app_engine = create_async_engine(temp_app_url, pool_size=6, max_overflow=2)
        session_factory = async_sessionmaker(
            bind=app_engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

        # Seed Photographer A, Livestream Ops B, and 1 IN_LIBRARY sample garment
        async with session_factory() as seed_sess:
            user_a = _make_user("photo_a", "拍摄师A", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
            user_b = _make_user("live_b", "直播运营B", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
            sample = ProdSampleGarment(
                sample_code="SMP-CONC-001",
                temp_style_name="并发抢借测试样衣",
                storage_zone="A区-01",
                sample_status="IN_LIBRARY",
            )
            seed_sess.add_all([user_a, user_b, sample])
            await seed_sess.commit()
            ctx_a = build_user_context(user_a)
            ctx_b = build_user_context(user_b)

        async def _attempt_borrow(ctx: Any, purpose: str) -> tuple[str, int, str]:
            async with session_factory() as sess:
                try:
                    res = await execute_sample_loan_or_patrol(
                        sess,
                        ctx,
                        SampleLoanAndPatrolRequest(
                            action="BORROW",
                            sample_code="SMP-CONC-001",
                            borrower_user_id=ctx.user_id,
                            purpose=purpose,  # type: ignore[arg-type]
                        ),
                    )
                    return ("OK", 200, res.current_holder_name or "")
                except Exception as exc:
                    code = getattr(exc, "code", 50001)
                    holder = str((getattr(exc, "data", None) or {}).get("current_holder_name", ""))
                    return ("ERR", int(code), holder)

        r_a, r_b = await asyncio.gather(
            _attempt_borrow(ctx_a, "SHOOTING"),
            _attempt_borrow(ctx_b, "LIVE"),
        )
        results = [r_a, r_b]
        winners = [r for r in results if r[0] == "OK"]
        losers = [r for r in results if r[0] == "ERR"]
        assert len(winners) == 1
        assert len(losers) == 1
        assert losers[0][1] == 40905
        assert losers[0][2] == winners[0][2]  # Loser sees winner's real name!

        # Verify strictly 1 BORROW row in append-only prod_sample_loan_log
        async with session_factory() as verify_sess:
            borrow_cnt = (
                await verify_sess.execute(
                    select(func.count())
                    .select_from(ProdSampleLoanLog)
                    .where(ProdSampleLoanLog.action_type == "BORROW")
                )
            ).scalar_one()
            assert borrow_cnt == 1
    finally:
        if app_engine is not None:
            await app_engine.dispose()
        if admin_engine is not None:
            await admin_engine.dispose()
        async with maint_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": TEMP_SAMPLE_CONC_DB},
            )
            await conn.execute(text(f"DROP DATABASE IF EXISTS {TEMP_SAMPLE_CONC_DB}"))
        await maint_engine.dispose()
