"""Live PG16 + Redis E2E tests for DEV-022 Business Reports (API-005 & API-007 / TC-005 & TC-007).

Covers:
1. TC-005 (`API-005` Sales Summary):
   - JSON upload + pure-Decimal calculation (`TMALL 80.00% gap 20000.00`, `XIAOHONGSHU target=0 -> None`).
   - `.xlsx` template download & `.xlsx` batch import + row/column `ExcelRowError[]` (`422 / 42202`)
     verifying existing published report remains intact on bad upload.
   - Optimistic lock `409 / 40901` on stale report version + `@idempotent` replay.
   - Channel DataScope block (`403 / 40301`) when `ROLE_OPS_CHANNEL` uploads unmanaged channel.
2. TC-007 (`API-007` 4-Platform Ad ROI Funnel & GM-Only Target Lock):
   - Provisional `target_confirmed_by_gm=False` with seeded `SUM-016` targets (`35/15/15/15`).
   - `IMPORT_ANALYZE` + `.xlsx` import + `.xlsx` template + `422 / 42205` (`clicks > impressions`).
   - Non-GM (`ROLE_OPS_CHANNEL` & `ROLE_DEPT_HEAD(OPS)`) attempting `GM_CONFIRM_TARGETS` or
     `PUT /ad-roi/targets` -> **`403 / 40302`** + durable `GM_ONLY_ROI_LOCK_DENIED` audit log!
   - `ROLE_GM` locks updated targets -> persists `cfg_check_rule_dict(SUM-016)` (`gm_confirmed=True`),
     invalidates `RuleLoader` cache, enforces `40901` on stale `rule_version`, immediately updates
     `GET /ad-roi/summary` & `API-002` cockpit `SUM-016` card (`"已锁定目标"`).
3. RBAC & RULE-036 physical cost redline (`40101` unauth, `40301` `ROLE_DESIGNER` / `ROLE_CS_SPEC`,
   zero cost keys in any response).
"""

from __future__ import annotations

import io
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER
from app.core.redis_client import close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.governance import GovAuditLog, SysUser


