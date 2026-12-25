"""Live PG16 + Redis E2E tests for DEV-032 (TC-006 API-006 & TC-026 API-028/029/JOB-011).

Covers:
1. TC-006 / REQ-007 (`API-006` 5-Competitor Anti-Hallucination Reports & `API-002 SUM-015`):
   - Template `.xlsx` download (`nosniff`), `.xlsx` import validation (`422/42202` `ExcelRowError[]`).
   - 4 collected flagship stores (`JNBY`/`AP`/`致知`/`麦檬`) + 1 missing (`moco`):
     * `moco官方旗舰店` strictly `NOT_COLLECTED` with null metrics & empty `insights` (0 hallucination).
     * Every insight & counter-strategy carries verifiable `source_record_ids` matching `data_source_refs`.
   - `@idempotent` replay, `409/40901` optimistic lock, 10s AI timeout breaker (`degraded_to_manual`),
     `API-002` `SUM-015` cockpit card live reflection, and `RULE-036` zero cost leakage.
2. TC-026 / REQ-033 (`API-028 COMPETITOR_BENCHMARK` / `CHK-005`):
   - Pre-persistence buyer PII masking (`13812345678` never stored/returned), 16% vs 4% workmanship
     self-only negative pain point triggers `CHK-005` alert ticket; `<20` sample guard skips alert.
3. TC-026 / REQ-044 (`API-029 KNOWLEDGE_BASE` / `CHK-014` & Monday `JOB-011`):
   - 4 recent `CHK-009` tickets within 30 days without SOP -> Monday `JOB-011` (`run_monday_governance_chk014_job`,
     with Redis lock contention check) triggers `CHK-014` alert ticket.
   - Publish `SOP_REVIEW` (`linked_rule_codes=["CHK-009"]`), `WEEKLY_SELLING_POINT`, `AI_PROMPT_TEMPLATE`;
     search/filter + 1-click reuse increments `reuse_count`; stale version returns `409/40901`.
   - Re-running `PATROL_SOP_GAP` marks `CHK-009` as `covered_by_sop=True` with 0 new `CHK-014` tickets!
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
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
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.product import ProdSpuMaster
from app.rules.competitor_and_knowledge_engine import BuiltCompetitorReport
from app.schemas.reports import CompetitorRecordInput, CompetitorReportGenerateRequest
from app.services.competitor_report_service import generate_competitor_report
from app.tasks.ops_progress_tasks import (
    MONDAY_GOVERNANCE_CHK014_LOCK_NAME,
    run_monday_governance_chk014_job,
)


@pytest.fixture
async def clean_redis_dev032() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys = [RedisKeys.job_lock_key(MONDAY_GOVERNANCE_CHK014_LOCK_NAME)]
    for pattern in ("idem:API-006*", "idem:API-028*", "idem:API-029*", "cfg:rules:*"):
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


def _make_bad_competitor_xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(
        [
            "记录ID(选填)",
            "竞品店铺名(白名单5家)*",
            "上新款数",
            "主力均价(元)",
            "主力价格带",
            "TOP热销销量(件)",
            "活动机制",
            "高频差评词(顿号分隔)",
            "监测备注",
        ]
    )
    ws.append(["R-BAD-1", "非白名单野生店", 10, "599", "400-800", 100, "", "", ""])
    ws.append(["R-BAD-2", "JNBY官方旗舰店", -3, "-99", "400-800", 100, "", "", ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# =====================================================================
# 1. TC-006: API-006 5-Competitor Anti-Hallucination Reports & SUM-015
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_tc006_api006_five_competitors_anti_hallucination_excel_42202_timeout_and_sum015(
    rolled_back_session: AsyncSession,
    clean_redis_dev032: None,
) -> None:
    """TC-006 E2E: 4/5 shops collected, moco NOT_COLLECTED (0 hallucination), 42202, 40901, SUM-015."""
    ops = _make_user("ops32", "运营专员小苏", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    gm = _make_user("gm32", "总经理", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    cs_spec = _make_user("cs32", "客服专员", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    rolled_back_session.add_all([ops, gm, cs_spec])
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    ops_hdr = {"Authorization": f"Bearer {_tok(ops)}"}
    gm_hdr = {"Authorization": f"Bearer {_tok(gm)}"}
    cs_hdr = {"Authorization": f"Bearer {_tok(cs_spec)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # RBAC: CS spec blocked with 403/40301
        r_deny = await ac.get("/api/v1/reports/competitors/summary", headers=cs_hdr)
        assert r_deny.status_code == 403
        assert r_deny.json()["code"] == 40301

        # 1) Template download (`nosniff`) + valid roundtrip import via `/competitors/import-excel`
        r_tpl = await ac.get("/api/v1/reports/competitors/template", headers=ops_hdr)
        assert r_tpl.status_code == 200
        assert r_tpl.headers.get("x-content-type-options") == "nosniff"
        assert len(r_tpl.content) > 500

        r_ok_xl = await ac.post(
            "/api/v1/reports/competitors/import-excel",
            files={"file": ("template_ok.xlsx", r_tpl.content, "application/octet-stream")},
            data={"period_type": "WEEKLY", "period_code": "2026-W50"},
            headers=ops_hdr,
        )
        assert r_ok_xl.status_code == 200, r_ok_xl.text
        d_ok_xl = r_ok_xl.json()["data"]
        assert len(d_ok_xl["covered_shops"]) == 4
        assert d_ok_xl["missing_shops"] == ["moco官方旗舰店"]

        # 2) Bad `.xlsx` import -> 422 / 42202 with structured ExcelRowError[]
        r_bad_xl = await ac.post(
            "/api/v1/reports/competitors/import-excel",
            files={"file": ("bad_comp.xlsx", _make_bad_competitor_xlsx(), "application/octet-stream")},
            data={"period_type": "WEEKLY", "period_code": "2026-W52"},
            headers=ops_hdr,
        )
        assert r_bad_xl.status_code == 422
        assert r_bad_xl.json()["code"] == 42202
        assert len(r_bad_xl.json()["data"]["errors"]) >= 2

        # 3) Non-whitelisted shop rejected cleanly -> 422 / 40001
        r_bad_shop = await ac.post(
            "/api/v1/reports/competitors/generate",
            json={
                "period_type": "WEEKLY",
                "period_code": "2026-W52",
                "competitor_records": [{"shop_name": "山寨未知店铺", "new_spu_cnt": 5}],
            },
            headers=ops_hdr,
        )
        assert r_bad_shop.status_code == 422
        assert r_bad_shop.json()["code"] == 40001

        # 4) TC-006: Generate weekly report with 4 shops collected, omitting moco!
        idem_key = f"dev032-comp-{uuid.uuid4().hex[:12]}"
        payload_4 = {
            "period_type": "WEEKLY",
            "period_code": "2026-W52",
            "publish": True,
            "competitor_records": [
                {
                    "record_id": "SRC-JNBY-W52",
                    "shop_name": "JNBY",
                    "new_spu_cnt": 18,
                    "avg_price": "899.00",
                    "price_band": "699-1299元",
                    "top_hot_sales_qty": 1420,
                    "promo_mechanism": "跨店满300减50",
                    "negative_keywords": ["偏大", "易皱"],
                },
                {
                    "record_id": "SRC-AP-W52",
                    "shop_name": "AP官方旗舰店",
                    "new_spu_cnt": 12,
                    "avg_price": "1180.00",
                    "price_band": "899-1699元",
                    "top_hot_sales_qty": 860,
                    "promo_mechanism": "新品9折",
                    "negative_keywords": ["袖长偏长"],
                },
                {
                    "record_id": "SRC-ZZ-W52",
                    "shop_name": "致知",
                    "new_spu_cnt": 9,
                    "avg_price": "760.00",
                    "price_band": "599-1099元",
                    "top_hot_sales_qty": 980,
                    "promo_mechanism": "满赠真丝发圈",
                    "negative_keywords": ["发货慢"],
                },
                {
                    "record_id": "SRC-MM-W52",
                    "shop_name": "麦檬官方旗舰店",
                    "new_spu_cnt": 15,
                    "avg_price": "680.00",
                    "price_band": "499-899元",
                    "top_hot_sales_qty": 1150,
                    "promo_mechanism": "2件88折",
                    "negative_keywords": ["色差偏暗"],
                },
            ],
        }
        r_gen = await ac.post(
            "/api/v1/reports/competitors/generate",
            json=payload_4,
            headers={**ops_hdr, IDEMPOTENCY_HEADER: idem_key},
        )
        assert r_gen.status_code == 200, r_gen.text
        d_gen = r_gen.json()["data"]
        assert d_gen["publish_status"] == "PUBLISHED"
        assert len(d_gen["whitelist_shops"]) == 5
        assert len(d_gen["covered_shops"]) == 4
        assert d_gen["missing_shops"] == ["moco官方旗舰店"]
        assert len(d_gen["competitor_matrix"]) == 5

        by_shop = {m["shop_name"]: m for m in d_gen["competitor_matrix"]}
        moco = by_shop["moco官方旗舰店"]
        assert moco["collection_status"] == "NOT_COLLECTED"
        assert moco["new_spu_cnt"] is None
        assert moco["avg_price"] is None
        assert moco["top_hot_sales_qty"] is None
        assert moco["insights"] == []
        assert moco["source_record_ids"] == []

        ref_ids = {r["record_id"] for r in d_gen["data_source_refs"]}
        assert ref_ids == {"SRC-JNBY-W52", "SRC-AP-W52", "SRC-ZZ-W52", "SRC-MM-W52"}
        for sug in d_gen["ai_response_suggestions"]:
            assert len(sug["source_record_ids"]) >= 1
            assert set(sug["source_record_ids"]).issubset(ref_ids)
            assert "moco官方旗舰店" not in sug["target_shop_names"]

        # RULE-036 zero cost leakage
        raw_str = json.dumps(r_gen.json(), ensure_ascii=False)
        for k in COST_SENSITIVE_KEYS:
            assert k not in raw_str

        # Idempotent replay
        r_rep = await ac.post(
            "/api/v1/reports/competitors/generate",
            json=payload_4,
            headers={**ops_hdr, IDEMPOTENCY_HEADER: idem_key},
        )
        assert r_rep.status_code == 200
        assert r_rep.headers.get(REPLAY_HEADER) == "true"

        # Optimistic lock conflict 409 / 40901 on stale version
        r_upd = await ac.post(
            "/api/v1/reports/competitors/generate",
            json={**payload_4, "version": d_gen["version"]},
            headers=ops_hdr,
        )
        assert r_upd.status_code == 200
        new_ver = r_upd.json()["data"]["version"]
        assert new_ver == d_gen["version"] + 1

        r_stale = await ac.post(
            "/api/v1/reports/competitors/generate",
            json={**payload_4, "version": new_ver - 1},
            headers=ops_hdr,
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901

        # 5) GET summary & API-002 cockpit SUM-015 live card reflection
        r_sum = await ac.get(
            "/api/v1/reports/competitors/summary?period_type=WEEKLY&period_code=2026-W52",
            headers=gm_hdr,
        )
        assert r_sum.status_code == 200
        assert r_sum.json()["data"]["missing_shops"] == ["moco官方旗舰店"]

        r_cockpit = await ac.get("/api/v1/cockpit/overview", headers=gm_hdr)
        assert r_cockpit.status_code == 200
        gm_cards = r_cockpit.json()["data"]["business_strip"]["gm_summary_cards"]
        sum015 = next(c for c in gm_cards if c["rule_code"] == "SUM-015")
        assert "4/5" in sum015["status_label"]
        assert "1" in sum015["badge_text"]

    # 6) 10s AI timeout breaker degrades cleanly to manual draft
    async def _timeout_ai(_built: BuiltCompetitorReport) -> str:
        raise TimeoutError("simulated LLM timeout")

    to_resp = await generate_competitor_report(
        rolled_back_session,
        build_user_context(ops),
        CompetitorReportGenerateRequest(
            period_type="MONTHLY",
            period_code="2026-12",
            competitor_records=[
                CompetitorRecordInput(record_id="SRC-TO-1", shop_name="JNBY", new_spu_cnt=20)
            ],
        ),
        ai_callable=_timeout_ai,
    )
    assert to_resp.degraded_to_manual is True
    assert "降级" in to_resp.ai_action_advice


# =====================================================================
# 2. TC-026: API-028 COMPETITOR_BENCHMARK (CHK-005) & API-029 KNOWLEDGE_BASE (CHK-014) + JOB-011
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_tc026_api028_competitor_benchmark_chk005_and_api029_knowledge_base_chk014_monday_job011(
    rolled_back_session: AsyncSession,
    clean_redis_dev032: None,
) -> None:
    """TC-026 E2E: PII-masked benchmark -> CHK-005; 30d >=3 alerts w/o SOP -> CHK-014 -> SOP clears gap."""
    ops_head = _make_user("opsh32", "运营主管陈晨", "OPS", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    ops_spec = _make_user("ops32b", "渠道运营林林", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    rolled_back_session.add_all([ops_head, ops_spec])
    await rolled_back_session.flush()

    spu = ProdSpuMaster(
        spu_code=f"SPU-D32-{uuid.uuid4().hex[:5].upper()}",
        spu_name="高定羊毛拉链连衣裙",
        standard_title="2026秋冬羊毛收腰连衣裙",
        category_path="女装/连衣裙",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 81004-2022",
        safety_category="B",
        master_status="VALIDATED_ACTIVE",
        created_by=ops_head.id,
        updated_by=ops_head.id,
    )
    rolled_back_session.add(spu)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    ops_hdr = {"Authorization": f"Bearer {_tok(ops_spec)}"}
    head_hdr = {"Authorization": f"Bearer {_tok(ops_head)}"}

    def _build_reviews(total: int, bad_cnt: int, include_pii: bool) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for i in range(total):
            if i < bad_cnt:
                txt = (
                    "拉链卡顿走线开线太失望了，联系我13812345678退货"
                    if include_pii and i == 0
                    else "拉链卡顿且袖口有线头脱线，做工需要改进"
                )
                out.append(
                    {
                        "channel_code": "TMALL",
                        "buyer_nick": "王小美13812345678" if include_pii else "匿名买家",
                        "content": txt,
                        "rating": 1,
                    }
                )
            else:
                out.append(
                    {
                        "channel_code": "DOUYIN",
                        "buyer_nick": "李四",
                        "content": "版型显瘦垂感好，面料柔软舒服喜欢！",
                        "rating": 5,
                    }
                )
        return out

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1) Small-sample batch (<20) -> sample_size_insufficient=True, NO CHK-005 alert!
        r_small = await ac.post(
            "/api/v1/ops/reviews/cluster-and-benchmark",
            json={
                "mode": "COMPETITOR_BENCHMARK",
                "spu_code": spu.spu_code,
                "competitor_brand": "JNBY",
                "period_code": "2026-W51",
                "self_reviews_payload": _build_reviews(10, 3, True),
                "competitor_reviews_payload": _build_reviews(10, 0, False),
            },
            headers=ops_hdr,
        )
        assert r_small.status_code == 200, r_small.text
        d_sm = r_small.json()["data"]
        assert d_sm["sample_size_insufficient"] is True
        assert d_sm["chk005_ticket_no"] is None
        assert "13812345678" not in json.dumps(r_small.json(), ensure_ascii=False)

        # 2) TC-026 full sample (25 self with 16% workmanship negative vs 25 JNBY with 4%) -> CHK-005!
        r_bench = await ac.post(
            "/api/v1/ops/reviews/cluster-and-benchmark",
            json={
                "mode": "COMPETITOR_BENCHMARK",
                "spu_code": spu.spu_code,
                "competitor_brand": "JNBY",
                "period_code": "2026-W52",
                "self_reviews_payload": _build_reviews(25, 4, True),
                "competitor_reviews_payload": _build_reviews(25, 1, False),
                "publish_now": True,
            },
            headers=ops_hdr,
        )
        assert r_bench.status_code == 200, r_bench.text
        d_b = r_bench.json()["data"]
        assert d_b["sample_size_insufficient"] is False
        assert d_b["competitor_brand"] == "JNBY"
        assert d_b["competitor_shop_name"] == "JNBY官方旗舰店"
        assert d_b["pii_redaction_summary"]["masked_phone_cnt"] >= 1
        assert "13812345678" not in json.dumps(r_bench.json(), ensure_ascii=False)
        assert len(d_b["self_only_pain_points"]) >= 1
        assert d_b["self_only_pain_points"][0]["theme_code"] == "WORKMANSHIP"
        assert d_b["chk005_ticket_no"] is not None

        tkt_005 = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == d_b["chk005_ticket_no"])
            )
        ).scalar_one()
        assert tkt_005.rule_code == "CHK-005"
        assert tkt_005.severity_level == "LOW"

        # List competitor benchmarks via GET /ops/reviews/insights?insight_type=COMPETITOR_EVAL_BENCH
        r_list_b = await ac.get(
            f"/api/v1/ops/reviews/insights?insight_type=COMPETITOR_EVAL_BENCH&spu_code={spu.spu_code}",
            headers=ops_hdr,
        )
        assert r_list_b.status_code == 200
        assert r_list_b.json()["data"]["total"] >= 1

        # 3) TC-026 Part B: Seed 4 recent CHK-009 alerts within 30 days -> Monday JOB-011 triggers CHK-014!
        now_sh = datetime.now(SHANGHAI_TZ)
        for i in range(4):
            rolled_back_session.add(
                GovAlertTicket(
                    ticket_no=f"TKT-D32-C09-{i}-{uuid.uuid4().hex[:6].upper()}",
                    rule_code="CHK-009",
                    dept_name="运营组",
                    severity_level="LOW",
                    target_entity_type="SPU",
                    target_entity_key=f"{spu.spu_code}-{i}",
                    error_summary=f"自然流量异常波动#{i}",
                    assignee_user_id=ops_head.id,
                    notify_roles_snapshot="运营主管",
                    sla_deadline=now_sh + timedelta(hours=72),
                    ticket_status="CLOSED",
                    created_at=now_sh - timedelta(days=i + 1),
                    created_by=ops_head.id,
                    updated_by=ops_head.id,
                )
            )
        await rolled_back_session.flush()

        # Verify Redis lock contention returns SKIPPED_LOCKED
        redis_cli = get_redis()
        lock_key = RedisKeys.job_lock_key(MONDAY_GOVERNANCE_CHK014_LOCK_NAME)
        await redis_cli.set(lock_key, "held-by-other-worker", ex=60)
        locked_res = await run_monday_governance_chk014_job(
            rolled_back_session, redis_client=redis_cli
        )
        assert locked_res["status"] == "SKIPPED_LOCKED"
        await redis_cli.delete(lock_key)

        # Execute Monday JOB-011 cleanly -> detects CHK-009 (>=3 hits w/o SOP) & triggers CHK-014!
        job_res = await run_monday_governance_chk014_job(
            rolled_back_session, redis_client=redis_cli
        )
        assert job_res["status"] == "COMPLETED"
        assert "CHK-009" in job_res["uncovered_rules"]
        assert len(job_res["generated_tickets"]) >= 1
        tkt_014 = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == job_res["generated_tickets"][0])
            )
        ).scalar_one()
        assert tkt_014.rule_code == "CHK-014"
        assert tkt_014.severity_level == "LOW"

        # 4) Publish 3 Knowledge Base entries (SOP_REVIEW for CHK-009, WEEKLY_SELLING_POINT, AI_PROMPT)
        r_sop = await ac.post(
            "/api/v1/ops/team-progress-and-knowledge",
            json={
                "domain": "KNOWLEDGE_BASE",
                "action": "PUBLISH",
                "knowledge_category": "SOP_REVIEW",
                "title": "CHK-009 流量下滑四步定位与主图改版复盘SOP",
                "content_markdown": (
                    "1. 核对近7天点击率与转化率；2. 排查竞品大促分流；"
                    "3. 替换首图核心卖点；4. 复盘沉淀。"
                ),
                "tags": ["流量复盘", "主图优化", "CHK-009"],
                "linked_rule_codes": ["CHK-009"],
                "applicable_channels": ["TMALL", "DOUYIN"],
            },
            headers=head_hdr,
        )
        assert r_sop.status_code == 200, r_sop.text
        sop_item = r_sop.json()["data"]["knowledge_item"]
        assert sop_item["knowledge_category"] == "SOP_REVIEW"
        assert sop_item["record_category"] == "KNOWLEDGE_SOP"
        assert sop_item["linked_rule_codes"] == ["CHK-009"]
        sop_id = sop_item["record_id"]
        sop_ver = sop_item["version"]

        r_spt = await ac.post(
            "/api/v1/ops/team-progress-and-knowledge",
            json={
                "domain": "KNOWLEDGE_BASE",
                "action": "PUBLISH",
                "knowledge_category": "WEEKLY_SELLING_POINT",
                "title": "W52 羊毛连衣裙核心卖点卡",
                "content_markdown": "核心卖点：100%澳毛高支精纺、立体收腰显瘦3cm、防静电阻燃内衬。",
                "tags": ["新品卖点", "羊毛裙"],
                "spu_code": spu.spu_code,
            },
            headers=ops_hdr,
        )
        assert r_spt.status_code == 200

        r_prm = await ac.post(
            "/api/v1/ops/team-progress-and-knowledge",
            json={
                "domain": "KNOWLEDGE_BASE",
                "action": "PUBLISH",
                "knowledge_category": "AI_PROMPT_TEMPLATE",
                "title": "抖音千川高点击率首图卖点提炼 Prompt",
                "content_markdown": "角色：资深女装视觉文案专家；输入：吊牌成分+目标人群；输出：3条12字内卖点钩子。",
                "tags": ["Prompt", "千川"],
            },
            headers=ops_hdr,
        )
        assert r_prm.status_code == 200

        # 5) Search/filter knowledge base + 1-click reuse increments reuse_count + stale version 40901
        r_kb_list = await ac.get(
            "/api/v1/ops/knowledge-base?category=SOP_REVIEW&linked_rule_code=CHK-009&keyword=流量",
            headers=ops_hdr,
        )
        assert r_kb_list.status_code == 200
        d_kb = r_kb_list.json()["data"]
        assert d_kb["total"] == 1
        assert d_kb["summary"]["sop_review_cnt"] >= 1
        assert d_kb["summary"]["weekly_selling_point_cnt"] >= 1
        assert d_kb["summary"]["ai_prompt_cnt"] >= 1

        r_reuse = await ac.post(f"/api/v1/ops/knowledge-base/{sop_id}/reuse", headers=ops_hdr)
        assert r_reuse.status_code == 200
        assert r_reuse.json()["data"]["reuse_count"] == 1
        assert r_reuse.json()["data"]["version"] == sop_ver + 1

        r_kb_409 = await ac.post(
            "/api/v1/ops/team-progress-and-knowledge",
            json={
                "domain": "KNOWLEDGE_BASE",
                "action": "PUBLISH",
                "record_id": sop_id,
                "knowledge_category": "SOP_REVIEW",
                "title": "旧版本覆盖尝试",
                "content_markdown": "测试并发冲突",
                "version": sop_ver,
            },
            headers=head_hdr,
        )
        assert r_kb_409.status_code == 409
        assert r_kb_409.json()["code"] == 40901

        # 6) Re-run PATROL_SOP_GAP -> CHK-009 is now covered_by_sop=True (0 new CHK-014 tickets!)
        r_patrol_after = await ac.post(
            "/api/v1/ops/knowledge-base/patrol-sop-gap",
            json={"window_days": 30, "min_repeat_cnt": 3},
            headers=head_hdr,
        )
        assert r_patrol_after.status_code == 200
        d_after = r_patrol_after.json()["data"]
        chk009_gap = next(g for g in d_after["sop_gaps"] if g["rule_code"] == "CHK-009")
        assert chk009_gap["covered_by_sop"] is True
        assert chk009_gap["chk014_ticket_no"] is None
        assert d_after["generated_tickets"] == []

        # RULE-036 zero cost leakage & audit trail verified
        raw_kb_str = json.dumps(r_kb_list.json(), ensure_ascii=False)
        for k in COST_SENSITIVE_KEYS:
            assert k not in raw_kb_str

        audits = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(
                    GovAuditLog.action_code.in_(
                        ("COMPETITOR_REVIEW_BENCHMARK", "KNOWLEDGE_ENTRY_PUBLISHED", "KNOWLEDGE_SOP_GAP_PATROL")
                    )
                )
            )
        ).scalars().all()
        assert len(audits) >= 3
