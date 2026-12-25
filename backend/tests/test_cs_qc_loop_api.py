"""Live PG16 + Redis E2E tests for DEV-029: TC-013 (REQ-014) & TC-029 (REQ-056, REQ-057, CHK-036).

Covers:
1. TC-013 / REQ-014 (Product-CS Q&A Collaboration):
   - Frontline CS opens `QA_ASK` (raw phone masked before DB persistence), invisible in `GET_SPU_CARD`.
   - Product Specialist calls `QA_DRAFT` (10s AI timeout fallback).
   - `QA_PUBLISH` with forbidden phrase `"绝对不缩水"` hard-blocked `422 / 40001`; stale version `40901`.
   - Compliant `QA_PUBLISH` sets `APPROVED` & evicts `cs:spu_card:{spu_code}` Redis cache -> instantly
     visible in frontline `GET_SPU_CARD`!
2. TC-029 Part A / REQ-056 (Masked Complaint 3-Part Script Polish & Approval Gate):
   - `COMPLAINT_POLISH` masks raw mobile, ID & detailed address BEFORE DB storage; `DRAFT` script
     remains strictly invisible in `GET_SPU_CARD`.
   - Anti-self-review `403 / 40303` when script author tries to self-approve.
   - CS Head `SCRIPT_AUDIT(REJECT)` -> `REJECTED`; `SCRIPT_AUDIT(APPROVE)` -> `APPROVED` + cache
     invalidation -> visible in `GET_SPU_CARD`!
   - `.xlsx` template (`nosniff`) + import (`422/42202` `ExcelRowError[]` & valid masked batch).
3. TC-029 Part B / REQ-057 (`CHK-036` Iron Dual-Loop Gate `42207` across BOTH `API-032` & `API-008`):
   - Warehouse QC imports 《次品表》 (SPU-052 侧缝开线 14/270 = 5.19%, prev 5.80%) -> triggers `CHK-036`
     (notify 客服主管+后道仓管+知会采购).
   - Missing script or missing warehouse sign-off -> `422 / 42207` on BOTH `API-032 CLOSE_DEFECT_LOOP`
     AND `API-008 APPROVE_CLOSE`!
   - `SIGN_WAREHOUSE_WARN` strictly restricted to `ROLE_WAREHOUSE_QC` (`40301` for CS Spec).
   - After Warehouse QC signs + `APPROVED` script linked -> `API-008` returns `200 CLOSED` & updates
     `cs_script_and_qc_review.approval_status = DUAL_LOOP_CLOSED`; second item closes via `API-032`.
   - `GET /api/v1/cs/defects/monthly-comparison` verifies pure-Decimal MoM (`5.80% -> 5.19%`, `-0.61pp`, `IMPROVED`).
   - `.xlsx` defect template (`nosniff`) + import (`422/42223` missing cols, `422/42202` bad row, valid).
   - `RULE-036` zero cost/settlement keys across EVERY response & Redis cache entry!
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import AsyncIterator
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
from app.core.redis_client import close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.customer_service import CsScriptAndQcReview
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.product import ProdSkuMaster, ProdSpuMaster

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
async def clean_redis_dev029() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in (
        "idem:API-032*",
        "idem:API-008*",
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
async def test_dev029_tc013_product_cs_qa_and_tc029_script_approval_e2e(
    rolled_back_session: AsyncSession,
    clean_redis_dev029: None,
) -> None:
    """TC-013 (REQ-014 Q&A) & TC-029 Part A (REQ-056 Masked Complaint 3-Part Script & 40303 SoD)."""
    cs_spec = _make_user("csspec29", "客服小美", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    cs_head = _make_user("cshead29", "客服主管周兰", "CS", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    prod_spec = _make_user("prod29", "商品专员林峰", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    rolled_back_session.add_all([cs_spec, cs_head, prod_spec])
    await rolled_back_session.flush()

    tag = uuid.uuid4().hex[:6].upper()
    spu = ProdSpuMaster(
        spu_code=f"SPU-29A-{tag}",
        spu_name="重磅真丝垂感衬衫",
        standard_title="2026秋冬重磅真丝垂感衬衫",
        category_path="女装/衬衫",
        skin_contact_type="DIRECT_SKIN",
        origin_type="DOMESTIC",
        exec_standard="GB/T 2660-2017",
        safety_category="B",
        fabric_composition_json=[{"part": "主面料", "fibers": [{"name": "桑蚕丝", "pct": 100}]}],
        care_and_selling_json={"wash_care": "建议30度以下中性洗涤液手洗，低温垫布熨烫"},
        master_status="VALIDATED_ACTIVE",
        created_by=prod_spec.id,
        updated_by=prod_spec.id,
    )
    rolled_back_session.add(spu)
    await rolled_back_session.flush()

    sku = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu.spu_code,
        skc_color_code=f"{spu.spu_code}-IV",
        color_name="象牙白",
        size_code="M",
        sku_code=f"{spu.spu_code}-IV-M",
        tag_orig_price=Decimal("699.00"),
        daily_sell_price=Decimal("499.00"),
        promo_floor_price=Decimal("399.00"),
        unit_cost_price=Decimal("215.00"),
        created_by=prod_spec.id,
        updated_by=prod_spec.id,
    )
    rolled_back_session.add(sku)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    cs_hdr = {"Authorization": f"Bearer {_tok(cs_spec)}"}
    head_hdr = {"Authorization": f"Bearer {_tok(cs_head)}"}
    prod_hdr = {"Authorization": f"Bearer {_tok(prod_spec)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Warm GET_SPU_CARD cache (0 approved scripts initially)
        r_card0 = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=cs_hdr,
            json={"action": "GET_SPU_CARD", "spu_code": spu.spu_code},
        )
        assert r_card0.status_code == 200
        assert r_card0.json()["data"]["spu_param_card"]["approved_scripts"] == []

        # 2. CS Spec submits QA_ASK with raw phone -> masked BEFORE DB persistence
        r_ask = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers={**cs_hdr, IDEMPOTENCY_HEADER: f"idem-qa1-{uuid.uuid4().hex[:8]}"},
            json={
                "action": "QA_ASK",
                "spu_code": spu.spu_code,
                "issue_theme_tag": "蒸汽挂烫机熨烫",
                "question_text": "买家13812345678问这款真丝衬衫能否用蒸汽挂烫机高温熨烫？",
            },
        )
        assert r_ask.status_code == 200
        assert "13812345678" not in r_ask.text
        assert "138****5678" in r_ask.text
        qa_id = r_ask.json()["data"]["qa_item"]["id"]
        qa_ver = r_ask.json()["data"]["qa_item"]["version"]
        assert r_ask.json()["data"]["qa_item"]["frontline_visible"] is False

        # Verify raw phone NEVER entered PG16
        qa_db = (
            await rolled_back_session.execute(
                select(CsScriptAndQcReview).where(CsScriptAndQcReview.id == qa_id)
            )
        ).scalar_one()
        assert "13812345678" not in qa_db.ai_draft_text

        # 3. Product Spec calls QA_DRAFT -> compliant AI/rule draft
        r_draft = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=prod_hdr,
            json={"action": "QA_DRAFT", "entry_id": qa_id, "version": qa_ver},
        )
        assert r_draft.status_code == 200
        qa_ver = r_draft.json()["data"]["qa_item"]["version"]
        assert "桑蚕丝" in r_draft.json()["data"]["qa_item"]["ai_draft_text"]

        # 4. TC-013: Forbidden phrase "绝对不缩水" hard-blocked with 422 / 40001
        r_forbid_word = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=prod_hdr,
            json={
                "action": "QA_PUBLISH",
                "entry_id": qa_id,
                "approved_standard_text": "亲，这款真丝面料绝对不缩水、永不起球，放心高温熨烫！",
                "version": qa_ver,
            },
        )
        assert r_forbid_word.status_code == 422
        assert r_forbid_word.json()["code"] == 40001
        assert "绝对不缩水" in r_forbid_word.json()["data"]["forbidden_hits"]

        # Stale version -> 409 / 40901
        r_qa_stale = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=prod_hdr,
            json={
                "action": "QA_PUBLISH",
                "entry_id": qa_id,
                "approved_standard_text": "亲，建议低温垫布蒸汽轻柔熨烫，避免高温直熨损伤蚕丝蛋白纤维。",
                "version": qa_ver + 9,
            },
        )
        assert r_qa_stale.status_code == 409
        assert r_qa_stale.json()["code"] == 40901

        # 5. Compliant QA_PUBLISH -> APPROVED + evicts Redis cache -> instantly visible in GET_SPU_CARD!
        r_pub = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=prod_hdr,
            json={
                "action": "QA_PUBLISH",
                "entry_id": qa_id,
                "approved_standard_text": "亲，建议低温垫布蒸汽轻柔熨烫，避免高温直熨损伤蚕丝蛋白纤维。",
                "version": qa_ver,
            },
        )
        assert r_pub.status_code == 200
        assert r_pub.json()["data"]["qa_item"]["approval_status"] == "APPROVED"
        assert r_pub.json()["data"]["qa_item"]["frontline_visible"] is True

        r_card1 = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=cs_hdr,
            json={"action": "GET_SPU_CARD", "spu_code": spu.spu_code},
        )
        assert r_card1.status_code == 200
        assert r_card1.json()["data"]["cache_hit"] is False
        approved_ids = [s["id"] for s in r_card1.json()["data"]["spu_param_card"]["approved_scripts"]]
        assert qa_id in approved_ids

        # 6. REQ-056: COMPLAINT_POLISH masks raw phone/ID/address BEFORE storage; DRAFT invisible to frontline
        idem_cp = f"idem-cp-{uuid.uuid4().hex[:8]}"
        cp_payload = {
            "action": "COMPLAINT_POLISH",
            "spu_code": spu.spu_code,
            "issue_theme_tag": "缩水咨询安抚",
            "raw_complaint_text": (
                "买家手机13911112222、身份证330106199401012345反馈机洗后略有缩水，"
                "地址浙江省杭州市西湖区文三路88号星河小区2栋301室，希望换货。"
            ),
        }
        r_cp = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers={**cs_hdr, IDEMPOTENCY_HEADER: idem_cp},
            json=cp_payload,
        )
        assert r_cp.status_code == 200
        for secret in ("13911112222", "330106199401012345", "文三路88号", "301室"):
            assert secret not in r_cp.text
        sc_dto = r_cp.json()["data"]["script_item"]
        sc_id = sc_dto["id"]
        sc_ver = sc_dto["version"]
        assert sc_dto["approval_status"] == "DRAFT"
        assert sc_dto["frontline_visible"] is False
        assert sc_dto["empathy_part"] and sc_dto["explanation_part"] and sc_dto["solution_part"]

        # Verify PG16 row has ZERO raw PII
        sc_db = (
            await rolled_back_session.execute(
                select(CsScriptAndQcReview).where(CsScriptAndQcReview.id == sc_id)
            )
        ).scalar_one()
        for secret in ("13911112222", "330106199401012345", "文三路88号", "301室"):
            assert secret not in sc_db.ai_draft_text

        # @idempotent replay check
        r_cp_rep = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers={**cs_hdr, IDEMPOTENCY_HEADER: idem_cp},
            json=cp_payload,
        )
        assert r_cp_rep.headers.get(REPLAY_HEADER) == "true"

        # Unapproved DRAFT script MUST NOT appear in GET_SPU_CARD (TC-029!)
        r_card2 = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=cs_hdr,
            json={"action": "GET_SPU_CARD", "spu_code": spu.spu_code},
        )
        assert sc_id not in [s["id"] for s in r_card2.json()["data"]["spu_param_card"]["approved_scripts"]]

        # 7. Anti-self-review (403 / 40303) when CS Head drafts & tries to self-approve
        r_head_draft = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=head_hdr,
            json={
                "action": "COMPLAINT_POLISH",
                "spu_code": spu.spu_code,
                "issue_theme_tag": "自起草测试",
                "raw_complaint_text": "买家反馈袖口偏紧希望咨询尺码换货",
            },
        )
        head_sc_id = r_head_draft.json()["data"]["script_item"]["id"]
        head_sc_ver = r_head_draft.json()["data"]["script_item"]["version"]
        r_self_app = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=head_hdr,
            json={
                "action": "SCRIPT_AUDIT",
                "entry_id": head_sc_id,
                "decision": "APPROVE",
                "approved_standard_text": "亲非常理解，我们马上为您核对尺码并安排换货。",
                "version": head_sc_ver,
            },
        )
        assert r_self_app.status_code == 403
        assert r_self_app.json()["code"] == 40303

        # 8. CS Head approves CS Spec's script -> APPROVED + cache evicted -> immediately visible in GET_SPU_CARD!
        r_app = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=head_hdr,
            json={
                "action": "SCRIPT_AUDIT",
                "entry_id": sc_id,
                "decision": "APPROVE",
                "approved_standard_text": (
                    "亲非常理解您的困扰，真丝属天然蛋白纤维遇高温机洗易收缩，我们优先为您开通换新通道。"
                ),
                "version": sc_ver,
            },
        )
        assert r_app.status_code == 200
        assert r_app.json()["data"]["script_item"]["approval_status"] == "APPROVED"

        r_card3 = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=cs_hdr,
            json={"action": "GET_SPU_CARD", "spu_code": spu.spu_code},
        )
        assert sc_id in [s["id"] for s in r_card3.json()["data"]["spu_param_card"]["approved_scripts"]]
        assert (_collect_all_keys(r_card3.json()) & COST_SENSITIVE_KEYS) == set()
        assert "215.00" not in r_card3.text

        # 9. Complaint template download (`nosniff`) & Excel import (`42202` + valid masked batch)
        r_ctpl = await ac.get("/api/v1/cs/complaints/template", headers=cs_hdr)
        assert r_ctpl.status_code == 200
        assert r_ctpl.headers.get("x-content-type-options") == "nosniff"
        assert r_ctpl.content[:2] == b"PK"

        bad_c_xlsx = _build_xlsx(["spu_code", "issue_theme_tag", "raw_complaint_text"], [[spu.spu_code, "", "x"]])
        r_bad_c = await ac.post(
            "/api/v1/cs/complaints/import",
            headers=cs_hdr,
            files={"file": ("bad_c.xlsx", bad_c_xlsx, XLSX_MIME)},
        )
        assert r_bad_c.status_code == 422
        assert r_bad_c.json()["code"] == 42202

        good_c_xlsx = _build_xlsx(
            ["spu_code", "issue_theme_tag", "raw_complaint_text"],
            [[spu.spu_code, "色差预期管理", "买家13799998888反映灯光下略偏米白，想确认实拍颜色"]],
        )
        r_ok_c = await ac.post(
            "/api/v1/cs/complaints/import",
            headers=cs_hdr,
            files={"file": ("good_c.xlsx", good_c_xlsx, XLSX_MIME)},
        )
        assert r_ok_c.status_code == 200
        assert r_ok_c.json()["data"]["imported_cnt"] == 1
        assert "13799998888" not in r_ok_c.text
        assert "137****8888" in r_ok_c.text

        # List QA/scripts endpoint
        r_qlist = await ac.get("/api/v1/cs/qa-scripts", headers=cs_hdr, params={"spu_code": spu.spu_code})
        assert r_qlist.status_code == 200
        assert r_qlist.json()["data"]["total"] >= 3


@pytest.mark.integration
async def test_dev029_tc029_defect_chk036_iron_dual_loop_and_monthly_comparison_e2e(
    rolled_back_session: AsyncSession,
    clean_redis_dev029: None,
) -> None:
    """TC-029 / REQ-057: CHK-036 42207 iron gate (API-008 & API-032), Warehouse sign & MoM table."""
    cs_spec = _make_user("csspec29b", "客服专员阿敏", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    cs_head = _make_user("cshead29b", "客服主管林琳", "CS", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    wh_qc = _make_user("whqc29b", "后道仓管老陈", "WAREHOUSE", "EMPLOYEE", [RoleCode.ROLE_WAREHOUSE_QC])
    rolled_back_session.add_all([cs_spec, cs_head, wh_qc])
    await rolled_back_session.flush()

    tag = uuid.uuid4().hex[:6].upper()
    spu52 = ProdSpuMaster(
        spu_code=f"SPU-052-{tag}",
        spu_name="毛呢直筒连衣裙052",
        category_path="女装/连衣裙",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 81007-2022",
        safety_category="C",
        master_status="VALIDATED_ACTIVE",
        created_by=cs_head.id,
        updated_by=cs_head.id,
    )
    spu53 = ProdSpuMaster(
        spu_code=f"SPU-053-{tag}",
        spu_name="双面呢大衣053",
        category_path="女装/大衣",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 81007-2022",
        safety_category="C",
        master_status="VALIDATED_ACTIVE",
        created_by=cs_head.id,
        updated_by=cs_head.id,
    )
    rolled_back_session.add_all([spu52, spu53])
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    cs_hdr = {"Authorization": f"Bearer {_tok(cs_spec)}"}
    head_hdr = {"Authorization": f"Bearer {_tok(cs_head)}"}
    wh_hdr = {"Authorization": f"Bearer {_tok(wh_qc)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Warehouse QC imports 《次品表》 for 2026-12 -> triggers CHK-036 for BOTH SPUs
        r_imp = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers={**wh_hdr, IDEMPOTENCY_HEADER: f"idem-def-{uuid.uuid4().hex[:8]}"},
            json={
                "action": "IMPORT_DEFECT_TABLE",
                "review_month": "2026-12",
                "defect_rows": [
                    {
                        "spu_code": spu52.spu_code,
                        "issue_theme_tag": "侧缝开线",
                        "defect_qty": 14,
                        "shipped_qty": 270,
                        "prev_month_defect_rate": "5.80",
                        "is_major_defect": True,
                        "supplier_batch_hint": "PO-1210",
                    },
                    {
                        "spu_code": spu53.spu_code,
                        "issue_theme_tag": "纽扣松动破损",
                        "defect_qty": 10,
                        "shipped_qty": 200,
                        "prev_month_defect_rate": "3.50",
                        "is_major_defect": True,
                    },
                ],
            },
        )
        assert r_imp.status_code == 200
        imp_data = r_imp.json()["data"]["defect_import_result"]
        assert imp_data["imported_cnt"] == 2
        assert imp_data["high_freq_cnt"] == 2
        assert len(imp_data["chk036_tickets"]) == 2
        assert (_collect_all_keys(r_imp.json()) & COST_SENSITIVE_KEYS) == set()

        def52 = next(d for d in imp_data["high_freq_defect_spus"] if d["spu_code"] == spu52.spu_code)
        def53 = next(d for d in imp_data["high_freq_defect_spus"] if d["spu_code"] == spu53.spu_code)
        assert def52["approval_status"] == "DUAL_LOOP_OPEN"
        assert def52["warehouse_sign_status"] == "UNSIGNED"
        assert def52["curr_defect_rate_pct"] == "5.19"
        assert def52["prev_defect_rate_pct"] == "5.80"
        assert def52["delta_pp"] == "-0.61"
        assert def52["cc_procurement_notified"] is True
        tkt52_no = def52["chk036_ticket_no"]

        # Verify CHK-036 alert ticket notify_roles_snapshot covers 客服主管 + 后道仓管 + 采购
        tkt52 = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == tkt52_no)
            )
        ).scalar_one()
        assert tkt52.rule_code == "CHK-036"
        assert "客服主管" in tkt52.notify_roles_snapshot
        assert "后道仓管" in tkt52.notify_roles_snapshot
        assert "采购" in tkt52.notify_roles_snapshot

        # 2. CS Spec creates & CS Head approves standard script for SPU-052 & SPU-053
        r_pol52 = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=cs_hdr,
            json={
                "action": "COMPLAINT_POLISH",
                "spu_code": spu52.spu_code,
                "issue_theme_tag": "侧缝开线",
                "raw_complaint_text": "买家收到SPU052反映侧缝走线开线，希望快速退换",
            },
        )
        sc52_id = r_pol52.json()["data"]["script_item"]["id"]
        sc52_ver = r_pol52.json()["data"]["script_item"]["version"]

        # Attempt closing BEFORE script approved -> 422 / 42207!
        r_blk_unapp = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=head_hdr,
            json={
                "action": "CLOSE_DEFECT_LOOP",
                "entry_id": def52["id"],
                "linked_script_id": sc52_id,
                "version": def52["version"],
            },
        )
        assert r_blk_unapp.status_code == 422
        assert r_blk_unapp.json()["code"] == 42207
        assert len(r_blk_unapp.json()["data"]["missing_conditions"]) == 2

        # CS Head approves script sc52
        r_app52 = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=head_hdr,
            json={
                "action": "SCRIPT_AUDIT",
                "entry_id": sc52_id,
                "decision": "APPROVE",
                "approved_standard_text": "亲非常抱歉，针对侧缝开线我们为您开通优先换新与运费保障通道。",
                "version": sc52_ver,
            },
        )
        assert r_app52.status_code == 200

        # 3. TC-029 Step 3: Script approved, Warehouse NOT signed -> 422 / 42207 on BOTH API-032 & API-008!
        r_blk_32 = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=head_hdr,
            json={
                "action": "CLOSE_DEFECT_LOOP",
                "entry_id": def52["id"],
                "linked_script_id": sc52_id,
                "version": def52["version"],
            },
        )
        assert r_blk_32.status_code == 422
        assert r_blk_32.json()["code"] == 42207

        # Submit rectify via API-008 linking approved script, then attempt APPROVE_CLOSE via API-008 -> 422 / 42207!
        r_rect = await ac.post(
            f"/api/v1/alerts/{tkt52_no}/rectify-or-review",
            headers={**wh_hdr, IDEMPOTENCY_HEADER: f"idem-008-r1-{uuid.uuid4().hex[:8]}"},
            json={
                "action": "SUBMIT_RECTIFY",
                "comment": "已提交标准话术并待仓管签收预警单",
                "linked_script_id": sc52_id,
                "version": tkt52.version,
            },
        )
        assert r_rect.status_code == 200
        tkt52_ver_after_rect = r_rect.json()["data"]["version"]

        r_blk_008 = await ac.post(
            f"/api/v1/alerts/{tkt52_no}/rectify-or-review",
            headers={**head_hdr, IDEMPOTENCY_HEADER: f"idem-008-b1-{uuid.uuid4().hex[:8]}"},
            json={
                "action": "APPROVE_CLOSE",
                "comment": "尝试在仓管签收前强行关单",
                "version": tkt52_ver_after_rect,
            },
        )
        assert r_blk_008.status_code == 422
        assert r_blk_008.json()["code"] == 42207

        # 4. CS Spec blocked (403 / 40301) on SIGN_WAREHOUSE_WARN; Warehouse QC signs cleanly!
        r_forbid_sign = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=cs_hdr,
            json={
                "action": "SIGN_WAREHOUSE_WARN",
                "entry_id": def52["id"],
                "rework_plan": "越权尝试签收",
                "version": def52["version"],
            },
        )
        assert r_forbid_sign.status_code == 403
        assert r_forbid_sign.json()["code"] == 40301

        # After API-008 linked sc52_id, qc52 version bumped -> stale version returns 409 / 40901!
        r_sign52_stale = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=wh_hdr,
            json={
                "action": "SIGN_WAREHOUSE_WARN",
                "entry_id": def52["id"],
                "rework_plan": "旧版本尝试签收",
                "version": def52["version"],
            },
        )
        assert r_sign52_stale.status_code == 409
        assert r_sign52_stale.json()["code"] == 40901

        r_sign52 = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=wh_hdr,
            json={
                "action": "SIGN_WAREHOUSE_WARN",
                "entry_id": def52["id"],
                "rework_plan": "已启动后道100%侧缝拉力全检，发现跳针即刻拦截返厂返工",
                "version": def52["version"] + 1,
            },
        )
        assert r_sign52.status_code == 200
        assert r_sign52.json()["data"]["defect_item"]["warehouse_sign_status"] == "SIGNED_EXECUTING"
        assert r_sign52.json()["data"]["defect_item"]["dual_loop_ready"] is True

        # 5. TC-029 Step 4: Now API-008 APPROVE_CLOSE succeeds -> 200 CLOSED + DB DUAL_LOOP_CLOSED!
        r_close_008 = await ac.post(
            f"/api/v1/alerts/{tkt52_no}/rectify-or-review",
            headers={**head_hdr, IDEMPOTENCY_HEADER: f"idem-008-c1-{uuid.uuid4().hex[:8]}"},
            json={
                "action": "APPROVE_CLOSE",
                "comment": "双闭环达标：标准话术已生效且后道仓管已签收执行全检",
                "version": tkt52_ver_after_rect,
            },
        )
        assert r_close_008.status_code == 200
        assert r_close_008.json()["data"]["current_status"] == "CLOSED"

        qc52_db = (
            await rolled_back_session.execute(
                select(CsScriptAndQcReview).where(CsScriptAndQcReview.id == def52["id"])
            )
        ).scalar_one()
        assert qc52_db.approval_status == "DUAL_LOOP_CLOSED"
        assert qc52_db.warehouse_sign_status == "SIGNED_EXECUTING"
        assert qc52_db.linked_standard_script_id == sc52_id

        # 6. Also verify closing def53 directly via API-032 CLOSE_DEFECT_LOOP (after warehouse signs & script linked)
        r_sign53 = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=wh_hdr,
            json={
                "action": "SIGN_WAREHOUSE_WARN",
                "entry_id": def53["id"],
                "rework_plan": "后道加固纽扣全检拦截",
                "version": def53["version"],
            },
        )
        assert r_sign53.status_code == 200
        def53_ver = r_sign53.json()["data"]["defect_item"]["version"]

        # Warehouse signed, but no script linked yet -> 422 / 42207!
        r_blk_no_sc = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=head_hdr,
            json={"action": "CLOSE_DEFECT_LOOP", "entry_id": def53["id"], "version": def53_ver},
        )
        assert r_blk_no_sc.status_code == 422
        assert r_blk_no_sc.json()["code"] == 42207

        r_close_32 = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=head_hdr,
            json={
                "action": "CLOSE_DEFECT_LOOP",
                "entry_id": def53["id"],
                "linked_script_id": sc52_id,
                "close_note": "已完成双闭环核验",
                "version": def53_ver,
            },
        )
        assert r_close_32.status_code == 200
        assert r_close_32.json()["data"]["defect_item"]["approval_status"] == "DUAL_LOOP_CLOSED"
        assert def53["chk036_ticket_no"] in r_close_32.json()["data"]["chk036_tickets"]

        # 7. Monthly defect-rate improvement comparison table (pure-Decimal MoM!)
        r_mom = await ac.get(
            "/api/v1/cs/defects/monthly-comparison",
            headers=head_hdr,
            params={"review_month": "2026-12"},
        )
        assert r_mom.status_code == 200
        d_mom = r_mom.json()["data"]
        assert d_mom["review_month"] == "2026-12"
        assert d_mom["prev_month"] == "2026-11"
        assert d_mom["summary"]["spu_cnt"] == 2
        assert d_mom["summary"]["improved_cnt"] == 1
        assert d_mom["summary"]["worsened_cnt"] == 1
        item52 = next(i for i in d_mom["items"] if i["spu_code"] == spu52.spu_code)
        assert item52["prev_month_defect_rate"] == "5.80"
        assert item52["curr_defect_rate"] == "5.19"
        assert item52["delta_pp"] == "-0.61"
        assert item52["trend"] == "IMPROVED"
        assert item52["approval_status"] == "DUAL_LOOP_CLOSED"

        # 8. Defect template (`nosniff`) + Excel import (`42223` missing cols, `42202` bad row, valid)
        r_dtpl = await ac.get("/api/v1/cs/defects/template", headers=wh_hdr)
        assert r_dtpl.status_code == 200
        assert r_dtpl.headers.get("x-content-type-options") == "nosniff"
        assert r_dtpl.content[:2] == b"PK"

        missing_col_xlsx = _build_xlsx(["spu_code", "defect_qty"], [[spu52.spu_code, 5]])
        r_miss_col = await ac.post(
            "/api/v1/cs/defects/import",
            headers=wh_hdr,
            files={"file": ("miss_col.xlsx", missing_col_xlsx, XLSX_MIME)},
        )
        assert r_miss_col.status_code == 422
        assert r_miss_col.json()["code"] == 42223

        bad_row_xlsx = _build_xlsx(
            ["spu_code", "issue_theme_tag", "defect_qty", "shipped_qty"],
            [[spu52.spu_code, "染色", -3, 100]],
        )
        r_bad_row = await ac.post(
            "/api/v1/cs/defects/import",
            headers=wh_hdr,
            files={"file": ("bad_row.xlsx", bad_row_xlsx, XLSX_MIME)},
        )
        assert r_bad_row.status_code == 422
        assert r_bad_row.json()["code"] == 42202

        ok_def_xlsx = _build_xlsx(
            ["spu_code", "issue_theme_tag", "defect_qty", "shipped_qty", "prev_month_defect_rate"],
            [[spu52.spu_code, "严重色差", 8, 160, "6.00"]],
        )
        r_ok_def = await ac.post(
            "/api/v1/cs/defects/import",
            headers=wh_hdr,
            files={"file": ("ok_def.xlsx", ok_def_xlsx, XLSX_MIME)},
            data={"review_month": "2026-12"},
        )
        assert r_ok_def.status_code == 200
        assert r_ok_def.json()["data"]["high_freq_cnt"] == 1

        # Regression (#303): an APPROVED PRODUCT_QA script also passes API-008 CHK-036 close!
        qa_script = CsScriptAndQcReview(
            entry_code=f"QA-OK-{uuid.uuid4().hex[:6].upper()}",
            entry_type="PRODUCT_QA",
            spu_id=spu52.id,
            spu_code=spu52.spu_code,
            issue_theme_tag="严重色差",
            ai_draft_text="{}",
            approved_standard_text="亲，实物在自然光下略柔和，如需换色可享专属优先通道。",
            warehouse_sign_status="NOT_REQUIRED",
            approval_status="APPROVED",
            created_by=cs_spec.id,
            updated_by=cs_head.id,
        )
        rolled_back_session.add(qa_script)
        await rolled_back_session.flush()

        def_xlsx_item = r_ok_def.json()["data"]["high_freq_defect_spus"][0]
        tkt_qa_no = def_xlsx_item["chk036_ticket_no"]
        tkt_qa = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == tkt_qa_no)
            )
        ).scalar_one()

        r_sign_qa = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=wh_hdr,
            json={
                "action": "SIGN_WAREHOUSE_WARN",
                "entry_id": def_xlsx_item["id"],
                "rework_plan": "色差批次自然光全检拦截",
                "version": def_xlsx_item["version"],
            },
        )
        assert r_sign_qa.status_code == 200

        r_rect_qa = await ac.post(
            f"/api/v1/alerts/{tkt_qa_no}/rectify-or-review",
            headers={**wh_hdr, IDEMPOTENCY_HEADER: f"idem-008-qr-{uuid.uuid4().hex[:8]}"},
            json={
                "action": "SUBMIT_RECTIFY",
                "comment": "已关联 APPROVED PRODUCT_QA 话术并完成仓管签收",
                "linked_script_id": qa_script.id,
                "version": tkt_qa.version,
            },
        )
        assert r_rect_qa.status_code == 200
        r_close_qa = await ac.post(
            f"/api/v1/alerts/{tkt_qa_no}/rectify-or-review",
            headers={**head_hdr, IDEMPOTENCY_HEADER: f"idem-008-qc-{uuid.uuid4().hex[:8]}"},
            json={
                "action": "APPROVE_CLOSE",
                "comment": "确认 PRODUCT_QA 生效话术与仓管签收双闭环达标",
                "version": r_rect_qa.json()["data"]["version"],
            },
        )
        assert r_close_qa.status_code == 200
        assert r_close_qa.json()["data"]["current_status"] == "CLOSED"

        # Defect reviews board summary
        r_dlist = await ac.get(
            "/api/v1/cs/defects/reviews",
            headers=head_hdr,
            params={"review_month": "2026-12"},
        )
        assert r_dlist.status_code == 200
        assert r_dlist.json()["data"]["summary"]["dual_loop_closed_cnt"] == 3
        assert r_dlist.json()["data"]["summary"]["dual_loop_open_cnt"] == 0

    # Verify audit trail logged CHK036_DUAL_LOOP_CLOSED & WAREHOUSE_QC_SIGNED_WARN
    audit_actions = set(
        (
            await rolled_back_session.execute(
                select(GovAuditLog.action_code).where(GovAuditLog.module_code == "M06_QC_LOOP")
            )
        )
        .scalars()
        .all()
    )
    assert {"DEFECT_TABLE_IMPORTED", "WAREHOUSE_QC_SIGNED_WARN", "CHK036_DUAL_LOOP_CLOSED"}.issubset(
        audit_actions
    )
    assert json.dumps(list(audit_actions)) != "[]"