@pytest.fixture
async def clean_redis_dev022() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in ("idem:API-005*", "idem:API-007*", "cfg:rules:*"):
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
    *,
    managed_channels: list[str] | None = None,
) -> SysUser:
    return SysUser(
        username=f"{prefix}_{uuid.uuid4().hex[:8]}",
        real_name=real_name,
        dept_code=dept_code,
        tier_level=tier_level,
        role_codes_json=[r.value for r in roles],
        managed_channels_json=managed_channels or [],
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


def _build_xlsx_bytes(rows: list[list[Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


# =====================================================================
# 1. TC-005: API-005 Multi-Channel Sales Summary, Excel Import & DataScope
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_tc005_sales_upload_excel_errors_idempotency_version_and_scope(
    rolled_back_session: AsyncSession,
    clean_redis_dev022: None,
) -> None:
    """TC-005 full flow: JSON upload, target=0 null guard, xlsx import/errors, 40901, DataScope."""
    ops_head = _make_user("ops_h", "运营主管刘主管", "OPS", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    tmall_ops = _make_user(
        "ops_tm",
        "天猫运营小周",
        "OPS",
        "EMPLOYEE",
        [RoleCode.ROLE_OPS_CHANNEL],
        managed_channels=["TMALL"],
    )
    designer = _make_user("des_rep", "美工小王", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add_all([ops_head, tmall_ops, designer])
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    oh_hdr = {"Authorization": f"Bearer {_tok(ops_head)}"}
    tm_hdr = {"Authorization": f"Bearer {_tok(tmall_ops)}"}
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Unauth -> 401/40101; Designer -> 403/40301
        assert (await ac.get("/api/v1/reports/sales/summary")).status_code == 401
        r_forb = await ac.get("/api/v1/reports/sales/summary", headers=des_hdr)
        assert r_forb.status_code == 403
        assert r_forb.json()["code"] == 40301

        # Template download returns valid xlsx with nosniff
        r_tpl = await ac.get("/api/v1/reports/sales/template", headers=oh_hdr)
        assert r_tpl.status_code == 200
        assert r_tpl.headers.get("x-content-type-options") == "nosniff"
        assert r_tpl.content[:2] == b"PK"

        # 1) API-005 JSON upload with Idempotency-Key (TC-005 exact numbers)
        idem_key = f"dev022-sales-{uuid.uuid4().hex[:12]}"
        payload = {
            "period_type": "DAILY",
            "period_code": "2026-12-25",
            "publish": True,
            "rows": [
                {
                    "stat_date": "2026-12-25",
                    "channel_code": "TMALL",
                    "target_sales_amt": "100000.00",
                    "gross_gmv_amt": "95000.00",
                    "refund_amt": "15000.00",
                },
                {
                    "stat_date": "2026-12-25",
                    "channel_code": "XIAOHONGSHU",
                    "target_sales_amt": "0.00",
                    "gross_gmv_amt": "8000.00",
                    "refund_amt": "0.00",
                },
            ],
        }
        r1 = await ac.post(
            "/api/v1/reports/sales/upload-summarize",
            json=payload,
            headers={**oh_hdr, IDEMPOTENCY_HEADER: idem_key},
        )
        assert r1.status_code == 200, r1.text
        d1 = r1.json()["data"]
        assert d1["api_id"] == "API-005"
        assert d1["status"] == "PUBLISHED"
        assert d1["version"] == 1
        assert d1["audit_log_id"] is not None
        by_ch = {row["channel_code"]: row for row in d1["summary_table"]}
        assert by_ch["TMALL"]["net_sales_amt"] == "80000.00"
        assert by_ch["TMALL"]["completion_rate"] == "80.00"
        assert by_ch["TMALL"]["gap_amount"] == "20000.00"
        assert by_ch["XIAOHONGSHU"]["net_sales_amt"] == "8000.00"
        assert by_ch["XIAOHONGSHU"]["completion_rate"] is None
        assert by_ch["XIAOHONGSHU"]["gap_amount"] == "0.00"
        assert by_ch["XIAOHONGSHU"]["status_tag"] == "NO_TARGET"
        assert "unit_cost_price" not in str(d1)

        # Idempotent replay returns cached payload without bumping version
        r_replay = await ac.post(
            "/api/v1/reports/sales/upload-summarize",
            json=payload,
            headers={**oh_hdr, IDEMPOTENCY_HEADER: idem_key},
        )
        assert r_replay.status_code == 200
        assert r_replay.headers.get(REPLAY_HEADER) == "true"
        assert r_replay.json()["data"]["version"] == 1

        # 2) Channel DataScope: TMALL-only ops sees only TMALL on GET, and cannot upload DOUYIN
        r_tm_get = await ac.get(
            "/api/v1/reports/sales/summary",
            params={"period_type": "DAILY", "period_code": "2026-12-25"},
            headers=tm_hdr,
        )
        assert r_tm_get.status_code == 200
        assert [row["channel_code"] for row in r_tm_get.json()["data"]["summary_table"]] == ["TMALL"]

        r_tm_bad = await ac.post(
            "/api/v1/reports/sales/upload-summarize",
            json={
                "period_type": "DAILY",
                "period_code": "2026-12-25",
                "rows": [
                    {
                        "stat_date": "2026-12-25",
                        "channel_code": "DOUYIN",
                        "target_sales_amt": "10000.00",
                        "gross_gmv_amt": "12000.00",
                        "refund_amt": "0.00",
                    }
                ],
            },
            headers=tm_hdr,
        )
        assert r_tm_bad.status_code == 403
        assert r_tm_bad.json()["code"] == 40301

        # 3) Bad Excel import returns 422 / 42202 with ExcelRowError[] & keeps published doc intact
        bad_xlsx = _build_xlsx_bytes(
            [
                ["stat_date", "channel_code", "target_sales_amt", "gross_gmv_amt", "refund_amt"],
                ["2026-12-25", "TMALL", "100000.00", "-500.00", "0.00"],
                ["bad-date", "UNKNOWN_CH", "100.00", "200.00", "0.00"],
            ]
        )
        r_bad_xl = await ac.post(
            "/api/v1/reports/sales/import-excel",
            files={
                "file": (
                    "bad_sales.xlsx",
                    bad_xlsx,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            data={"period_type": "DAILY", "period_code": "2026-12-25"},
            headers=oh_hdr,
        )
        assert r_bad_xl.status_code == 422
        bad_body = r_bad_xl.json()
        assert bad_body["code"] == 42202
        assert len(bad_body["data"]["errors"]) >= 2

        # Existing published report is untouched (still version 1, net 88000.00)
        r_check = await ac.get(
            "/api/v1/reports/sales/summary",
            params={"period_type": "DAILY", "period_code": "2026-12-25"},
            headers=oh_hdr,
        )
        assert r_check.json()["data"]["version"] == 1
        assert r_check.json()["data"]["total_net_sales_amt"] == "88000.00"

        # 4) Valid Excel import updates doc to version 2; stale version 1 -> 409 / 40901
        ok_xlsx = _build_xlsx_bytes(
            [
                ["stat_date", "channel_code", "target_sales_amt", "gross_gmv_amt", "refund_amt"],
                ["2026-12-25", "TMALL", "100000.00", "110000.00", "10000.00"],
            ]
        )
        r_ok_xl = await ac.post(
            "/api/v1/reports/sales/import-excel",
            files={
                "file": (
                    "ok_sales.xlsx",
                    ok_xlsx,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            data={"period_type": "DAILY", "period_code": "2026-12-25"},
            headers=oh_hdr,
        )
        assert r_ok_xl.status_code == 200, r_ok_xl.text
        assert r_ok_xl.json()["data"]["version"] == 2
        assert r_ok_xl.json()["data"]["total_net_sales_amt"] == "100000.00"

        r_stale = await ac.post(
            "/api/v1/reports/sales/upload-summarize",
            json={**payload, "version": 1},
            headers=oh_hdr,
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901


# =====================================================================
# 2. TC-007: API-007 Ad ROI Funnel, 42205 Validation, 40302 GM Lock & Cockpit Sync
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_tc007_ad_roi_funnel_42205_gm_lock_40302_and_cockpit_linkage(
    rolled_back_session: AsyncSession,
    clean_redis_dev022: None,
) -> None:
    """TC-007 full flow: funnel analysis, 42205 clicks>impressions, 40302 non-GM, GM lock & API-002."""
    ops_emp = _make_user("ops_ad", "投放运营小陈", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    ops_head = _make_user("ops_hd", "运营主管刘主管", "OPS", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    gm_user = _make_user("gm_ad", "总经理王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    cs_spec = _make_user("cs_ad", "客服专员小赵", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    rolled_back_session.add_all([ops_emp, ops_head, gm_user, cs_spec])
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    emp_hdr = {"Authorization": f"Bearer {_tok(ops_emp)}"}
    head_hdr = {"Authorization": f"Bearer {_tok(ops_head)}"}
    gm_hdr = {"Authorization": f"Bearer {_tok(gm_user)}"}
    cs_hdr = {"Authorization": f"Bearer {_tok(cs_spec)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # CS has no ad-roi perms -> 403/40301
        r_cs = await ac.get("/api/v1/reports/ad-roi/summary", headers=cs_hdr)
        assert r_cs.status_code == 403
        assert r_cs.json()["code"] == 40301

        # Template download works
        r_tpl = await ac.get("/api/v1/reports/ad-roi/template", headers=emp_hdr)
        assert r_tpl.status_code == 200
        assert r_tpl.content[:2] == b"PK"

        # 1) Invalid funnel data (clicks > impressions, including impressions == 0) -> 422 / 42205
        for imp_val, clk_val in ((100, 500), (0, 50)):
            r_42205 = await ac.post(
                "/api/v1/reports/ad-roi/analyze-or-confirm",
                json={
                    "action": "IMPORT_ANALYZE",
                    "period_code": "2026-W52",
                    "ad_rows": [
                        {
                            "stat_date": "2026-12-25",
                            "platform_code": "QIANCHUAN_CARD",
                            "ad_cost_amt": "5000.00",
                            "gross_gmv_amt": "181000.00",
                            "impressions_cnt": imp_val,
                            "clicks_cnt": clk_val,
                            "paid_orders_cnt": 10,
                        }
                    ],
                },
                headers=emp_hdr,
            )
            assert r_42205.status_code == 422
            assert r_42205.json()["code"] == 42205

        bad_ad_xlsx = _build_xlsx_bytes(
            [
                [
                    "stat_date",
                    "platform_code",
                    "ad_cost_amt",
                    "gross_gmv_amt",
                    "impressions_cnt",
                    "clicks_cnt",
                    "paid_orders_cnt",
                ],
                ["2026-12-25", "QIANCHUAN_CARD", "5000.00", "10000.00", 0, 50, 1],
            ]
        )
        r_bad_ad_xl = await ac.post(
            "/api/v1/reports/ad-roi/import-excel",
            files={
                "file": (
                    "bad_ad_zero_imp.xlsx",
                    bad_ad_xlsx,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            data={"period_code": "2026-W52"},
            headers=emp_hdr,
        )
        assert r_bad_ad_xl.status_code == 422
        assert r_bad_ad_xl.json()["code"] == 42205

        # 2) Valid IMPORT_ANALYZE matching Spec 01 §7.4 #3 + TC-007 (provisional targets)
        r_ana = await ac.post(
            "/api/v1/reports/ad-roi/analyze-or-confirm",
            json={
                "action": "IMPORT_ANALYZE",
                "period_code": "2026-W52",
                "ad_rows": [
                    {
                        "stat_date": "2026-12-25",
                        "platform_code": "QIANCHUAN_CARD",
                        "ad_cost_amt": "5000.00",
                        "gross_gmv_amt": "181000.00",
                        "impressions_cnt": 260000,
                        "clicks_cnt": 10400,
                        "paid_orders_cnt": 145,
                    },
                    {
                        "stat_date": "2026-12-25",
                        "platform_code": "ZHITONGCHE",
                        "ad_cost_amt": "10000.00",
                        "gross_gmv_amt": "120000.00",
                        "impressions_cnt": 180000,
                        "clicks_cnt": 6800,
                        "paid_orders_cnt": 95,
                    },
                    {
                        "stat_date": "2026-12-25",
                        "platform_code": "YINLI_MOFANG",
                        "ad_cost_amt": "800.00",
                        "gross_gmv_amt": "0.00",
                        "impressions_cnt": 20000,
                        "clicks_cnt": 600,
                        "paid_orders_cnt": 0,
                    },
                ],
            },
            headers=emp_hdr,
        )
        assert r_ana.status_code == 200, r_ana.text
        d_ana = r_ana.json()["data"]
        assert d_ana["api_id"] == "API-007"
        assert d_ana["target_confirmed_by_gm"] is False
        assert d_ana["roi_targets"]["QIANCHUAN_CARD"] == "35.00"
        by_plat = {m["platform_code"]: m for m in d_ana["channel_metrics"]}
        assert by_plat["QIANCHUAN_CARD"]["actual_roi"] == "36.20"
        assert by_plat["QIANCHUAN_CARD"]["is_below_target"] is False
        assert by_plat["ZHITONGCHE"]["actual_roi"] == "12.00"
        assert by_plat["ZHITONGCHE"]["roi_diff"] == "-3.00"
        assert by_plat["ZHITONGCHE"]["is_below_target"] is True
        assert by_plat["YINLI_MOFANG"]["actual_roi"] == "0.00"
        assert by_plat["YINLI_MOFANG"]["is_zero_conversion"] is True
        assert by_plat["WECHAT_HEAT"]["actual_roi"] is None
        assert "unit_cost_price" not in str(d_ana)

        # 3) Non-GM (both OPS Employee and OPS Dept Head!) blocked with 403 / 40302 + durable audit
        r_emp_lock = await ac.post(
            "/api/v1/reports/ad-roi/analyze-or-confirm",
            json={
                "action": "GM_CONFIRM_TARGETS",
                "period_code": "2026-W52",
                "roi_targets": {"QIANCHUAN_CARD": "38.00"},
            },
            headers=emp_hdr,
        )
        assert r_emp_lock.status_code == 403
        assert r_emp_lock.json()["code"] == 40302

        r_head_lock = await ac.put(
            "/api/v1/reports/ad-roi/targets",
            json={"period_code": "2026-W52", "roi_targets": {"ZHITONGCHE": "16.00"}},
            headers=head_hdr,
        )
        assert r_head_lock.status_code == 403
        assert r_head_lock.json()["code"] == 40302

        denied_audits = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(
                    GovAuditLog.action_code == "GM_ONLY_ROI_LOCK_DENIED",
                    GovAuditLog.entity_id == "SUM-016",
                )
            )
        ).scalars().all()
        assert len(denied_audits) >= 2

        # 4) ROLE_GM confirms & locks updated ROI targets via PUT /ad-roi/targets -> 200
        init_rule_ver = d_ana["rule_version"]
        r_gm_lock = await ac.put(
            "/api/v1/reports/ad-roi/targets",
            json={
                "period_code": "2026-W52",
                "rule_version": init_rule_ver,
                "roi_targets": {
                    "QIANCHUAN_CARD": "38.00",
                    "ZHITONGCHE": "16.00",
                    "YINLI_MOFANG": "15.00",
                    "WECHAT_HEAT": "15.00",
                },
            },
            headers=gm_hdr,
        )
        assert r_gm_lock.status_code == 200, r_gm_lock.text
        d_lock = r_gm_lock.json()["data"]
        assert d_lock["target_confirmed_by_gm"] is True
        assert d_lock["rule_version"] == init_rule_ver + 1
        assert d_lock["roi_targets"]["QIANCHUAN_CARD"] == "38.00"
        assert d_lock["roi_targets"]["ZHITONGCHE"] == "16.00"
        # Qianchuan 36.20 is NOW below the locked 38.00 target (diff -1.80)!
        locked_by_p = {m["platform_code"]: m for m in d_lock["channel_metrics"]}
        assert locked_by_p["QIANCHUAN_CARD"]["roi_diff"] == "-1.80"
        assert locked_by_p["QIANCHUAN_CARD"]["is_below_target"] is True

        # Stale rule_version -> 409 / 40901
        r_stale_rule = await ac.put(
            "/api/v1/reports/ad-roi/targets",
            json={
                "period_code": "2026-W52",
                "rule_version": init_rule_ver,
                "roi_targets": {"QIANCHUAN_CARD": "40.00"},
            },
            headers=gm_hdr,
        )
        assert r_stale_rule.status_code == 409
        assert r_stale_rule.json()["code"] == 40901

        # 40901 frontend retry compatibility: {rule_version: stale, version: latest} -> 200
        r_retry_rule = await ac.put(
            "/api/v1/reports/ad-roi/targets",
            json={
                "period_code": "2026-W52",
                "rule_version": init_rule_ver,
                "version": init_rule_ver + 1,
                "roi_targets": {
                    "QIANCHUAN_CARD": "38.00",
                    "ZHITONGCHE": "16.00",
                    "YINLI_MOFANG": "15.00",
                    "WECHAT_HEAT": "15.00",
                },
            },
            headers=gm_hdr,
        )
        assert r_retry_rule.status_code == 200, r_retry_rule.text
        assert r_retry_rule.json()["data"]["rule_version"] == init_rule_ver + 2

        # 5) Cockpit API-002 immediately reflects locked SUM-016 card + `/reports?tab=ad-roi` route!
        r_ck = await ac.get("/api/v1/cockpit/dept-overview", headers=gm_hdr)
        assert r_ck.status_code == 200
        cards = {
            c["rule_code"]: c
            for c in r_ck.json()["data"]["business_strip"]["gm_summary_cards"]
        }
        assert cards["SUM-012"]["target_route"] == "/reports?tab=sales"
        assert cards["SUM-016"]["target_route"] == "/reports?tab=ad-roi"
        assert cards["SUM-016"]["badge_text"] == "已锁定目标"
        assert "38.00" in cards["SUM-016"]["status_label"]

        # 6) Valid Ad ROI Excel import works end-to-end
        ad_xlsx = _build_xlsx_bytes(
            [
                [
                    "stat_date",
                    "platform_code",
                    "ad_cost_amt",
                    "gross_gmv_amt",
                    "impressions_cnt",
                    "clicks_cnt",
                    "paid_orders_cnt",
                ],
                ["2026-12-26", "QIANCHUAN_CARD", "4000.00", "160000.00", 200000, 8000, 120],
            ]
        )
        r_ad_xl = await ac.post(
            "/api/v1/reports/ad-roi/import-excel",
            files={
                "file": (
                    "ad_roi_w52.xlsx",
                    ad_xlsx,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            data={"period_code": "2026-W53"},
            headers=emp_hdr,
        )
        assert r_ad_xl.status_code == 200, r_ad_xl.text
        d_xl = r_ad_xl.json()["data"]
        assert d_xl["period_code"] == "2026-W53"
        assert d_xl["target_confirmed_by_gm"] is True
        xl_qc = next(m for m in d_xl["channel_metrics"] if m["platform_code"] == "QIANCHUAN_CARD")
        assert xl_qc["actual_roi"] == "40.00"
        assert xl_qc["is_below_target"] is False
