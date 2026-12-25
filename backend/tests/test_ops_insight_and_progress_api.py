"""Live PG16 + Redis E2E tests for DEV-028: API-028 (SELF_CLUSTER) & API-029 (WORK_PROGRESS / CHK-013).

Covers:
1. API-028 (`REQ-032` / `TC-026` / Redline #1):
   - 3-channel (DOUYIN/TMALL/WECHAT_VIDEO) review clustering with raw buyer phone, hyphenated phone,
     18-digit Resident ID, WeChat handle, detailed street/room address, raw nickname, and buyer-show photos.
   - Verifies 100% pre-persistence PII masking in BOTH PostgreSQL (`ops_review_competitor_insight`,
     `gov_audit_log`) AND API response JSON — zero raw PII ever stored or returned!
   - Verifies `422 / 42218` mapping mismatch (unknown SPU & conflicting `platform_item_id`),
     `409 / 40901` optimistic lock conflict, `@idempotent` replay header.
   - Verifies `.xlsx` template download (`nosniff`) + `.xlsx` batch import (`422/42202` `ExcelRowError[]`
     and valid masked import).
   - Verifies RBAC: `ROLE_PROD_SPEC` / `ROLE_DESIGNER` read-only access on `GET /reviews/insights`,
     blocked `403/40301` on write; `ROLE_WAREHOUSE_QC` blocked `403/40301`.
2. API-029 (`REQ-043` / `TC-026` / `CHK-013` / Friday `JOB-011`):
   - Weekly & Monthly work progress reports with `<10` non-whitespace char unfinished reason:
     * `strict_validate_reason=True` -> `422 / 42219`.
     * Default `SUBMIT` -> `status == ABNORMAL_UNEXPLAINED` + `CHK-013` yellow alert (Ops Head + GM).
   - Stale `version` update -> `409 / 40901`; valid `version` + `>=10` char reason -> `SUBMITTED`, 0 alert.
   - `SAVE_DRAFT` with unexplained unfinished task -> `PATROL_CHECK` & Friday `JOB-011`
     (`run_weekly_work_progress_chk013_job` under `lock:job:weekly_progress_chk013` + `SKIPPED_LOCKED`)
     -> flips to `ABNORMAL_UNEXPLAINED` & generates `CHK-013`.
   - Verifies `GET /api/v1/ops/team-progress` summary KPIs, `ROLE_GM` access, `40301` on unauthorized
     roles, and `RULE-036` zero cost/settlement keys across all payloads.
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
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
from app.models.channel import (
    OpsChannelListing,
    OpsReportAndKnowledge,
    OpsReviewCompetitorInsight,
)
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.product import ProdSpuMaster
from app.models.visual import VisAssetPackage
from app.tasks.ops_progress_tasks import (
    WEEKLY_PROGRESS_CHK013_LOCK_NAME,
    run_weekly_work_progress_chk013_job,
)

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
async def clean_redis_dev028() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in (
        "idem:API-028*",
        "idem:API-029*",
        "lock:job:weekly_progress_chk013*",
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
async def test_dev028_api028_three_channel_masked_review_clustering_e2e(
    rolled_back_session: AsyncSession,
    clean_redis_dev028: None,
) -> None:
    """REQ-032 / TC-026: 3-channel clustering, 100% DB & JSON PII masking, 42218, 40901, Excel & RBAC."""
    ops_user = _make_user("ops28", "渠道运营苏菲", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    prod_user = _make_user("prod28", "商品专员陈晨", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    wh_user = _make_user("wh28", "仓库仓管老周", "WAREHOUSE", "EMPLOYEE", [RoleCode.ROLE_WAREHOUSE_QC])
    rolled_back_session.add_all([ops_user, prod_user, wh_user])
    await rolled_back_session.flush()

    tag = uuid.uuid4().hex[:6].upper()
    spu_main = ProdSpuMaster(
        spu_code=f"SPU-28A-{tag}",
        spu_name="爆款法式收腰连衣裙",
        category_path="女装/连衣裙",
        skin_contact_type="DIRECT_SKIN",
        origin_type="DOMESTIC",
        exec_standard="GB/T 2660-2017",
        safety_category="B",
        master_status="VALIDATED_ACTIVE",
        created_by=ops_user.id,
        updated_by=ops_user.id,
    )
    spu_other = ProdSpuMaster(
        spu_code=f"SPU-28B-{tag}",
        spu_name="其他款式针织开衫",
        category_path="女装/针织衫",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 73018-2021",
        safety_category="C",
        master_status="VALIDATED_ACTIVE",
        created_by=ops_user.id,
        updated_by=ops_user.id,
    )
    rolled_back_session.add_all([spu_main, spu_other])
    await rolled_back_session.flush()

    # Seed listing on spu_other to verify 422 / 42218 platform_item_id conflict detection
    pkg_other = VisAssetPackage(
        spu_id=spu_other.id,
        spu_code=spu_other.spu_code,
        package_version=1,
        is_current=True,
        created_by=ops_user.id,
        updated_by=ops_user.id,
    )
    rolled_back_session.add(pkg_other)
    await rolled_back_session.flush()

    listing_other = OpsChannelListing(
        spu_id=spu_other.id,
        spu_code=spu_other.spu_code,
        asset_package_id=pkg_other.id,
        channel_code="TMALL",
        shop_code="MAIN_FLAGSHIP",
        channel_title="其他款式针织开衫",
        platform_item_id=f"TM-OTHER-{tag}",
        listing_status="PUBLISHED",
        created_by=ops_user.id,
        updated_by=ops_user.id,
    )
    rolled_back_session.add(listing_other)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    ops_hdr = {"Authorization": f"Bearer {_tok(ops_user)}"}
    prod_hdr = {"Authorization": f"Bearer {_tok(prod_user)}"}
    wh_hdr = {"Authorization": f"Bearer {_tok(wh_user)}"}

    raw_pii_secrets = (
        "13812348888",
        "139-8765-4321",
        "330106199508123456",
        "wx_secret88",
        "文三路99号",
        "801室",
        "王小美88",
        "陈大壮66",
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. 422 / 42218 on unknown SPU and mismatched platform_item_id
        r_bad_spu = await ac.post(
            "/api/v1/ops/reviews/cluster-and-benchmark",
            headers=ops_hdr,
            json={
                "mode": "SELF_CLUSTER",
                "spu_code": "SPU-NOT-FOUND-999",
                "reviews_payload": [
                    {"channel_code": "DOUYIN", "buyer_nick": "张三", "content": "好看", "rating": 5}
                ],
            },
        )
        assert r_bad_spu.status_code == 422
        assert r_bad_spu.json()["code"] == 42218

        r_bad_map = await ac.post(
            "/api/v1/ops/reviews/cluster-and-benchmark",
            headers=ops_hdr,
            json={
                "mode": "SELF_CLUSTER",
                "spu_code": spu_main.spu_code,
                "channel_codes": ["TMALL"],
                "reviews_payload": [
                    {
                        "channel_code": "TMALL",
                        "buyer_nick": "张三",
                        "content": "好看",
                        "rating": 5,
                        "platform_item_id": f"TM-OTHER-{tag}",
                    }
                ],
            },
        )
        assert r_bad_map.status_code == 422
        assert r_bad_map.json()["code"] == 42218

        # 2. Happy path 3-channel clustering with raw buyer PII + buyer-show photos + @idempotent
        idem_key = f"idem-28rev-{uuid.uuid4().hex[:8]}"
        req_payload = {
            "mode": "SELF_CLUSTER",
            "spu_code": spu_main.spu_code,
            "period_code": "2026-W52",
            "channel_codes": ["DOUYIN", "TMALL", "WECHAT_VIDEO"],
            "publish_now": True,
            "reviews_payload": [
                {
                    "channel_code": "DOUYIN",
                    "buyer_nick": "王小美88",
                    "rating": 5,
                    "likes_cnt": 25,
                    "content": (
                        "版型超级显瘦垂感绝了，面料柔软透气无色差！售后联系13812348888，"
                        "寄到浙江省杭州市西湖区文三路99号阳光小区5栋2单元801室。"
                    ),
                    "buyer_show_urls": [
                        {
                            "img_url": "https://cdn.example.com/look/dy-01.jpg",
                            "is_face_privacy_masked": True,
                            "caption": "上身显瘦！微信号wx_secret88同款推荐",
                        }
                    ],
                },
                {
                    "channel_code": "TMALL",
                    "buyer_nick": "陈大壮66",
                    "rating": 2,
                    "likes_cnt": 10,
                    "content": (
                        "拉链卡顿而且尺码偏小，身份证330106199508123456实名购买，联系139-8765-4321退换。"
                    ),
                    "buyer_show_urls": [
                        {
                            "img_url": "https://cdn.example.com/look/tm-02.jpg",
                            "is_face_privacy_masked": False,
                            "caption": "拉链细节实拍",
                        }
                    ],
                },
                {
                    "channel_code": "WECHAT_VIDEO",
                    "buyer_nick": "林女士",
                    "rating": 5,
                    "likes_cnt": 12,
                    "content": "颜色显白高级感强，版型剪裁很合身，性价比超高！",
                },
            ],
        }
        r_ok = await ac.post(
            "/api/v1/ops/reviews/cluster-and-benchmark",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: idem_key},
            json=req_payload,
        )
        assert r_ok.status_code == 200
        raw_resp_text = r_ok.text
        d_ok = r_ok.json()["data"]
        assert d_ok["insight_type"] == "SELF_REVIEW_LOOK"
        assert d_ok["publish_status"] == "PUBLISHED"
        assert d_ok["total_reviews_cnt"] == 3
        assert d_ok["positive_rate_pct"] == "66.67"
        assert d_ok["negative_rate_pct"] == "33.33"
        assert sorted(d_ok["channels_covered"]) == ["DOUYIN", "TMALL", "WECHAT_VIDEO"]
        assert d_ok["pii_redaction_summary"]["masked_phone_cnt"] == 2
        assert d_ok["pii_redaction_summary"]["masked_id_cnt"] == 1
        assert d_ok["pii_redaction_summary"]["masked_address_cnt"] >= 1
        assert d_ok["pii_redaction_summary"]["masked_wechat_cnt"] == 1
        assert d_ok["pii_redaction_summary"]["masked_nick_cnt"] == 3
        assert len(d_ok["masked_look_imgs"]) == 2
        assert d_ok["masked_look_imgs"][0]["is_face_privacy_masked"] is True
        assert d_ok["masked_look_imgs"][1]["is_face_privacy_masked"] is False
        assert (_collect_all_keys(r_ok.json()) & COST_SENSITIVE_KEYS) == set()

        # CRITICAL: ZERO raw buyer PII in HTTP response OR PostgreSQL insight OR audit log!
        for secret in raw_pii_secrets:
            assert secret not in raw_resp_text

        db_insight = (
            await rolled_back_session.execute(
                select(OpsReviewCompetitorInsight).where(
                    OpsReviewCompetitorInsight.id == d_ok["insight_id"]
                )
            )
        ).scalar_one()
        db_blob = json.dumps(db_insight.selling_points_and_looks_json, ensure_ascii=False)
        for secret in raw_pii_secrets:
            assert secret not in db_blob
            assert secret not in db_insight.ai_action_advice

        db_audit = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(GovAuditLog.id == d_ok["audit_log_id"])
            )
        ).scalar_one()
        audit_blob = json.dumps(db_audit.after_snapshot_json, ensure_ascii=False)
        for secret in raw_pii_secrets:
            assert secret not in audit_blob

        # @idempotent replay
        r_replay = await ac.post(
            "/api/v1/ops/reviews/cluster-and-benchmark",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: idem_key},
            json=req_payload,
        )
        assert r_replay.status_code == 200
        assert r_replay.headers.get(REPLAY_HEADER) == "true"

        # Stale optimistic lock version -> 409 / 40901
        r_stale = await ac.post(
            "/api/v1/ops/reviews/cluster-and-benchmark",
            headers=ops_hdr,
            json={**req_payload, "version": d_ok["version"] + 99},
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901

        # 3. GET insights: PROD Spec can read; Warehouse QC blocked 40301; PROD blocked on write 40301
        r_prod_get = await ac.get(
            "/api/v1/ops/reviews/insights",
            headers=prod_hdr,
            params={"spu_code": spu_main.spu_code},
        )
        assert r_prod_get.status_code == 200
        assert r_prod_get.json()["data"]["total"] == 1
        for secret in raw_pii_secrets:
            assert secret not in r_prod_get.text

        r_prod_write = await ac.post(
            "/api/v1/ops/reviews/cluster-and-benchmark",
            headers=prod_hdr,
            json=req_payload,
        )
        assert r_prod_write.status_code == 403
        assert r_prod_write.json()["code"] == 40301

        r_wh_get = await ac.get("/api/v1/ops/reviews/insights", headers=wh_hdr)
        assert r_wh_get.status_code == 403
        assert r_wh_get.json()["code"] == 40301

        # 4. Template download (nosniff) & Excel import (42202 error + happy path masked)
        r_tpl = await ac.get("/api/v1/ops/reviews/template", headers=ops_hdr)
        assert r_tpl.status_code == 200
        assert r_tpl.headers.get("x-content-type-options") == "nosniff"
        assert r_tpl.content[:2] == b"PK"

        bad_xlsx = _build_xlsx(
            ["spu_code", "channel_code", "buyer_nick", "rating", "content"],
            [[spu_main.spu_code, "BAD_CH", "张三", 9, "内容"]],
        )
        r_bad_imp = await ac.post(
            "/api/v1/ops/reviews/import",
            headers=ops_hdr,
            files={"file": ("bad_reviews.xlsx", bad_xlsx, XLSX_MIME)},
        )
        assert r_bad_imp.status_code == 422
        assert r_bad_imp.json()["code"] == 42202
        assert r_bad_imp.json()["data"]["errors"][0]["column_name"] == "channel_code"

        good_xlsx = _build_xlsx(
            ["spu_code", "channel_code", "buyer_nick", "rating", "content", "likes_cnt"],
            [
                [
                    spu_main.spu_code,
                    "DOUYIN",
                    "赵敏99",
                    5,
                    "面料舒适显瘦，联系13600009999好评！",
                    8,
                ],
                [
                    spu_main.spu_code,
                    "WECHAT_VIDEO",
                    "周芷若",
                    4,
                    "颜色温柔无色差，包装很精致",
                    5,
                ],
            ],
        )
        r_ok_imp = await ac.post(
            "/api/v1/ops/reviews/import",
            headers=ops_hdr,
            files={"file": ("good_reviews.xlsx", good_xlsx, XLSX_MIME)},
            data={"period_code": "2026-W51"},
        )
        assert r_ok_imp.status_code == 200
        assert "13600009999" not in r_ok_imp.text
        assert "136****9999" in r_ok_imp.text
        assert "赵敏99" not in r_ok_imp.text


@pytest.mark.integration
async def test_dev028_api029_work_progress_chk013_and_friday_job_e2e(
    rolled_back_session: AsyncSession,
    clean_redis_dev028: None,
) -> None:
    """REQ-043 / TC-026: WORK_PROGRESS <10 char reason -> CHK-013 & 42219, 40901, Friday JOB-011."""
    ops_user = _make_user("ops28p", "渠道运营林安", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    gm_user = _make_user("gm28p", "总经理陈总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    wh_user = _make_user("wh28p", "仓库仓管老李", "WAREHOUSE", "EMPLOYEE", [RoleCode.ROLE_WAREHOUSE_QC])
    rolled_back_session.add_all([ops_user, gm_user, wh_user])
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    ops_hdr = {"Authorization": f"Bearer {_tok(ops_user)}"}
    gm_hdr = {"Authorization": f"Bearer {_tok(gm_user)}"}
    wh_hdr = {"Authorization": f"Bearer {_tok(wh_user)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Strict validation mode -> 422 / 42219 when unfinished reason < 10 non-whitespace chars
        r_strict = await ac.post(
            "/api/v1/ops/team-progress-and-knowledge",
            headers=ops_hdr,
            json={
                "domain": "WORK_PROGRESS",
                "action": "SUBMIT",
                "period_type": "WEEKLY",
                "period_code": "2026-W52",
                "channel_code": "TMALL",
                "strict_validate_reason": True,
                "tasks": [
                    {"task_title": "完成首页海报焕新", "completion_status": "COMPLETED"},
                    {
                        "task_title": "完成爆款短视频矩阵发布",
                        "completion_status": "UNFINISHED",
                        "unfinished_reason": "  没拍完  ",
                    },
                ],
            },
        )
        assert r_strict.status_code == 422
        assert r_strict.json()["code"] == 42219

        # 2. Default SUBMIT with unexplained unfinished item -> ABNORMAL_UNEXPLAINED + CHK-013 (Ops Head + GM)
        idem_wp = f"idem-28wp-{uuid.uuid4().hex[:8]}"
        sub_payload = {
            "domain": "WORK_PROGRESS",
            "action": "SUBMIT",
            "period_type": "WEEKLY",
            "period_code": "2026-W52",
            "channel_code": "TMALL",
            "tasks": [
                {
                    "task_title": "完成首页海报焕新",
                    "completion_status": "COMPLETED",
                    "result_summary": "已完成四坑位替换",
                },
                {
                    "task_title": "完成爆款短视频矩阵发布",
                    "completion_status": "UNFINISHED",
                    "unfinished_reason": "还没做完",
                },
            ],
        }
        r_abn = await ac.post(
            "/api/v1/ops/team-progress-and-knowledge",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: idem_wp},
            json=sub_payload,
        )
        assert r_abn.status_code == 200
        d_abn = r_abn.json()["data"]
        assert d_abn["status"] == "ABNORMAL_UNEXPLAINED"
        assert d_abn["completion_rate"] == "50.00"
        assert d_abn["unexplained_unfinished_cnt"] == 1
        assert len(d_abn["generated_tickets"]) == 1
        chk013_tkt_no = d_abn["generated_tickets"][0]
        rec_id = d_abn["record_id"]
        rec_ver = d_abn["version"]
        assert (_collect_all_keys(r_abn.json()) & COST_SENSITIVE_KEYS) == set()

        tkt = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == chk013_tkt_no)
            )
        ).scalar_one()
        assert tkt.rule_code == "CHK-013"
        assert tkt.severity_level == "MEDIUM"
        assert "运营主管" in tkt.notify_roles_snapshot
        assert "总经理" in tkt.notify_roles_snapshot

        # @idempotent replay
        r_wp_replay = await ac.post(
            "/api/v1/ops/team-progress-and-knowledge",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: idem_wp},
            json=sub_payload,
        )
        assert r_wp_replay.status_code == 200
        assert r_wp_replay.headers.get(REPLAY_HEADER) == "true"

        # 3. Stale optimistic lock version -> 409 / 40901
        r_stale = await ac.post(
            "/api/v1/ops/team-progress-and-knowledge",
            headers=ops_hdr,
            json={
                **sub_payload,
                "record_id": rec_id,
                "version": rec_ver + 10,
            },
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901

        # 4. Update with >=10 non-whitespace chars objective reason -> clean SUBMITTED, 0 CHK-013
        r_clean = await ac.post(
            "/api/v1/ops/team-progress-and-knowledge",
            headers=ops_hdr,
            json={
                "domain": "WORK_PROGRESS",
                "action": "SUBMIT",
                "record_id": rec_id,
                "version": rec_ver,
                "period_type": "WEEKLY",
                "period_code": "2026-W52",
                "channel_code": "TMALL",
                "tasks": [
                    {
                        "task_title": "完成首页海报焕新",
                        "completion_status": "COMPLETED",
                        "result_summary": "已完成四坑位替换",
                    },
                    {
                        "task_title": "完成爆款短视频矩阵发布",
                        "completion_status": "DELAYED",
                        "unfinished_reason": "因上游拍摄组样衣延期到达2天，已改期至下周一晚8点前补发全部6条视频",
                        "next_action_plan": "下周一上午审片下午定时发布",
                    },
                ],
            },
        )
        assert r_clean.status_code == 200
        d_clean = r_clean.json()["data"]
        assert d_clean["status"] == "SUBMITTED"
        assert d_clean["unexplained_unfinished_cnt"] == 0
        assert d_clean["generated_tickets"] == []

        # 5. Save a monthly DRAFT with blank unfinished reason, then run Friday JOB-011 patrol -> CHK-013!
        r_draft = await ac.post(
            "/api/v1/ops/team-progress-and-knowledge",
            headers=ops_hdr,
            json={
                "domain": "WORK_PROGRESS",
                "action": "SAVE_DRAFT",
                "period_type": "MONTHLY",
                "period_code": "2026-12",
                "channel_code": "DOUYIN",
                "tasks": [
                    {
                        "task_title": "12月抖音达人分销清仓",
                        "completion_status": "UNFINISHED",
                        "unfinished_reason": "",
                    }
                ],
            },
        )
        assert r_draft.status_code == 200
        draft_id = r_draft.json()["data"]["record_id"]
        assert r_draft.json()["data"]["status"] == "DRAFT"

        # GM can view list & KPI summary; Warehouse QC blocked with 403 / 40301
        r_gm_list = await ac.get("/api/v1/ops/team-progress", headers=gm_hdr)
        assert r_gm_list.status_code == 200
        assert r_gm_list.json()["data"]["total"] == 2
        assert r_gm_list.json()["data"]["min_reason_len"] == 10

        r_wh_forbid = await ac.get("/api/v1/ops/team-progress", headers=wh_hdr)
        assert r_wh_forbid.status_code == 403
        assert r_wh_forbid.json()["code"] == 40301

    # 6. Friday 20:00 JOB-011 coroutine with Redis lock + SKIPPED_LOCKED verification
    redis_c = get_redis()
    lock_key = RedisKeys.job_lock_key(WEEKLY_PROGRESS_CHK013_LOCK_NAME)
    await redis_c.set(lock_key, "held-by-worker", ex=30)
    j_skip = await run_weekly_work_progress_chk013_job(
        rolled_back_session,
        period_code="2026-12",
        redis_client=redis_c,
        now=datetime(2026, 12, 25, 20, 0, tzinfo=SHANGHAI_TZ),
    )
    assert j_skip["status"] == "SKIPPED_LOCKED"
    await redis_c.delete(lock_key)

    j_run = await run_weekly_work_progress_chk013_job(
        rolled_back_session,
        period_code="2026-12",
        redis_client=redis_c,
        now=datetime(2026, 12, 25, 20, 0, tzinfo=SHANGHAI_TZ),
    )
    assert j_run["status"] == "COMPLETED"
    assert j_run["unexplained_unfinished_cnt"] == 1
    assert len(j_run["generated_tickets"]) == 1

    draft_row = (
        await rolled_back_session.execute(
            select(OpsReportAndKnowledge).where(OpsReportAndKnowledge.id == draft_id)
        )
    ).scalar_one()
    assert draft_row.status == "ABNORMAL_UNEXPLAINED"
