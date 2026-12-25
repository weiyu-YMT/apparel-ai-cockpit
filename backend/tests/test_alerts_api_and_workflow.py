"""End-to-end API-003, API-004, and API-008 workflow, RBAC/DataScope, SoD & RULE-036 tests."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.wecom_notifier import WeComNotifier
from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.desensitize import COST_SENSITIVE_KEYS
from app.core.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.customer_service import CsScriptAndQcReview
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.rules.alert_engine import AlertEngine


@pytest.fixture
async def clean_redis_dev006() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys_to_del = [RedisKeys.RULES_ALL_ACTIVE]
    for pattern in ("idem:API-004:*", "idem:API-008:*"):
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


def _token_for(user: SysUser) -> str:
    tok, _ = create_access_token(build_user_context(user))
    return tok


def _app_with_session(session: AsyncSession) -> Any:
    app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db_session] = _override_db
    return app


@pytest.mark.integration
async def test_api_003_pagination_sorting_filters_datascope_and_rule036_stripping(
    clean_redis_dev006: None,
    rolled_back_session: AsyncSession,
) -> None:
    """API-003 verifies Red->Yellow->Blue sort, filters, 40001 invalid enum, DataScope & RULE-036."""
    gm = _make_user("gm", "王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    vis_head = _make_user("vis_h", "陈主管", "VISUAL", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    designer = _make_user("des", "李四", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    ops_emp = _make_user("ops", "张运营", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    warehouse = _make_user("wh", "刘仓管", "WAREHOUSE", "EMPLOYEE", [RoleCode.ROLE_WAREHOUSE_QC])
    rolled_back_session.add_all([gm, vis_head, designer, ops_emp, warehouse])
    await rolled_back_session.flush()

    now = datetime(2026, 12, 24, 14, 0, 0, tzinfo=SHANGHAI_TZ)
    # 1. LOW (VISUAL, assigned to designer)
    t_low = await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-019",
        target_entity_type="SPU",
        target_entity_key="SPU-2026AW-088",
        error_summary="详情页尺码表缺少XL栏",
        assignee_user_id=designer.id,
        ai_evidence_snapshot={
            "missing_size": "XL",
            "unit_cost_price": "320.00",
            "settlement_terms_json": {"net_days": 30},
        },
        now=now,
    )
    # 2. MEDIUM (OPS, assigned to ops_emp)
    t_med = await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-006",
        target_entity_type="SKU",
        target_entity_key="SKU-2026AW-088-C01-M",
        error_summary="天猫渠道可售库存10件低于安全线15件",
        assignee_user_id=ops_emp.id,
        now=now,
    )
    # 3. HIGH (VISUAL, assigned to designer)
    t_high = await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-021",
        target_entity_type="SPU",
        target_entity_key="SPU-2026AW-088",
        error_summary="详情页写100%纯羊毛与吊牌85%绵羊毛不符",
        assignee_user_id=designer.id,
        ai_evidence_snapshot={"unit_cost_price": "320.00", "ocr_text": "100%纯羊毛"},
        now=now,
    )
    # 4. MEDIUM (CS CHK-036 notifying 后道仓管)
    t_qc = await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-036",
        target_entity_type="QC_DEFECT",
        target_entity_key="QC-202612-052",
        error_summary="SPU-052侧缝开线高频次品缺标准话术",
        assignee_user_id=ops_emp.id,
        now=now,
    )

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # GM sees all 4 in strict HIGH -> MEDIUM -> LOW order + retains authorized cost fields
        r_gm = await client.get(
            "/api/v1/alerts",
            headers={"Authorization": f"Bearer {_token_for(gm)}"},
        )
        assert r_gm.status_code == 200
        gm_data = r_gm.json()["data"]
        assert gm_data["total"] == 4
        severities = [rec["severity_level"] for rec in gm_data["records"]]
        assert severities == ["HIGH", "MEDIUM", "MEDIUM", "LOW"]
        high_rec = gm_data["records"][0]
        assert high_rec["ticket_no"] == t_high.ticket_no
        assert high_rec["orig_no"] == "21"
        assert high_rec["resp_user_name"] == "李四"
        assert high_rec["ai_evidence_snapshot_json"]["unit_cost_price"] == "320.00"

        # Pagination + filter by dept_code=VISUAL & severity=HIGH
        r_filter = await client.get(
            "/api/v1/alerts?dept_code=VISUAL&severity=HIGH&page=1&page_size=2",
            headers={"Authorization": f"Bearer {_token_for(gm)}"},
        )
        assert r_filter.status_code == 200
        assert r_filter.json()["data"]["total"] == 1
        assert r_filter.json()["data"]["records"][0]["rule_code"] == "CHK-021"

        # Invalid enum -> HTTP 422 / 40001
        r_bad = await client.get(
            "/api/v1/alerts?severity=CRITICAL",
            headers={"Authorization": f"Bearer {_token_for(gm)}"},
        )
        assert r_bad.status_code == 422
        assert r_bad.json()["code"] == 40001

        # Designer sees ONLY own 2 tickets AND ZERO cost leakage (RULE-036)
        r_des = await client.get(
            "/api/v1/alerts",
            headers={"Authorization": f"Bearer {_token_for(designer)}"},
        )
        assert r_des.status_code == 200
        assert "320.00" not in r_des.text
        des_records = r_des.json()["data"]["records"]
        assert {rec["ticket_no"] for rec in des_records} == {t_high.ticket_no, t_low.ticket_no}
        for rec in des_records:
            for cost_key in COST_SENSITIVE_KEYS:
                assert cost_key not in rec["ai_evidence_snapshot_json"]

        # Designer attempting detail access on OPS ticket -> 403 / 40301
        r_des_403 = await client.get(
            f"/api/v1/alerts/{t_med.ticket_no}",
            headers={"Authorization": f"Bearer {_token_for(designer)}"},
        )
        assert r_des_403.status_code == 403
        assert r_des_403.json()["code"] == 40301

        # VISUAL DeptHead sees VISUAL tickets (2)
        r_vh = await client.get(
            "/api/v1/alerts",
            headers={"Authorization": f"Bearer {_token_for(vis_head)}"},
        )
        assert r_vh.status_code == 200
        assert {rec["ticket_no"] for rec in r_vh.json()["data"]["records"]} == {
            t_high.ticket_no,
            t_low.ticket_no,
        }

        # WarehouseQC sees CHK-036 ticket notifying 后道仓管
        r_wh = await client.get(
            "/api/v1/alerts",
            headers={"Authorization": f"Bearer {_token_for(warehouse)}"},
        )
        assert r_wh.status_code == 200
        assert {rec["ticket_no"] for rec in r_wh.json()["data"]["records"]} == {t_qc.ticket_no}


@pytest.mark.integration
async def test_api_004_supervise_gm_dept_head_idempotency_40901_42201_and_wecom(
    clean_redis_dev006: None,
    rolled_back_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """API-004 verifies GM/DeptHead scope, WeCom dispatch, Idempotency-Key, 40901 & 42201."""
    gm = _make_user("gm", "王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    vis_head = _make_user("vis_h", "陈主管", "VISUAL", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    ops_head = _make_user("ops_h", "赵主管", "OPS", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    designer = _make_user("des", "李四", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add_all([gm, vis_head, ops_head, designer])
    await rolled_back_session.flush()

    now = datetime.now(SHANGHAI_TZ)
    # Trigger a CHK-021 HIGH ticket created right now
    t_high = await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-021",
        target_entity_type="SPU",
        target_entity_key="SPU-2026AW-SUP",
        error_summary="详情页成分与吊牌不一致",
        assignee_user_id=designer.id,
        now=now,
    )

    sent_payloads: list[dict[str, Any]] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        sent_payloads.append({"url": str(request.url), "body": request.content.decode("utf-8")})
        return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_mock_handler))
    monkeypatch.setattr(
        "app.services.alert_service.WeComNotifier",
        lambda: WeComNotifier(webhook_key="real_test_key_99999", http_client=mock_client),
    )

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Designer lacks supervise permission -> 403 / 40301
            r_des = await client.post(
                f"/api/v1/alerts/{t_high.ticket_no}/supervise",
                json={"supervise_comment": "尝试越权督办", "version": 1},
                headers={
                    "Authorization": f"Bearer {_token_for(designer)}",
                    IDEMPOTENCY_HEADER: str(uuid.uuid4()),
                },
            )
            assert r_des.status_code == 403
            assert r_des.json()["code"] == 40301

            # 2. OPS DeptHead cannot supervise VISUAL ticket -> 403 / 40301
            r_ops_h = await client.post(
                f"/api/v1/alerts/{t_high.ticket_no}/supervise",
                json={"supervise_comment": "跨部门尝试督办视觉工单", "version": 1},
                headers={
                    "Authorization": f"Bearer {_token_for(ops_head)}",
                    IDEMPOTENCY_HEADER: str(uuid.uuid4()),
                },
            )
            assert r_ops_h.status_code == 403
            assert r_ops_h.json()["code"] == 40301

            # 3. GM tries pushing red SLA past allowed window (+2 days) -> 422 / 42201
            out_of_window_sla = (t_high.sla_deadline + timedelta(days=2)).isoformat(timespec="seconds")
            r_sla = await client.post(
                f"/api/v1/alerts/{t_high.ticket_no}/supervise",
                json={
                    "assignee_user_id": designer.id,
                    "supervise_comment": "尝试把红灯拖到后天",
                    "sla_deadline": out_of_window_sla,
                    "version": 1,
                },
                headers={
                    "Authorization": f"Bearer {_token_for(gm)}",
                    IDEMPOTENCY_HEADER: str(uuid.uuid4()),
                },
            )
            assert r_sla.status_code == 422
            assert r_sla.json()["code"] == 42201

            # 4. GM supervises within window -> 200 DISPATCHED, WeCom SENT, Idempotency replay works
            idem_key = str(uuid.uuid4())
            supervise_body = {
                "assignee_user_id": designer.id,
                "supervise_comment": "防职业打假最高优，请立即修改详情页并上传截图",
                "version": 1,
            }
            r_gm = await client.post(
                f"/api/v1/alerts/{t_high.ticket_no}/supervise",
                json=supervise_body,
                headers={
                    "Authorization": f"Bearer {_token_for(gm)}",
                    IDEMPOTENCY_HEADER: idem_key,
                },
            )
            assert r_gm.status_code == 200
            assert r_gm.headers.get(REPLAY_HEADER) == "false"
            d_gm = r_gm.json()["data"]
            assert d_gm["status"] == "DISPATCHED"
            assert d_gm["gm_supervised_flag"] is True
            assert d_gm["new_version"] == 2
            assert d_gm["im_push_status"] == "SENT"
            assert len(sent_payloads) == 1

            # Idempotent replay does NOT double-send WeCom or bump version
            r_replay = await client.post(
                f"/api/v1/alerts/{t_high.ticket_no}/supervise",
                json=supervise_body,
                headers={
                    "Authorization": f"Bearer {_token_for(gm)}",
                    IDEMPOTENCY_HEADER: idem_key,
                },
            )
            assert r_replay.status_code == 200
            assert r_replay.headers.get(REPLAY_HEADER) == "true"
            assert r_replay.json()["data"] == d_gm
            assert len(sent_payloads) == 1

            # 5. VISUAL DeptHead calling with stale version=1 -> 409 / 40901
            r_stale = await client.post(
                f"/api/v1/alerts/{t_high.ticket_no}/supervise",
                json={"supervise_comment": "视觉主管追加督办指令", "version": 1},
                headers={
                    "Authorization": f"Bearer {_token_for(vis_head)}",
                    IDEMPOTENCY_HEADER: str(uuid.uuid4()),
                },
            )
            assert r_stale.status_code == 409
            assert r_stale.json()["code"] == 40901
            assert r_stale.json()["data"]["current_version"] == 2
            assert r_stale.json()["data"]["new_version"] == 2
    finally:
        await mock_client.aclose()


@pytest.mark.integration
async def test_api_008_full_workflow_tc004_tc030_42206_dual_sign_40304_and_false_positive(
    clean_redis_dev006: None,
    rolled_back_session: AsyncSession,
) -> None:
    """API-008 full state machine: 42206, TC-004 40303, TC-030 40901, TC-022 CHK-021 dual-sign 40304."""
    gm = _make_user("gm", "王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    vis_head = _make_user("vis_h", "陈主管", "VISUAL", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    compliance = _make_user("comp", "周合规", "COMPLIANCE", "MANAGEMENT", [RoleCode.ROLE_COMPLIANCE])
    designer = _make_user("des", "李四", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    other_emp = _make_user("oth", "王五", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_ASSET_SPEC])
    rolled_back_session.add_all([gm, vis_head, compliance, designer, other_emp])
    await rolled_back_session.flush()

    t_chk21 = await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-021",
        target_entity_type="SPU",
        target_entity_key="SPU-2026AW-088",
        error_summary="详情页成分写100%纯羊毛与吊牌不符",
        assignee_user_id=designer.id,
        ai_evidence_snapshot={"unit_cost_price": "320.00", "ocr": "100%纯羊毛"},
        now=datetime(2026, 12, 24, 15, 0, 0, tzinfo=SHANGHAI_TZ),
    )
    orig_sla = t_chk21.sla_deadline

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Non-assignee trying SUBMIT_RECTIFY -> 403 / 40301
        r_wrong_owner = await client.post(
            f"/api/v1/alerts/{t_chk21.ticket_no}/rectify-or-review",
            json={
                "action": "SUBMIT_RECTIFY",
                "comment": "非责任人尝试提交整改说明满十个字",
                "attachment_urls": ["https://oss/b.png", "https://oss/a.png"],
                "version": 1,
            },
            headers={
                "Authorization": f"Bearer {_token_for(other_emp)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_wrong_owner.status_code == 403
        assert r_wrong_owner.json()["code"] == 40301

        # 2. CHK-021 with only 1 screenshot -> 422 / 42206 (requires >=2 before+after screenshots)
        r_missing_img = await client.post(
            f"/api/v1/alerts/{t_chk21.ticket_no}/rectify-or-review",
            json={
                "action": "SUBMIT_RECTIFY",
                "comment": "已修正天猫详情第3屏切片及参数栏为绵羊毛85%桑蚕丝15%",
                "attachment_urls": ["https://oss/only-one.png"],
                "version": 1,
            },
            headers={
                "Authorization": f"Bearer {_token_for(designer)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_missing_img.status_code == 422
        assert r_missing_img.json()["code"] == 42206

        # 3. Designer submits valid rectification with 2 screenshots -> v1->v2 PENDING_REVIEW
        r_submit = await client.post(
            f"/api/v1/alerts/{t_chk21.ticket_no}/rectify-or-review",
            json={
                "action": "SUBMIT_RECTIFY",
                "comment": "已修正天猫详情第3屏切片及参数栏为绵羊毛85%桑蚕丝15%",
                "attachment_urls": ["https://oss/before.png", "https://oss/after.png"],
                "version": 1,
            },
            headers={
                "Authorization": f"Bearer {_token_for(designer)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_submit.status_code == 200
        assert r_submit.json()["data"]["current_status"] == "PENDING_REVIEW"
        assert r_submit.json()["data"]["new_version"] == 2

        # 4. TC-004: Designer tries to self-approve own ticket -> 403 / 40303 (NOT 40301!)
        r_self = await client.post(
            f"/api/v1/alerts/{t_chk21.ticket_no}/rectify-or-review",
            json={"action": "APPROVE_CLOSE", "comment": "自己关单", "version": 2},
            headers={
                "Authorization": f"Bearer {_token_for(designer)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_self.status_code == 403
        assert r_self.json()["code"] == 40303

        # 5. TC-030: VISUAL Head rejects (v2->v3, reject_count=1, SLA unchanged); stale GM gets 40901
        r_rej = await client.post(
            f"/api/v1/alerts/{t_chk21.ticket_no}/rectify-or-review",
            json={"action": "REJECT_REOPEN", "comment": "详情第5屏仍残留纯羊毛字样请补改", "version": 2},
            headers={
                "Authorization": f"Bearer {_token_for(vis_head)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_rej.status_code == 200
        assert r_rej.json()["data"]["current_status"] == "REJECTED_REOPEN"
        assert r_rej.json()["data"]["reject_count"] == 1
        assert r_rej.json()["data"]["new_version"] == 3

        # Stale concurrent supervisor (version=2) receives HTTP 409 / 40901 with RULE-036-stripped record
        r_stale_review = await client.post(
            f"/api/v1/alerts/{t_chk21.ticket_no}/rectify-or-review",
            json={"action": "APPROVE_CLOSE", "comment": "旧版本并发误审批", "version": 2},
            headers={
                "Authorization": f"Bearer {_token_for(vis_head)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_stale_review.status_code == 409
        assert r_stale_review.json()["code"] == 40901
        assert r_stale_review.json()["data"]["current_version"] == 3
        assert r_stale_review.json()["data"]["new_version"] == 3
        assert "320.00" not in r_stale_review.text

        # Confirm original SLA deadline was NOT reset by rejection
        refreshed = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == t_chk21.ticket_no)
            )
        ).scalar_one()
        assert refreshed.sla_deadline.astimezone(SHANGHAI_TZ) == orig_sla

        # 6. Designer re-submits (v3->v4 PENDING_REVIEW)
        r_resubmit = await client.post(
            f"/api/v1/alerts/{t_chk21.ticket_no}/rectify-or-review",
            json={
                "action": "SUBMIT_RECTIFY",
                "comment": "已将详情第3屏和第5屏全部修正为绵羊毛85%桑蚕丝15%",
                "attachment_urls": ["https://oss/before2.png", "https://oss/after2.png"],
                "version": 3,
            },
            headers={
                "Authorization": f"Bearer {_token_for(designer)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_resubmit.status_code == 200
        assert r_resubmit.json()["data"]["new_version"] == 4

        # 7. TC-022: Compliance cannot close BEFORE DeptHead first-leg sign -> 403 / 40304
        r_comp_early = await client.post(
            f"/api/v1/alerts/{t_chk21.ticket_no}/rectify-or-review",
            json={"action": "APPROVE_CLOSE", "comment": "抢跑终审", "version": 4},
            headers={
                "Authorization": f"Bearer {_token_for(compliance)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_comp_early.status_code == 403
        assert r_comp_early.json()["code"] == 40304

        # 8. VISUAL DeptHead first-leg sign (v4->v5): stays PENDING_REVIEW, dual_sign_pending=True
        r_leg1 = await client.post(
            f"/api/v1/alerts/{t_chk21.ticket_no}/rectify-or-review",
            json={"action": "APPROVE_CLOSE", "comment": "视觉主管已核对详情图一致", "version": 4},
            headers={
                "Authorization": f"Bearer {_token_for(vis_head)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_leg1.status_code == 200
        leg1_data = r_leg1.json()["data"]
        assert leg1_data["current_status"] == "PENDING_REVIEW"
        assert leg1_data["dual_sign_pending"] is True
        assert leg1_data["pending_role"] == RoleCode.ROLE_COMPLIANCE.value
        assert leg1_data["reviewer_user_id"] == vis_head.id
        assert leg1_data["new_version"] == 5

        # 9. VISUAL DeptHead trying to force-close without Compliance -> 403 / 40304
        r_head_dup = await client.post(
            f"/api/v1/alerts/{t_chk21.ticket_no}/rectify-or-review",
            json={"action": "APPROVE_CLOSE", "comment": "跳过合规强行关单", "version": 5},
            headers={
                "Authorization": f"Bearer {_token_for(vis_head)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_head_dup.status_code == 403
        assert r_head_dup.json()["code"] == 40304

        # 10. Compliance second-leg co-sign (v5->v6) -> CLOSED!
        r_leg2 = await client.post(
            f"/api/v1/alerts/{t_chk21.ticket_no}/rectify-or-review",
            json={"action": "APPROVE_CLOSE", "comment": "已核验线上页面与吊牌逐字一致，准予闭环", "version": 5},
            headers={
                "Authorization": f"Bearer {_token_for(compliance)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_leg2.status_code == 200
        leg2_data = r_leg2.json()["data"]
        assert leg2_data["current_status"] == "CLOSED"
        assert leg2_data["reviewer_user_id"] == vis_head.id
        assert leg2_data["compliance_reviewer_id"] == compliance.id
        assert leg2_data["closed_at"] is not None
        assert leg2_data["new_version"] == 6

        # Verify complete immutable audit chain in gov_audit_log
        audit_actions = (
            await rolled_back_session.execute(
                select(GovAuditLog.action_code)
                .where(GovAuditLog.entity_id == t_chk21.ticket_no)
                .order_by(GovAuditLog.id.asc())
            )
        ).scalars().all()
        assert "ALERT_TRIGGERED" in audit_actions
        assert "ALERT_RECTIFY_SUBMITTED" in audit_actions
        assert "SOD_SELF_REVIEW_BLOCKED" in audit_actions
        assert "ALERT_REVIEW_REJECTED" in audit_actions
        assert "ALERT_FIRST_REVIEW_APPROVED" in audit_actions
        assert "ALERT_CLOSED" in audit_actions

        # 11. False-positive archive on HIGH ticket: DeptHead -> 40304; Compliance -> 200 ARCHIVED
        t_fp = await AlertEngine.trigger_alert(
            rolled_back_session,
            rule_code="CHK-018",
            target_entity_type="SPU",
            target_entity_key="SPU-2026AW-FP",
            error_summary="主图疑似牛皮癣误报",
            assignee_user_id=designer.id,
        )
        r_fp_head = await client.post(
            f"/api/v1/alerts/{t_fp.ticket_no}/rectify-or-review",
            json={
                "action": "ARCHIVE_FALSE_POSITIVE",
                "comment": "实测文字面积占比仅12%属于平台算法误判",
                "version": 1,
            },
            headers={
                "Authorization": f"Bearer {_token_for(vis_head)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_fp_head.status_code == 403
        assert r_fp_head.json()["code"] == 40304

        r_fp_comp = await client.post(
            f"/api/v1/alerts/{t_fp.ticket_no}/rectify-or-review",
            json={
                "action": "ARCHIVE_FALSE_POSITIVE",
                "comment": "合规专员复核主图仅含品牌Logo，确认为AI误报归档",
                "version": 1,
            },
            headers={
                "Authorization": f"Bearer {_token_for(compliance)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_fp_comp.status_code == 200
        assert r_fp_comp.json()["data"]["current_status"] == "FALSE_POSITIVE_ARCHIVED"


@pytest.mark.integration
async def test_api_008_chk036_dual_loop_42207_gate_and_closure(
    clean_redis_dev006: None,
    rolled_back_session: AsyncSession,
) -> None:
    """TC-029: CHK-036 blocks closure with 42207 until BOTH APPROVED script AND warehouse sign exist."""
    cs_head = _make_user("cs_h", "孙客服主管", "CS", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    cs_spec = _make_user("cs_s", "吴客服", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    rolled_back_session.add_all([cs_head, cs_spec])
    await rolled_back_session.flush()

    draft_script = CsScriptAndQcReview(
        entry_code=f"SCR-DRAFT-{uuid.uuid4().hex[:6]}",
        entry_type="CS_SCRIPT",
        spu_code="SPU-2026AW-052",
        issue_theme_tag="侧缝开线",
        ai_draft_text="草稿话术未审核",
        approval_status="DRAFT",
    )
    approved_script = CsScriptAndQcReview(
        entry_code=f"SCR-OK-{uuid.uuid4().hex[:6]}",
        entry_type="CS_SCRIPT",
        spu_code="SPU-2026AW-052",
        issue_theme_tag="侧缝开线",
        ai_draft_text="AI建议安抚话术",
        approved_standard_text="您好，非常抱歉给您带来不便，我们已安排免费换新并免运费退回。",
        approval_status="APPROVED",
    )
    qc_review = CsScriptAndQcReview(
        entry_code=f"QC-202612-{uuid.uuid4().hex[:6]}",
        entry_type="QC_DEFECT_REVIEW",
        spu_code="SPU-2026AW-052",
        issue_theme_tag="侧缝开线",
        review_month="2026-12",
        defect_qty=14,
        warehouse_sign_status="UNSIGNED",
        approval_status="DUAL_LOOP_OPEN",
    )
    rolled_back_session.add_all([draft_script, approved_script, qc_review])
    await rolled_back_session.flush()

    t_chk36 = await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-036",
        target_entity_type="QC_DEFECT",
        target_entity_key=qc_review.entry_code,
        error_summary="SPU-052侧缝开线14件连续两月高频出现且缺标准话术",
        assignee_user_id=cs_spec.id,
    )

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Step 1: CS spec submits rectification (v1->v2 PENDING_REVIEW)
        r_sub = await client.post(
            f"/api/v1/alerts/{t_chk36.ticket_no}/rectify-or-review",
            json={
                "action": "SUBMIT_RECTIFY",
                "comment": "已起草侧缝开线安抚标准话术并通知后道仓管查验批次",
                "version": 1,
            },
            headers={
                "Authorization": f"Bearer {_token_for(cs_spec)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_sub.status_code == 200

        # Step 2: Missing script & warehouse sign -> 422 / 42207
        r_miss_both = await client.post(
            f"/api/v1/alerts/{t_chk36.ticket_no}/rectify-or-review",
            json={"action": "APPROVE_CLOSE", "comment": "尝试提前关单", "version": 2},
            headers={
                "Authorization": f"Bearer {_token_for(cs_head)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_miss_both.status_code == 422
        assert r_miss_both.json()["code"] == 42207
        assert len(r_miss_both.json()["data"]["missing_conditions"]) == 2

        # Step 3: Linking DRAFT (unapproved) script -> 422 / 42207
        r_draft_script = await client.post(
            f"/api/v1/alerts/{t_chk36.ticket_no}/rectify-or-review",
            json={
                "action": "APPROVE_CLOSE",
                "comment": "关联未审草稿话术",
                "linked_script_id": draft_script.id,
                "version": 2,
            },
            headers={
                "Authorization": f"Bearer {_token_for(cs_head)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_draft_script.status_code == 422
        assert r_draft_script.json()["code"] == 42207

        # Step 4: Linking APPROVED script while warehouse still UNSIGNED -> 422 / 42207
        r_miss_wh = await client.post(
            f"/api/v1/alerts/{t_chk36.ticket_no}/rectify-or-review",
            json={
                "action": "APPROVE_CLOSE",
                "comment": "话术已补齐但仓库未签收",
                "linked_script_id": approved_script.id,
                "version": 2,
            },
            headers={
                "Authorization": f"Bearer {_token_for(cs_head)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_miss_wh.status_code == 422
        assert r_miss_wh.json()["code"] == 42207
        assert r_miss_wh.json()["data"]["warehouse_sign_status"] == "UNSIGNED"

        # Step 5: Warehouse QC signs warning order -> CS DeptHead closes CHK-036 cleanly!
        qc_review.warehouse_sign_status = "SIGNED_EXECUTING"
        qc_review.warehouse_warn_no = "WH-WARN-202612-052"
        await rolled_back_session.flush()

        r_ok = await client.post(
            f"/api/v1/alerts/{t_chk36.ticket_no}/rectify-or-review",
            json={
                "action": "APPROVE_CLOSE",
                "comment": "话术已生效且后道仓管已签收预警单，准予双闭环关单",
                "linked_script_id": approved_script.id,
                "version": 2,
            },
            headers={
                "Authorization": f"Bearer {_token_for(cs_head)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["data"]["current_status"] == "CLOSED"

        await rolled_back_session.refresh(qc_review)
        assert qc_review.linked_standard_script_id == approved_script.id
        assert qc_review.approval_status == "DUAL_LOOP_CLOSED"
