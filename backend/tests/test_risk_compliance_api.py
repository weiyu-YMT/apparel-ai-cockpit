"""Live PG16 + Redis integration & E2E tests for DEV-016 (API-023/024/025, JOB-007/008).

Covers:
1. TC-023 & Decision Table B (`API-023` + `API-024`):
   - Unregistered low sell price -> `CHK-008` (HIGH) + `price_freeze_flag=True` + `cs:spu_card:*` eviction.
   - Display OCR price mismatch -> `CHK-020` (HIGH).
   - Non-approver (`ROLE_OPS_CHANNEL`) attempting `REGISTER_WELFARE` -> `403 / 40305` + audit log.
   - OPS Dept Head `UNFREEZE_AFTER_FIX` + `REGISTER_WELFARE` -> active welfare exempt (0 alerts).
   - Expired welfare SKU swept by `PATROL_PRICE_LEDGER` / `JOB-007` -> `CHK-008` + re-freeze.
   - `API-024` `TC-023` exact math (`1299` tiered `-150` = `1149.00` vs claimed `999.00`, `diff=-150.00`)
     + expired banner (`activity_end_at + 15min` exceeded) -> `CHK-022` (HIGH) + `promo_recalc_snapshot_json`.
   - `422 / 40002` contradictory promo tier conflict + `dry_run=True` preview writes 0 tickets.
   - Optimistic lock `40901` on stale SKU version.
2. TC-022 & **Walkthrough Path 1 E2E** (`API-025` -> `API-004` -> `API-008`):
   - `MAIN_IMG` (`28%` coverage + `全网销量第一` -> `CHK-018` HIGH, trademark whitelist suppresses false hit).
   - `FABRIC_HANGTAG` (`100%纯羊毛` vs hangtag `85%绵羊毛+15%桑蚕丝` -> `CHK-021` HIGH).
   - `LIVE_SCRIPT` (`穿了包治关节寒气` -> `CHK-011` HIGH + replacement suggestions + `sanitized_text`).
   - `SIZE_TABLE` (missing `XL` + missing `腰围` -> `CHK-019` LOW).
   - `BANNER_LINK` (`DEAD_LINK` -> `CHK-017` MEDIUM).
   - Walkthrough Path 1 full closure: GM `API-004` supervise -> Designer `API-008` `SUBMIT_RECTIFY` (2 imgs)
     -> Visual Head `APPROVE_CLOSE` (leg 1 `dual_sign_pending=True`, repeated head close -> `403/40304`)
     -> Compliance `APPROVE_CLOSE` (leg 2 -> `CLOSED`!).
3. Rate-limit `422 / 42901` on duplicate 5m full-shop scan while `dry_run=True` live handcard precheck
   stays unthrottled; `JOB-007` & `JOB-008` coroutines under Redis locks; RBAC (`40101`/`40301`) &
   `RULE-036` physical `unit_cost_price` stripping in `GET /api/v1/risk/price-ledger`.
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
from app.models.channel import OpsChannelInventorySnap, OpsChannelListing
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.visual import VisAssetPackage, VisShopBannerPatrol
from app.tasks.risk_patrol_tasks import (
    run_daily_compliance_patrol_job,
    run_promo_and_price_guard_job,
)


@pytest.fixture
async def clean_redis_dev016() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in (
        "idem:API-004*",
        "idem:API-008*",
        "idem:API-023*",
        "idem:API-024*",
        "idem:API-025*",
        "patrol:full_scan_cd:*",
        "lock:job:promo_price_guard*",
        "lock:job:daily_compliance_health*",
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


async def _seed_wool_coat_spu(
    session: AsyncSession,
    *,
    spu_code: str,
    actor_id: int,
    category_path: str = "女装/大衣/羊毛大衣",
) -> tuple[ProdSpuMaster, ProdSkuMaster, ProdSkuMaster]:
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name="高定85绵羊毛双面呢大衣",
        standard_title="秋冬季双面绵羊毛桑蚕丝宽松大衣",
        category_path=category_path,
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 73005-2021",
        safety_category="B",
        qc_report_url="https://minio.local/biz-assets/qc-wool.pdf",
        fabric_composition_json=[
            {
                "part": "面料",
                "fibers": [
                    {"name": "绵羊毛", "pct": 85.0},
                    {"name": "桑蚕丝", "pct": 15.0},
                ],
            }
        ],
        size_table_json={"unit": "cm", "sizes": ["M", "XL"]},
        care_and_selling_json={"wash": "不可水洗，专业干洗"},
        default_ship_window="48H",
        master_status="VALIDATED_ACTIVE",
        promotion_paused=False,
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(spu)
    await session.flush()

    skc_camel = f"{spu_code}-CAMEL"
    sku_m = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=skc_camel,
        sku_code=f"{spu_code}-CAMEL-M",
        color_name="驼色",
        size_code="M",
        tag_orig_price=Decimal("1699.00"),
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("1099.00"),
        unit_cost_price=Decimal("428.50"),
        created_by=actor_id,
        updated_by=actor_id,
    )
    sku_xl = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=skc_camel,
        sku_code=f"{spu_code}-CAMEL-XL",
        color_name="驼色",
        size_code="XL",
        tag_orig_price=Decimal("1699.00"),
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("1099.00"),
        unit_cost_price=Decimal("428.50"),
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add_all([sku_m, sku_xl])
    await session.flush()
    return spu, sku_m, sku_xl


# =====================================================================
# 1. TC-023: API-023 Four-Tier Price Ledger, Welfare 40305, CHK-008/020
#    + API-024 Promo Recalc & Expired Banner CHK-022 + 40901 + RULE-036
# =====================================================================


@pytest.mark.asyncio
async def test_tc023_price_ledger_welfare_and_promo_recalc_e2e(
    rolled_back_session: AsyncSession,
    clean_redis_dev016: None,
) -> None:
    """Full TC-023 flow: CHK-008 freeze, CHK-020 display, 40305, welfare exempt, CHK-022 & 40002."""
    ops_emp = _make_user("ops", "活动运营小张", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    ops_head = _make_user("opshead", "运营主管陈总", "OPS", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    gm_user = _make_user("gm", "总经理赵总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    cs_user = _make_user("cs", "客服小美", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    rolled_back_session.add_all([ops_emp, ops_head, gm_user, cs_user])
    await rolled_back_session.flush()

    spu_code = f"SPU-{uuid.uuid4().hex[:6].upper()}"
    _spu, sku_m, _sku_xl = await _seed_wool_coat_spu(
        rolled_back_session, spu_code=spu_code, actor_id=ops_emp.id
    )
    snap = OpsChannelInventorySnap(
        sku_id=sku_m.id,
        sku_code=sku_m.sku_code,
        spu_code=spu_code,
        created_by=ops_emp.id,
        updated_by=ops_emp.id,
    )
    rolled_back_session.add(snap)
    await rolled_back_session.flush()

    # Pre-warm CS SPU card cache to prove API-023 actively invalidates it
    redis = get_redis()
    cs_cache_key = f"cs:spu_card:{spu_code}"
    await redis.set(cs_cache_key, '{"stale":true}', ex=60)

    app = _app_with_session(rolled_back_session)
    ops_hdr = {"Authorization": f"Bearer {_tok(ops_emp)}"}
    head_hdr = {"Authorization": f"Bearer {_tok(ops_head)}"}
    gm_hdr = {"Authorization": f"Bearer {_tok(gm_user)}"}
    cs_hdr = {"Authorization": f"Bearer {_tok(cs_user)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. GET /api/v1/risk/price-ledger: RULE-036 strips unit_cost_price for OPS, keeps for GM
        r_ops_list = await ac.get(
            "/api/v1/risk/price-ledger", params={"keyword": spu_code}, headers=ops_hdr
        )
        assert r_ops_list.status_code == 200
        ops_rec = r_ops_list.json()["data"]["records"][0]
        assert ops_rec["sku_code"] == sku_m.sku_code
        assert "unit_cost_price" not in ops_rec  # RULE-036 physical stripping!

        r_gm_list = await ac.get(
            "/api/v1/risk/price-ledger", params={"keyword": spu_code}, headers=gm_hdr
        )
        assert r_gm_list.status_code == 200
        gm_rec = r_gm_list.json()["data"]["records"][0]
        assert gm_rec["unit_cost_price"] == "428.50"

        # Unauthorized CS role blocked (40301) & unauthenticated blocked (40101)
        assert (await ac.get("/api/v1/risk/price-ledger")).status_code == 401
        r_cs_deny = await ac.get("/api/v1/risk/price-ledger", headers=cs_hdr)
        assert r_cs_deny.status_code == 403
        assert r_cs_deny.json()["code"] == 40301

        # 2. PATROL_PRICE_LEDGER: unregistered low sell price 899 + wrong display 1199 -> CHK-008 + CHK-020 + freeze
        idem_patrol = f"idem-p1-{uuid.uuid4().hex[:12]}"
        r_p1 = await ac.post(
            "/api/v1/risk/price-ledger",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: idem_patrol},
            json={
                "action": "PATROL_PRICE_LEDGER",
                "patrol_items": [
                    {
                        "sku_code": sku_m.sku_code,
                        "channel_code": "TMALL",
                        "online_sell_price": "899.00",
                        "display_price": "1199.00",
                    }
                ],
            },
        )
        assert r_p1.status_code == 200
        assert r_p1.headers.get(REPLAY_HEADER) == "false"
        p1_data = r_p1.json()["data"]
        assert sku_m.sku_code in p1_data["frozen_sku_codes"]
        assert len(p1_data["alert_tickets"]) == 2
        res0 = p1_data["patrol_results"][0]
        assert res0["sell_price_mismatch"] is True
        assert res0["display_price_mismatch"] is True
        assert res0["price_freeze_flag"] is True
        assert await redis.get(cs_cache_key) is None  # Cache invalidated!

        # Verify CHK-008 and CHK-020 tickets exist in PG16
        tkts = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(
                    GovAlertTicket.ticket_no.in_(p1_data["alert_tickets"])
                )
            )
        ).scalars().all()
        assert {t.rule_code for t in tkts} == {"CHK-008", "CHK-020"}
        assert all(t.severity_level == "HIGH" for t in tkts)

        # Idempotency replay returns identical response without duplicate write
        r_p1_replay = await ac.post(
            "/api/v1/risk/price-ledger",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: idem_patrol},
            json={
                "action": "PATROL_PRICE_LEDGER",
                "patrol_items": [
                    {
                        "sku_code": sku_m.sku_code,
                        "channel_code": "TMALL",
                        "online_sell_price": "899.00",
                        "display_price": "1199.00",
                    }
                ],
            },
        )
        assert r_p1_replay.status_code == 200
        assert r_p1_replay.headers.get(REPLAY_HEADER) == "true"

        # 3. Regular OPS employee attempting REGISTER_WELFARE -> 403 / 40305 + audit
        future_valid = (datetime.now(SHANGHAI_TZ) + timedelta(days=3)).isoformat()
        r_unauth_welf = await ac.post(
            "/api/v1/risk/price-ledger",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: f"idem-wf0-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "REGISTER_WELFARE",
                "sku_code": sku_m.sku_code,
                "welfare_price": "899.00",
                "welfare_valid_until": future_valid,
                "version": sku_m.version,
            },
        )
        assert r_unauth_welf.status_code == 403
        assert r_unauth_welf.json()["code"] == 40305

        # 4. OPS Head unfreezes & registers approved welfare price (version bumps cleanly)
        r_unfreeze = await ac.post(
            "/api/v1/risk/price-ledger",
            headers={**head_hdr, IDEMPOTENCY_HEADER: f"idem-unf-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "UNFREEZE_AFTER_FIX",
                "sku_code": sku_m.sku_code,
                "version": sku_m.version,
            },
        )
        assert r_unfreeze.status_code == 200
        assert r_unfreeze.json()["data"]["price_freeze_flag"] is False
        ver_after_unfreeze = r_unfreeze.json()["data"]["ledger_version"]

        # Stale version triggers 409 / 40901 optimistic lock conflict
        r_stale = await ac.post(
            "/api/v1/risk/price-ledger",
            headers={**head_hdr, IDEMPOTENCY_HEADER: f"idem-stl-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "REGISTER_WELFARE",
                "sku_code": sku_m.sku_code,
                "welfare_price": "899.00",
                "welfare_valid_until": future_valid,
                "version": ver_after_unfreeze - 1,
            },
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901

        # Correct version registers welfare successfully
        r_welf = await ac.post(
            "/api/v1/risk/price-ledger",
            headers={**head_hdr, IDEMPOTENCY_HEADER: f"idem-wf1-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "REGISTER_WELFARE",
                "sku_code": sku_m.sku_code,
                "welfare_price": "899.00",
                "welfare_valid_until": future_valid,
                "welfare_note": "双11前粉丝专享福利款特批",
                "version": ver_after_unfreeze,
            },
        )
        assert r_welf.status_code == 200
        assert r_welf.json()["data"]["welfare_registered"] is True

        # Active welfare SKU patrolling at 899.00 is EXEMPT (0 new alerts, not frozen!)
        r_exempt = await ac.post(
            "/api/v1/risk/price-ledger",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: f"idem-exm-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "PATROL_PRICE_LEDGER",
                "patrol_items": [
                    {
                        "sku_code": sku_m.sku_code,
                        "channel_code": "TMALL",
                        "online_sell_price": "899.00",
                        "display_price": "899.00",
                    }
                ],
            },
        )
        assert r_exempt.status_code == 200
        ex_data = r_exempt.json()["data"]
        assert ex_data["alert_tickets"] == []
        assert ex_data["frozen_sku_codes"] == []
        assert ex_data["patrol_results"][0]["is_exempt_welfare"] is True

        # 5. API-024 dry_run preview & formal TC-023 recalc (1299 - 150 = 1149 vs 999 -> diff=-150.00 + expired banner)
        expired_end = (datetime.now(SHANGHAI_TZ) - timedelta(minutes=30)).isoformat()
        promo_payload = {
            "activity_id": "ACT-DOUBLE11-01",
            "channel_code": "TMALL",
            "activity_end_at": expired_end,
            "banner_still_online": True,
            "rule_json": {
                "full_reduce_mode": "TIERED",
                "tiers": [{"threshold": "1000.00", "reduce_amt": "150.00"}],
            },
            "skus": [
                {
                    "sku_code": sku_m.sku_code,
                    "activity_price": "1299.00",
                    "page_claimed_final_price": "999.00",
                }
            ],
            "dry_run": True,
        }
        r_dry = await ac.post(
            "/api/v1/risk/promo-recalc-patrol", headers=ops_hdr, json=promo_payload
        )
        assert r_dry.status_code == 200
        dry_res = r_dry.json()["data"]["calc_results"][0]
        assert dry_res["system_calc_price"] == "1149.00"
        assert dry_res["claimed_price"] == "999.00"
        assert dry_res["diff_amt"] == "-150.00"
        assert dry_res["is_expired_online"] is True
        assert dry_res["is_error"] is True
        assert dry_res["red_ticket_no"] is None  # dry_run creates no ticket

        # Formal run persists CHK-022 red ticket & inventory snap promo_recalc_snapshot_json
        promo_payload["dry_run"] = False
        r_promo = await ac.post(
            "/api/v1/risk/promo-recalc-patrol",
            headers={**ops_hdr, IDEMPOTENCY_HEADER: f"idem-prm-{uuid.uuid4().hex[:10]}"},
            json=promo_payload,
        )
        assert r_promo.status_code == 200
        pr_data = r_promo.json()["data"]
        assert pr_data["error_count"] == 1
        pr_res0 = pr_data["calc_results"][0]
        assert pr_res0["red_ticket_no"] is not None
        assert pr_res0["red_ticket_id"] is not None
        await rolled_back_session.refresh(snap)
        assert snap.promo_recalc_snapshot_json["system_calc_price"] == "1149.00"
        assert snap.promo_recalc_snapshot_json["banner_still_online"] is True

        # Contradictory tier rule returns 422 / 40002
        r_bad_tier = await ac.post(
            "/api/v1/risk/promo-recalc-patrol",
            headers=ops_hdr,
            json={
                "activity_id": "ACT-BAD-TIER",
                "channel_code": "TMALL",
                "rule_json": {
                    "full_reduce_mode": "TIERED",
                    "tiers": [
                        {"threshold": "500", "reduce_amt": "120"},
                        {"threshold": "1000", "reduce_amt": "80"},
                    ],
                },
                "skus": [{"sku_code": sku_m.sku_code, "page_claimed_final_price": "999.00"}],
                "dry_run": True,
            },
        )
        assert r_bad_tier.status_code == 422
        assert r_bad_tier.json()["code"] == 40002


# =====================================================================
# 2. TC-022 & Walkthrough Path 1 E2E: API-025 -> API-004 -> API-008 Dual-Sign
# =====================================================================


@pytest.mark.asyncio
async def test_tc022_and_walkthrough_path1_e2e_dual_sign(
    rolled_back_session: AsyncSession,
    clean_redis_dev016: None,
) -> None:
    """TC-022 4-scope patrol + Walkthrough Path 1: CHK-021 -> GM supervise -> Designer rectify -> Dual-Sign CLOSED."""
    designer = _make_user("des", "详情设计小李", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    vis_head = _make_user("vhead", "视觉主管王姐", "VISUAL", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    compliance = _make_user("comp", "合规专员周工", "COMPLIANCE", "MANAGEMENT", [RoleCode.ROLE_COMPLIANCE])
    gm_user = _make_user("gm", "总经理赵总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    rolled_back_session.add_all([designer, vis_head, compliance, gm_user])
    await rolled_back_session.flush()

    spu_code = f"SPU-{uuid.uuid4().hex[:6].upper()}"
    spu, _sku_m, _sku_xl = await _seed_wool_coat_spu(
        rolled_back_session, spu_code=spu_code, actor_id=designer.id
    )
    # Seed a broken homepage banner to verify BANNER_LINK -> CHK-017 MEDIUM
    dead_banner = VisShopBannerPatrol(
        channel_code="TMALL",
        shop_code="MAIN_FLAGSHIP",
        slot_code=f"HOME_KV_{uuid.uuid4().hex[:4].upper()}",
        banner_img_url="https://minio.local/biz-assets/banner-kv.jpg",
        target_jump_url="https://detail.tmall.com/item.htm?id=404",
        expected_spu_id=spu.id,
        is_online=True,
        last_http_status=404,
        patrol_result="DEAD_LINK",
        created_by=designer.id,
        updated_by=designer.id,
    )
    rolled_back_session.add(dead_banner)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}
    vh_hdr = {"Authorization": f"Bearer {_tok(vis_head)}"}
    comp_hdr = {"Authorization": f"Bearer {_tok(compliance)}"}
    gm_hdr = {"Authorization": f"Bearer {_tok(gm_user)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Step 1: API-025 executes BANNER_LINK + MAIN_IMG + SIZE_TABLE + FABRIC_HANGTAG + LIVE_SCRIPT
        r_scan = await ac.post(
            "/api/v1/risk/patrol-scan",
            headers={**comp_hdr, IDEMPOTENCY_HEADER: f"idem-scn-{uuid.uuid4().hex[:10]}"},
            json={
                "scan_scopes": [
                    "BANNER_LINK",
                    "MAIN_IMG",
                    "SIZE_TABLE",
                    "FABRIC_HANGTAG",
                    "LIVE_SCRIPT",
                ],
                "channel_code": "TMALL",
                "targets": [
                    {
                        "spu_code": spu_code,
                        "channel_code": "TMALL",
                        "main_img_text_coverage_pct": "28.5",
                        "main_img_ocr_text": "全网销量第一 限时疯抢",
                        "detail_size_table_sizes": ["M"],  # Missing XL!
                        "detail_size_dimensions": ["衣长", "胸围"],  # Missing 肩宽, 袖长!
                        "detail_fabric_text": "精选100%纯羊毛奢华面料，冬季必入",  # Mismatches 85%绵羊毛+15%桑蚕丝!
                        "live_script_text": "家人们这款大衣穿了包治关节寒气，绝对不缩水！",
                        "assignee_user_id": designer.id,
                    }
                ],
            },
        )
        assert r_scan.status_code == 200
        scan_data = r_scan.json()["data"]
        assert scan_data["hit_summary"]["HIGH"] == 3  # CHK-018, CHK-021, CHK-011
        assert scan_data["hit_summary"]["MEDIUM"] == 1  # CHK-017
        assert scan_data["hit_summary"]["LOW"] == 1  # CHK-019

        hits_by_rule = {h["rule_code"]: h for h in scan_data["hit_details"]}
        assert set(hits_by_rule.keys()) == {"CHK-017", "CHK-018", "CHK-019", "CHK-021", "CHK-011"}
        assert "包治关节寒气" in hits_by_rule["CHK-011"]["replacements"]
        chk021_ticket_no = hits_by_rule["CHK-021"]["ticket_no"]
        assert chk021_ticket_no is not None

        # Step 2 (Walkthrough Path 1): GM clicks "立即督办" via API-004
        r_sup = await ac.post(
            f"/api/v1/alerts/{chk021_ticket_no}/supervise",
            headers={**gm_hdr, IDEMPOTENCY_HEADER: f"idem-sup-{uuid.uuid4().hex[:10]}"},
            json={
                "assignee_user_id": designer.id,
                "supervise_comment": "涉职业打假红线，务必2小时内与吊牌成分逐字拉齐并传前后截图！",
                "version": 1,
            },
        )
        assert r_sup.status_code == 200
        sup_data = r_sup.json()["data"]
        assert sup_data["gm_supervised_flag"] is True
        assert sup_data["ticket_status"] == "DISPATCHED"
        v2 = sup_data["new_version"]

        # Step 3: Designer submits rectification with 2 before/after screenshots via API-008
        r_rect = await ac.post(
            f"/api/v1/alerts/{chk021_ticket_no}/rectify-or-review",
            headers={**des_hdr, IDEMPOTENCY_HEADER: f"idem-rct-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "SUBMIT_RECTIFY",
                "comment": "已将详情页修正为85%绵羊毛+15%桑蚕丝并核对吊牌一致",
                "attachment_urls": [
                    "https://minio.local/biz-assets/rectify-before.png",
                    "https://minio.local/biz-assets/rectify-after.png",
                ],
                "version": v2,
            },
        )
        assert r_rect.status_code == 200
        assert r_rect.json()["data"]["current_status"] == "PENDING_REVIEW"
        v3 = r_rect.json()["data"]["new_version"]

        # Step 4a: Visual Dept Head signs first leg -> remains PENDING_REVIEW (dual_sign_pending=True)
        r_leg1 = await ac.post(
            f"/api/v1/alerts/{chk021_ticket_no}/rectify-or-review",
            headers={**vh_hdr, IDEMPOTENCY_HEADER: f"idem-lg1-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "APPROVE_CLOSE",
                "comment": "视觉初审核对详情图修改准确",
                "version": v3,
            },
        )
        assert r_leg1.status_code == 200
        leg1_data = r_leg1.json()["data"]
        assert leg1_data["dual_sign_pending"] is True
        assert leg1_data["pending_role"] == "ROLE_COMPLIANCE"
        assert leg1_data["current_status"] == "PENDING_REVIEW"
        v4 = leg1_data["new_version"]

        # Step 4b: Visual Head alone CANNOT bypass compliance second leg -> 403 / 40304
        r_bypass = await ac.post(
            f"/api/v1/alerts/{chk021_ticket_no}/rectify-or-review",
            headers={**vh_hdr, IDEMPOTENCY_HEADER: f"idem-byp-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "APPROVE_CLOSE",
                "comment": "尝试单签直接关单",
                "version": v4,
            },
        )
        assert r_bypass.status_code == 403
        assert r_bypass.json()["code"] == 40304

        # Step 4c: Compliance specialist signs second leg -> CLOSED!
        r_leg2 = await ac.post(
            f"/api/v1/alerts/{chk021_ticket_no}/rectify-or-review",
            headers={**comp_hdr, IDEMPOTENCY_HEADER: f"idem-lg2-{uuid.uuid4().hex[:10]}"},
            json={
                "action": "APPROVE_CLOSE",
                "comment": "合规专员终审确认成分标注符合国标防打假要求，准予闭环",
                "version": v4,
            },
        )
        assert r_leg2.status_code == 200
        leg2_data = r_leg2.json()["data"]
        assert leg2_data["current_status"] == "CLOSED"
        assert leg2_data["dual_sign_pending"] is False
        assert leg2_data["reviewer_user_id"] == vis_head.id
        assert leg2_data["compliance_reviewer_id"] == compliance.id


# =====================================================================
# 3. Rate Limit 42901, Dry-Run Handcard Highlighter, Whitelist & JOB-007/008
# =====================================================================


@pytest.mark.asyncio
async def test_full_scan_42901_live_handcard_precheck_and_scheduled_jobs(
    rolled_back_session: AsyncSession,
    clean_redis_dev016: None,
) -> None:
    """Verify 5m full-scan 42901, unthrottled dry_run live handcard, trademark whitelist, JOB-007/008."""
    ops_emp = _make_user("ops2", "直播运营小周", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    rolled_back_session.add(ops_emp)
    await rolled_back_session.flush()

    spu_code = f"SPU-{uuid.uuid4().hex[:6].upper()}"
    spu, sku_m, _sku_xl = await _seed_wool_coat_spu(
        rolled_back_session, spu_code=spu_code, actor_id=ops_emp.id
    )
    # Seed expired welfare SKU & expired promo snapshot for JOB-007
    sku_m.welfare_registered = True
    sku_m.welfare_price = Decimal("888.00")
    sku_m.welfare_valid_until = datetime.now(SHANGHAI_TZ) - timedelta(hours=2)

    snap = OpsChannelInventorySnap(
        sku_id=sku_m.id,
        sku_code=sku_m.sku_code,
        spu_code=spu_code,
        promo_recalc_snapshot_json={
            "activity_id": "ACT-EXPIRED-JOB007",
            "channel_code": "DOUYIN",
            "activity_end_at": (datetime.now(SHANGHAI_TZ) - timedelta(minutes=40)).isoformat(),
            "banner_still_online": True,
        },
        created_by=ops_emp.id,
        updated_by=ops_emp.id,
    )
    # Seed visual asset package + published listing with risky snapshot for JOB-008
    pkg = VisAssetPackage(
        spu_id=spu.id,
        spu_code=spu_code,
        package_complete_status="COMPLETE",
        created_by=ops_emp.id,
        updated_by=ops_emp.id,
    )
    rolled_back_session.add(pkg)
    await rolled_back_session.flush()

    listing = OpsChannelListing(
        spu_id=spu.id,
        spu_code=spu_code,
        asset_package_id=pkg.id,
        channel_code="DOUYIN",
        channel_title="秋冬高定羊毛大衣",
        listing_status="PUBLISHED",
        online_patrol_snapshot_json={
            "main_img_text_coverage_pct": "25.0",
            "main_img_ocr_text": "全网最低价抢购",
            "detail_fabric_text": "100%纯羊毛手工大衣",
        },
        created_by=ops_emp.id,
        updated_by=ops_emp.id,
    )
    rolled_back_session.add_all([snap, listing])
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    ops_hdr = {"Authorization": f"Bearer {_tok(ops_emp)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Dry-run live handcard highlighter: unthrottled, returns replacements + sanitized_text, 0 DB tickets
        for _ in range(2):
            r_card = await ac.post(
                "/api/v1/risk/patrol-scan",
                headers=ops_hdr,
                json={
                    "scan_scopes": ["LIVE_SCRIPT"],
                    "channel_code": "DOUYIN",
                    "dry_run": True,
                    "scan_text": "家人们这款保暖裤穿了包治关节寒气，私下加微信再送好礼！",
                },
            )
            assert r_card.status_code == 200
            c_data = r_card.json()["data"]
            assert c_data["hit_summary"]["HIGH"] == 1
            assert c_data["hit_details"][0]["ticket_no"] is None
            assert "包治关节寒气" in c_data["hit_details"][0]["matched_terms"]
            assert "私下加微信" in c_data["hit_details"][0]["matched_terms"]
            assert "包治关节寒气" not in c_data["sanitized_text"]
            assert "私下加微信" not in c_data["sanitized_text"]

        # Trademark whitelist suppresses false-positive CHK-018 hit
        r_wl = await ac.post(
            "/api/v1/risk/patrol-scan",
            headers=ops_hdr,
            json={
                "scan_scopes": ["MAIN_IMG"],
                "dry_run": True,
                "trademark_whitelist": ["极品羊毛工房"],
                "targets": [
                    {
                        "spu_code": spu_code,
                        "channel_code": "TMALL",
                        "main_img_text_coverage_pct": "12.0",
                        "main_img_ocr_text": "极品羊毛工房 2026秋冬新品",
                    }
                ],
            },
        )
        assert r_wl.status_code == 200
        assert r_wl.json()["data"]["hit_summary"]["HIGH"] == 0

        # 2. Full-shop scan succeeds once, then 2nd trigger within 5m hits 422 / 42901!
        r_full1 = await ac.post(
            "/api/v1/risk/patrol-scan",
            headers=ops_hdr,
            json={
                "scan_scopes": ["MAIN_IMG", "FABRIC_HANGTAG"],
                "channel_code": "DOUYIN",
                "is_full_shop_scan": True,
            },
        )
        assert r_full1.status_code == 200
        assert r_full1.json()["data"]["hit_summary"]["HIGH"] >= 2

        r_full2 = await ac.post(
            "/api/v1/risk/patrol-scan",
            headers=ops_hdr,
            json={
                "scan_scopes": ["MAIN_IMG"],
                "channel_code": "DOUYIN",
                "is_full_shop_scan": True,
            },
        )
        assert r_full2.status_code == 422
        assert r_full2.json()["code"] == 42901

    # 3. JOB-007 coroutine sweeps expired welfare (CHK-008 + freeze) & expired promo banner (CHK-022)
    job7_res = await run_promo_and_price_guard_job(rolled_back_session, redis_client=get_redis())
    assert job7_res["status"] == "COMPLETED"
    assert sku_m.sku_code in job7_res["frozen_sku_codes"]
    assert len(job7_res["welfare_tickets"]) >= 1
    assert len(job7_res["expired_promo_tickets"]) >= 1

    # 4. JOB-008 coroutine runs under Redis lock across published catalog
    # Clear DOUYIN full-scan CD first or note JOB-008 uses channel_code=None -> key patrol:full_scan_cd:ALL
    job8_res = await run_daily_compliance_patrol_job(rolled_back_session, redis_client=get_redis())
    assert job8_res["status"] == "COMPLETED"
    assert job8_res["scanned_cnt"] >= 1
    assert job8_res["high_hits"] >= 2

    # Verify audit logs recorded
    audits = (
        await rolled_back_session.execute(
            select(GovAuditLog).where(
                GovAuditLog.module_code.in_(["M04_PRICE_LEDGER", "M03_COMPLIANCE_PATROL"])
            )
        )
    ).scalars().all()
    assert len(audits) >= 2
