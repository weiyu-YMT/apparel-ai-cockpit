"""Integration & security tests for DEV-012 API-032 CS instant SPU knowledge card (REQ-055).

Covers:
1. Multi-key lookup (spu_code, sku_code, platform_item_id, partial spu_name), companion search/GET,
   negative stock clamping to 0, expired welfare hiding, APPROVED-only script isolation,
   4 quick-reply snippets, and <200ms response latency.
2. Redis hot cache (`cs:spu_card:{spu_code}`, TTL 600s) hit/miss, active eviction on API-009 &
   API-010 mutations, and graceful fallback when Redis is unavailable.
3. Absolute zero-leakage guarantee even when ROLE_GM warms Redis cache first (scans BOTH raw Redis
   JSON and HTTP responses for all cost/floor/supplier/draft keys, secret values & raw mobiles).
4. RBAC enforcement (`401/40101`, `403/40301` + `RBAC_FORBIDDEN` audit), boundary errors
   (`422/40001`, `404`), and graceful degradation when inventory snapshot is absent.
"""

from __future__ import annotations

import json
import re
import time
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
from app.core.idempotency import IDEMPOTENCY_HEADER
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.channel import OpsChannelInventorySnap, OpsChannelListing
from app.models.customer_service import CsScriptAndQcReview
from app.models.governance import GovAuditLog, SysUser
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupSupplierProfile
from app.models.visual import VisAssetPackage
from app.services.cs_service import get_cs_spu_card

_RAW_CN_MOBILE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")

_FORBIDDEN_LEAK_TOKENS: tuple[str, ...] = (
    "unit_cost_price",
    "cost_price",
    "promo_floor_price",
    "primary_supplier_id",
    "supplier_id",
    "supplier_code",
    "supplier_name",
    "settlement_terms_json",
    "supplier_quote",
    "rebate_terms",
    "coop_mode_snapshot",
    "deduction_amount",
    "_compliance_snapshot",
    "ai_draft_text",
    "oversell_factor_k",
    "raw_sellable_pool_qty",
    # Secret values seeded in test fixture
    "188.50",
    "799.00",
    "杭州顶奢毛纺秘密工厂",
    "SUP-SEC-999",
    "deposit_pct",
    "INTERNAL_DRAFT_SECRET_QA",
    "UNAPPROVED_DRAFT_SCRIPT_TEXT",
    "REJECTED_SCRIPT_SECRET",
    "QC_DEFECT_INTERNAL_NOTE",
)


@pytest.fixture
async def clean_redis_dev012() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in ("cs:spu_card:*", "idem:API-009*", "idem:API-010*"):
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


def _assert_zero_leakage(raw_text: str, *, context_label: str) -> None:
    for token in _FORBIDDEN_LEAK_TOKENS:
        assert token not in raw_text, f"Leak detected ({token!r}) in {context_label}"
    mobile_hits = _RAW_CN_MOBILE_RE.findall(raw_text)
    assert not mobile_hits, f"Unmasked 11-digit mobile(s) {mobile_hits} found in {context_label}"


async def _seed_rich_cs_fixture(
    session: AsyncSession,
    *,
    spu_code: str,
    actor_id: int,
) -> dict[str, Any]:
    now = datetime.now(SHANGHAI_TZ)

    supplier = SupSupplierProfile(
        supplier_code="SUP-SEC-999",
        supplier_name="杭州顶奢毛纺秘密工厂",
        supplier_type="EXISTING",
        credit_code=f"91330100MA2CS{uuid.uuid4().hex[:5].upper()}",
        license_url=["https://minio.local/biz-assets/lic.png"],
        main_category="女装/外套/毛呢大衣",
        weekly_capacity_qty=500,
        standard_lead_days=7,
        qc_contact_info="林老板 13812345678",
        settlement_terms_json={"deposit_pct": 30, "rebate_rate": "8.5%"},
        completeness_rate=100,
        profile_status="ACTIVE",
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(supplier)
    await session.flush()

    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name="高奢双面绵羊毛桑蚕丝大衣",
        standard_title="秋冬季高定双面绵羊毛桑蚕丝宽松中长款大衣",
        category_path="女装/外套/毛呢大衣",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        craft_complexity_tag="REGULAR",
        exec_standard="FZ/T 81007-2022",
        safety_category="C",
        hangtag_img_url="https://minio.local/biz-assets/hangtag-088.jpg",
        fabric_composition_json=[
            {
                "part": "面料",
                "fibers": [
                    {"name": "绵羊毛", "pct": 85.0},
                    {"name": "桑蚕丝", "pct": 15.0},
                ],
            },
            {
                "part": "里料",
                "fibers": [{"name": "聚酯纤维", "pct": 100.0}],
            },
        ],
        size_table_json={
            "unit": "cm",
            "sizes": ["S", "M", "L"],
            "rows": [
                {"size": "S", "length": 108, "bust": 104},
                {"size": "M", "length": 110, "bust": 108},
                {"size": "L", "length": 112, "bust": 112},
            ],
            "recommendations": {"S": "90-105斤", "M": "105-120斤", "L": "120-138斤"},
        },
        care_and_selling_json={
            "wash": "不可机洗，不可漂白，建议送专业干洗店护理，低温垫布熨烫",
            "elastic": "微弹",
            "thickness": "加厚双面呢(780g/m)",
            "selling_points": ["85%澳毛+15%桑蚕丝柔润光泽", "手工双面缝制轻盈挺括"],
            "craft_note": "如有工艺疑难请勿外泄电话13899998888",
            "supplier_quote": "188.50",
            "_compliance_snapshot": {
                "std_check_status": "PASS",
                "comp_check_status": "PASS",
                "degraded_to_manual": False,
            },
        },
        primary_supplier_id=supplier.id,
        default_ship_window="48H",
        master_status="VALIDATED_ACTIVE",
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(spu)
    await session.flush()

    sku_pos = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=f"{spu_code}-CAMEL",
        color_name="驼色",
        size_code="M",
        sku_code=f"SKU-{spu_code}-CAMEL-M",
        stock_stage_type="NEW_INBOUND",
        oversell_factor_k=Decimal("3.00"),
        safety_stock_threshold=15,
        tag_orig_price=Decimal("1699.00"),
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("799.00"),
        unit_cost_price=Decimal("188.50"),
        welfare_registered=True,
        welfare_price=Decimal("999.00"),
        welfare_valid_until=now + timedelta(days=2),
        created_by=actor_id,
        updated_by=actor_id,
    )
    sku_neg = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=f"{spu_code}-NAVY",
        color_name="藏青色",
        size_code="L",
        sku_code=f"SKU-{spu_code}-NAVY-L",
        stock_stage_type="OLD_RETURN_STOCK",
        oversell_factor_k=Decimal("3.00"),
        safety_stock_threshold=15,
        tag_orig_price=Decimal("1699.00"),
        daily_sell_price=Decimal("1299.00"),
        promo_floor_price=Decimal("799.00"),
        unit_cost_price=Decimal("188.50"),
        welfare_registered=True,
        welfare_price=Decimal("888.00"),
        welfare_valid_until=now - timedelta(hours=1),  # Expired -> MUST be hidden!
        created_by=actor_id,
        updated_by=actor_id,
    )
    sku_low = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=f"{spu_code}-BLACK",
        color_name="曜石黑",
        size_code="S",
        sku_code=f"SKU-{spu_code}-BLACK-S",
        stock_stage_type="NEW_INBOUND",
        oversell_factor_k=Decimal("3.00"),
        safety_stock_threshold=15,
        tag_orig_price=Decimal("1599.00"),
        daily_sell_price=Decimal("1199.00"),
        promo_floor_price=Decimal("799.00"),
        unit_cost_price=Decimal("188.50"),
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add_all([sku_pos, sku_neg, sku_low])
    await session.flush()

    snaps = [
        OpsChannelInventorySnap(
            sku_id=sku_pos.id,
            sku_code=sku_pos.sku_code,
            spu_code=spu_code,
            raw_sellable_pool_qty=90,
            channel_sellable_json={
                "DOUYIN": 45,
                "TMALL": 27,
                "WECHAT_VIDEO": 11,
                "XIAOHONGSHU": 7,
            },
            last_calc_at=now,
            created_by=actor_id,
            updated_by=actor_id,
        ),
        OpsChannelInventorySnap(
            sku_id=sku_neg.id,
            sku_code=sku_neg.sku_code,
            spu_code=spu_code,
            raw_sellable_pool_qty=-20,  # Negative raw pool -> ALL channels clamped to 0!
            channel_sellable_json={
                "DOUYIN": -12,
                "TMALL": 5,
                "WECHAT_VIDEO": -3,
                "XIAOHONGSHU": 0,
            },
            last_calc_at=now,
            created_by=actor_id,
            updated_by=actor_id,
        ),
        OpsChannelInventorySnap(
            sku_id=sku_low.id,
            sku_code=sku_low.sku_code,
            spu_code=spu_code,
            raw_sellable_pool_qty=10,
            channel_sellable_json={
                "DOUYIN": -4,  # Negative channel entry clamped to 0
                "TMALL": 10,
                "WECHAT_VIDEO": 0,
                "XIAOHONGSHU": 0,
            },
            last_calc_at=now,
            created_by=actor_id,
            updated_by=actor_id,
        ),
    ]
    session.add_all(snaps)

    pkg = VisAssetPackage(
        spu_id=spu.id,
        spu_code=spu_code,
        package_complete_status="COMPLETE",
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(pkg)
    await session.flush()

    platform_item_id = f"TMALL-ITEM-{uuid.uuid4().hex[:8].upper()}"
    listing = OpsChannelListing(
        spu_id=spu.id,
        spu_code=spu_code,
        asset_package_id=pkg.id,
        channel_code="TMALL",
        shop_code="MAIN_FLAGSHIP",
        channel_title=spu.standard_title,
        platform_item_id=platform_item_id,
        listing_status="PUBLISHED",
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(listing)

    suffix = uuid.uuid4().hex[:6].upper()
    scripts = [
        CsScriptAndQcReview(
            entry_code=f"QA-{suffix}-1",
            entry_type="PRODUCT_QA",
            spu_id=spu.id,
            spu_code=spu_code,
            issue_theme_tag="蒸汽挂烫机熨烫保养",
            ai_draft_text="INTERNAL_DRAFT_SECRET_QA",
            approved_standard_text="建议使用低温蒸汽远距离轻烫，切勿高温直压，售后反馈专线13900001234",
            approval_status="APPROVED",
            created_by=actor_id,
            updated_by=actor_id,
        ),
        CsScriptAndQcReview(
            entry_code=f"SCR-{suffix}-2",
            entry_type="CS_SCRIPT",
            spu_id=spu.id,
            spu_code=spu_code,
            issue_theme_tag="双面呢浮毛说明",
            ai_draft_text="INTERNAL_DRAFT_SECRET_QA",
            approved_standard_text="亲，高含量绵羊毛双面呢初期会有轻微自然浮毛，用软毛刷顺毛轻刷后即可改善哦~",
            approval_status="APPROVED",
            created_by=actor_id,
            updated_by=actor_id,
        ),
        CsScriptAndQcReview(
            entry_code=f"GEN-{suffix}-3",
            entry_type="CS_SCRIPT",
            spu_id=None,
            spu_code=None,
            issue_theme_tag="通用退换货运费说明",
            ai_draft_text="",
            approved_standard_text="亲，本店支持7天无理由退换货并赠送运费险，请保持吊牌完整未水洗哦~",
            approval_status="APPROVED",
            created_by=actor_id,
            updated_by=actor_id,
        ),
        # MUST NEVER be exposed to CS:
        CsScriptAndQcReview(
            entry_code=f"DRF-{suffix}-4",
            entry_type="CS_SCRIPT",
            spu_id=spu.id,
            spu_code=spu_code,
            issue_theme_tag="未审核草稿话术",
            ai_draft_text="UNAPPROVED_DRAFT_SCRIPT_TEXT",
            approved_standard_text="UNAPPROVED_DRAFT_SCRIPT_TEXT",
            approval_status="DRAFT",
            created_by=actor_id,
            updated_by=actor_id,
        ),
        CsScriptAndQcReview(
            entry_code=f"REJ-{suffix}-5",
            entry_type="CS_SCRIPT",
            spu_id=spu.id,
            spu_code=spu_code,
            issue_theme_tag="已驳回话术",
            ai_draft_text="REJECTED_SCRIPT_SECRET",
            approved_standard_text="REJECTED_SCRIPT_SECRET",
            approval_status="REJECTED",
            created_by=actor_id,
            updated_by=actor_id,
        ),
        CsScriptAndQcReview(
            entry_code=f"QC-{suffix}-6",
            entry_type="QC_DEFECT_REVIEW",
            spu_id=spu.id,
            spu_code=spu_code,
            issue_theme_tag="侧缝开线高频次品复盘",
            ai_draft_text="QC_DEFECT_INTERNAL_NOTE",
            approved_standard_text="QC_DEFECT_INTERNAL_NOTE",
            approval_status="DUAL_LOOP_OPEN",
            created_by=actor_id,
            updated_by=actor_id,
        ),
    ]
    session.add_all(scripts)
    await session.flush()

    return {
        "spu": spu,
        "sku_pos": sku_pos,
        "sku_neg": sku_neg,
        "sku_low": sku_low,
        "platform_item_id": platform_item_id,
        "supplier": supplier,
    }


@pytest.mark.asyncio
async def test_cs_spu_card_multi_key_lookup_clamping_approved_scripts_and_latency(
    rolled_back_session: AsyncSession,
    clean_redis_dev012: None,
) -> None:
    cs_user = _make_user("cs", "林客服", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    rolled_back_session.add(cs_user)
    await rolled_back_session.flush()

    spu_code = f"SPU-CS-{uuid.uuid4().hex[:6].upper()}"
    seeded = await _seed_rich_cs_fixture(
        rolled_back_session, spu_code=spu_code, actor_id=cs_user.id
    )
    app = _app_with_session(rolled_back_session)
    headers = {"Authorization": f"Bearer {_tok(cs_user)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Exact SPU code lookup via API-032 POST /api/v1/cs/assistant-and-qc-loop
        t0 = time.perf_counter()
        resp = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=headers,
            json={"action": "GET_SPU_CARD", "spu_code": spu_code, "channel_code": "TMALL"},
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000
        assert resp.status_code == 200, resp.text
        assert elapsed_ms < 200.0, f"Expected <200ms latency, got {elapsed_ms:.1f}ms"
        body = resp.json()
        assert body["code"] == 0
        data = body["data"]
        assert data["api_id"] == "API-032"
        assert data["action"] == "GET_SPU_CARD"
        assert data["cache_hit"] is False
        assert data["matched_by"] == "EXACT_SPU_CODE"
        assert data["focus_channel"] == "TMALL"
        assert data["operated_at"].endswith("+08:00")

        card = data["spu_param_card"]
        assert card["spu_code"] == spu_code
        assert card["compliance_verified"] is True
        assert "绵羊毛 85.0%" in card["fabric_composition_summary"]
        assert "桑蚕丝 15.0%" in card["fabric_composition_summary"]
        assert "聚酯纤维 100.0%" in card["fabric_composition_summary"]
        assert card["size_table_json"]["unit"] == "cm"
        assert "干洗" in card["wash_care_instructions"]
        assert len(card["selling_points"]) == 2
        assert "138****8888" in card["care_and_selling_json"]["craft_note"]
        assert card["price_range"] == {
            "tag_min": "1599.00",
            "tag_max": "1699.00",
            "daily_min": "1199.00",
            "daily_max": "1299.00",
        }

        # Clamped inventory totals: pos(90) + neg(0) + low(10) = 100
        assert card["inventory_snapshot_available"] is True
        assert card["total_sellable_qty"] == 100
        assert card["channel_totals"] == {
            "DOUYIN": 45,
            "TMALL": 37,
            "WECHAT_VIDEO": 11,
            "XIAOHONGSHU": 7,
        }

        skus_by_code = {s["sku_code"]: s for s in card["skus"]}
        pos_dto = skus_by_code[seeded["sku_pos"].sku_code]
        assert pos_dto["welfare_active"] is True
        assert pos_dto["welfare_price"] == "999.00"
        assert pos_dto["stock_status"] == "IN_STOCK"
        assert pos_dto["total_sellable_qty"] == 90

        # Negative raw pool SKU clamped strictly to 0 across ALL 4 channels; expired welfare hidden!
        neg_dto = skus_by_code[seeded["sku_neg"].sku_code]
        assert neg_dto["welfare_active"] is False
        assert neg_dto["welfare_price"] is None
        assert neg_dto["welfare_valid_until"] is None
        assert neg_dto["total_sellable_qty"] == 0
        assert neg_dto["stock_status"] == "OUT_OF_STOCK"
        assert neg_dto["channel_sellable"] == {
            "DOUYIN": 0,
            "TMALL": 0,
            "WECHAT_VIDEO": 0,
            "XIAOHONGSHU": 0,
        }

        # Negative per-channel entry clamped to 0 & low-stock status flagged
        low_dto = skus_by_code[seeded["sku_low"].sku_code]
        assert low_dto["channel_sellable"]["DOUYIN"] == 0
        assert low_dto["channel_sellable"]["TMALL"] == 10
        assert low_dto["total_sellable_qty"] == 10
        assert low_dto["stock_status"] == "LOW_STOCK"

        # Strictly APPROVED scripts only (SPU_SPECIFIC first, then GENERAL; phone masked)
        scripts = card["approved_scripts"]
        assert len(scripts) == 3
        assert [s["scope"] for s in scripts] == ["SPU_SPECIFIC", "SPU_SPECIFIC", "GENERAL"]
        qa_script = next(s for s in scripts if s["entry_type"] == "PRODUCT_QA")
        assert "139****1234" in qa_script["approved_standard_text"]

        # 4 one-click copyable quick-reply snippets
        snippets = {s["scenario_code"]: s for s in card["quick_reply_snippets"]}
        assert set(snippets.keys()) == {"COMPOSITION", "SIZE", "WASH_CARE", "SHIPPING_STOCK"}
        assert "绵羊毛 85.0%" in snippets["COMPOSITION"]["copy_text"]
        assert "100 件" in snippets["SHIPPING_STOCK"]["copy_text"]

        # 2. include_general_scripts=False filters out GENERAL script even on cache HIT
        r_no_gen = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=headers,
            json={
                "action": "GET_SPU_CARD",
                "spu_code": spu_code,
                "include_general_scripts": False,
            },
        )
        assert r_no_gen.status_code == 200
        d_no_gen = r_no_gen.json()["data"]
        assert d_no_gen["cache_hit"] is True
        assert all(s["scope"] == "SPU_SPECIFIC" for s in d_no_gen["spu_param_card"]["approved_scripts"])
        assert len(d_no_gen["spu_param_card"]["approved_scripts"]) == 2

        # 3. Lookup via SKU code
        r_sku = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=headers,
            json={"action": "GET_SPU_CARD", "keyword": seeded["sku_pos"].sku_code},
        )
        assert r_sku.status_code == 200
        assert r_sku.json()["data"]["matched_by"] == "SKU_CODE"
        assert r_sku.json()["data"]["spu_param_card"]["spu_code"] == spu_code

        # 4. Lookup via platform_item_id (REQ-055)
        r_plat = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=headers,
            json={"action": "GET_SPU_CARD", "keyword": seeded["platform_item_id"]},
        )
        assert r_plat.status_code == 200
        assert r_plat.json()["data"]["matched_by"] == "PLATFORM_ITEM_ID"
        assert r_plat.json()["data"]["spu_param_card"]["spu_code"] == spu_code

        # 5. Lookup via partial spu_name + companion GET /search & GET /{spu_code}
        r_kw = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=headers,
            json={"action": "GET_SPU_CARD", "keyword": "双面绵羊毛桑蚕丝"},
        )
        assert r_kw.status_code == 200
        assert r_kw.json()["data"]["matched_by"] == "KEYWORD_MATCH"
        assert len(r_kw.json()["data"]["candidate_spus"]) >= 1

        r_search = await client.get(
            "/api/v1/cs/spu-cards/search",
            headers=headers,
            params={"keyword": "双面绵羊毛桑蚕丝", "limit": 5},
        )
        assert r_search.status_code == 200
        cand_list = r_search.json()["data"]
        assert any(c["spu_code"] == spu_code and c["total_sellable_qty"] == 100 for c in cand_list)
        _assert_zero_leakage(r_search.text, context_label="GET /spu-cards/search")

        r_get = await client.get(f"/api/v1/cs/spu-cards/{spu_code}", headers=headers)
        assert r_get.status_code == 200
        assert r_get.json()["data"]["cache_hit"] is True
        _assert_zero_leakage(r_get.text, context_label="GET /spu-cards/{spu_code}")


@pytest.mark.asyncio
async def test_cs_spu_card_redis_hot_cache_and_active_invalidation_on_spu_updates(
    rolled_back_session: AsyncSession,
    clean_redis_dev012: None,
) -> None:
    cs_user = _make_user("cs", "林客服", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    prod_user = _make_user("prod", "张商品", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    rolled_back_session.add_all([cs_user, prod_user])
    await rolled_back_session.flush()

    spu_code = f"SPU-CACHE-{uuid.uuid4().hex[:6].upper()}"
    seeded = await _seed_rich_cs_fixture(
        rolled_back_session, spu_code=spu_code, actor_id=prod_user.id
    )
    spu: ProdSpuMaster = seeded["spu"]
    sku_pos: ProdSkuMaster = seeded["sku_pos"]
    app = _app_with_session(rolled_back_session)
    cs_headers = {"Authorization": f"Bearer {_tok(cs_user)}"}
    prod_headers = {"Authorization": f"Bearer {_tok(prod_user)}"}
    cache_key = RedisKeys.cs_spu_card_key(spu_code)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Miss -> populates Redis with TTL <= 600s
        r1 = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=cs_headers,
            json={"action": "GET_SPU_CARD", "spu_code": spu_code},
        )
        assert r1.status_code == 200
        assert r1.json()["data"]["cache_hit"] is False

        redis = get_redis()
        ttl = await redis.ttl(cache_key)
        assert 0 < ttl <= RedisKeys.CS_SPU_CARD_TTL_SEC

        # 2. Second read -> fast Redis cache HIT
        t0 = time.perf_counter()
        r2 = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=cs_headers,
            json={"action": "GET_SPU_CARD", "spu_code": spu_code},
        )
        hit_ms = (time.perf_counter() - t0) * 1000
        assert r2.status_code == 200
        assert r2.json()["data"]["cache_hit"] is True
        assert hit_ms < 100.0

        # 3. API-009 SPU update actively invalidates cs:spu_card:{spu_code}
        r_upd = await client.post(
            "/api/v1/products/spu/save-validate",
            headers={**prod_headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())},
            json={
                "spu_id": spu.id,
                "version": spu.version,
                "spu_code": spu_code,
                "spu_name": "高奢双面绵羊毛桑蚕丝大衣-升级版",
                "standard_title": spu.standard_title,
                "category_path": spu.category_path,
                "skin_contact_type": "NON_DIRECT",
                "origin_type": "DOMESTIC",
                "exec_standard": spu.exec_standard,
                "safety_category": "C",
                "size_table_json": {"unit": "cm", "sizes": ["S", "M", "L", "XL"]},
                "care_and_selling_json": {"wash": "专业冷水干洗，不可暴晒"},
                "skus": [
                    {
                        "sku_code": sku_pos.sku_code,
                        "skc_color_code": sku_pos.skc_color_code,
                        "color_name": sku_pos.color_name,
                        "size_code": sku_pos.size_code,
                        "tag_orig_price": "1699.00",
                        "daily_sell_price": "1399.00",
                        "promo_floor_price": "799.00",
                    }
                ],
            },
        )
        assert r_upd.status_code == 200, r_upd.text
        assert await redis.exists(cache_key) == 0

        # Next CS query misses cache and immediately sees updated name, size chart & price
        r3 = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=cs_headers,
            json={"action": "GET_SPU_CARD", "spu_code": spu_code},
        )
        assert r3.status_code == 200
        assert r3.json()["data"]["cache_hit"] is False
        assert r3.json()["data"]["spu_param_card"]["spu_name"] == "高奢双面绵羊毛桑蚕丝大衣-升级版"
        assert r3.json()["data"]["spu_param_card"]["size_table_json"]["sizes"] == ["S", "M", "L", "XL"]
        assert r3.json()["data"]["spu_param_card"]["price_range"]["daily_max"] == "1399.00"
        assert await redis.exists(cache_key) == 1

        # 4. API-010 compliance update also actively invalidates cs:spu_card:{spu_code}
        new_ver = r_upd.json()["data"]["version"]
        r_comp = await client.post(
            f"/api/v1/products/{spu_code}/compliance-validate",
            headers={**prod_headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())},
            json={
                "exec_standard": "FZ/T 81007-2022",
                "safety_category": "C",
                "standard_title": "秋冬季绵羊毛山羊绒宽松中长款大衣",
                "fabric_composition_json": [
                    {
                        "part": "面料",
                        "fibers": [
                            {"name": "绵羊毛", "pct": 90.0},
                            {"name": "山羊绒", "pct": 10.0},
                        ],
                    }
                ],
                "hangtag_ocr_text": "面料：绵羊毛90% 山羊绒10%",
                "version": new_ver,
            },
        )
        assert r_comp.status_code == 200, r_comp.text
        assert await redis.exists(cache_key) == 0

        r4 = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers=cs_headers,
            json={"action": "GET_SPU_CARD", "spu_code": spu_code},
        )
        assert r4.status_code == 200
        assert r4.json()["data"]["cache_hit"] is False
        assert "山羊绒 10.0%" in r4.json()["data"]["spu_param_card"]["fabric_composition_summary"]

    # 5. Graceful fallback when Redis raises ConnectionError
    class _BrokenRedis:
        async def get(self, _k: str) -> Any:
            raise ConnectionError("redis down")

        async def set(self, *_args: Any, **_kwargs: Any) -> Any:
            raise ConnectionError("redis down")

    fallback_res = await get_cs_spu_card(
        rolled_back_session,
        spu_code=spu_code,
        redis_client=_BrokenRedis(),  # type: ignore[arg-type]
    )
    assert fallback_res.cache_hit is False
    assert fallback_res.spu_param_card.spu_code == spu_code


@pytest.mark.asyncio
async def test_cs_spu_card_zero_leakage_even_when_gm_warms_redis_cache(
    rolled_back_session: AsyncSession,
    clean_redis_dev012: None,
) -> None:
    gm_user = _make_user("gm", "王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    proc_user = _make_user("proc", "赵采购", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    cs_user = _make_user("cs", "林客服", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    rolled_back_session.add_all([gm_user, proc_user, cs_user])
    await rolled_back_session.flush()

    spu_code = f"SPU-ZERO-{uuid.uuid4().hex[:6].upper()}"
    await _seed_rich_cs_fixture(rolled_back_session, spu_code=spu_code, actor_id=gm_user.id)
    app = _app_with_session(rolled_back_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Step 1: Cost-authorized ROLE_GM warms Redis cache FIRST
        r_gm = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers={"Authorization": f"Bearer {_tok(gm_user)}"},
            json={"action": "GET_SPU_CARD", "spu_code": spu_code},
        )
        assert r_gm.status_code == 200
        assert r_gm.json()["data"]["cache_hit"] is False
        _assert_zero_leakage(r_gm.text, context_label="ROLE_GM warm-up HTTP response")

        # Step 2: Inspect RAW Redis JSON value directly — MUST have ZERO cost/supplier data!
        raw_cached = await get_redis().get(RedisKeys.cs_spu_card_key(spu_code))
        assert raw_cached is not None
        parsed_cache = json.loads(raw_cached)
        assert parsed_cache["spu_code"] == spu_code
        _assert_zero_leakage(raw_cached, context_label="Raw Redis cs:spu_card payload")

        # Step 3: ROLE_PROC_SPEC hits cache -> still zero cost/supplier leakage
        r_proc = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers={"Authorization": f"Bearer {_tok(proc_user)}"},
            json={"action": "GET_SPU_CARD", "spu_code": spu_code},
        )
        assert r_proc.status_code == 200
        assert r_proc.json()["data"]["cache_hit"] is True
        _assert_zero_leakage(r_proc.text, context_label="ROLE_PROC_SPEC cache-hit HTTP response")

        # Step 4: ROLE_CS_SPEC hits the GM-warmed cache -> 0 cost/floor/supplier/draft leakage!
        r_cs = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers={"Authorization": f"Bearer {_tok(cs_user)}"},
            json={"action": "GET_SPU_CARD", "spu_code": spu_code},
        )
        assert r_cs.status_code == 200
        assert r_cs.json()["data"]["cache_hit"] is True
        _assert_zero_leakage(r_cs.text, context_label="ROLE_CS_SPEC cache-hit HTTP response")


@pytest.mark.asyncio
async def test_cs_spu_card_rbac_boundaries_and_missing_snapshot_graceful(
    rolled_back_session: AsyncSession,
    clean_redis_dev012: None,
) -> None:
    cs_head = _make_user("cshead", "陈客主", "CS", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    prod_head = _make_user("prodhead", "李商主", "PROD", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    wh_user = _make_user("wh", "刘仓管", "WAREHOUSE", "EMPLOYEE", [RoleCode.ROLE_WAREHOUSE_QC])
    designer = _make_user("des", "吴设计", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    ops = _make_user("ops", "周运营", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    admin = _make_user("adm", "系管", "IT", "ADMIN", [RoleCode.ROLE_SYS_ADMIN])
    rolled_back_session.add_all([cs_head, prod_head, wh_user, designer, ops, admin])
    await rolled_back_session.flush()

    # Seed an SPU with NO ops_channel_inventory_snap rows to test graceful degradation
    bare_code = f"SPU-BARE-{uuid.uuid4().hex[:6].upper()}"
    bare_spu = ProdSpuMaster(
        spu_code=bare_code,
        spu_name="基础纯棉圆领T恤",
        standard_title="纯棉基础款短袖T恤",
        category_path="女装/上装/T恤",
        skin_contact_type="DIRECT_SKIN",
        origin_type="DOMESTIC",
        exec_standard="GB/T 22849-2024",
        safety_category="B",
        fabric_composition_json=[
            {"part": "面料", "fibers": [{"name": "棉", "pct": 100.0}]}
        ],
        size_table_json={"sizes": ["S", "M"]},
        care_and_selling_json={},
        master_status="DRAFT",
        created_by=prod_head.id,
        updated_by=prod_head.id,
    )
    rolled_back_session.add(bare_spu)
    await rolled_back_session.flush()
    bare_sku = ProdSkuMaster(
        spu_id=bare_spu.id,
        spu_code=bare_code,
        skc_color_code=f"{bare_code}-WHITE",
        color_name="纯白",
        size_code="M",
        sku_code=f"SKU-{bare_code}-WHITE-M",
        tag_orig_price=Decimal("199.00"),
        daily_sell_price=Decimal("129.00"),
        promo_floor_price=Decimal("89.00"),
        unit_cost_price=Decimal("32.00"),
        created_by=prod_head.id,
        updated_by=prod_head.id,
    )
    rolled_back_session.add(bare_sku)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Unauthenticated -> 401 / 40101
        r_unauth = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            json={"action": "GET_SPU_CARD", "spu_code": bare_code},
        )
        assert r_unauth.status_code == 401
        assert r_unauth.json()["code"] == 40101

        r_unauth_search = await client.get("/api/v1/cs/spu-cards/search", params={"keyword": "T恤"})
        assert r_unauth_search.status_code == 401
        assert r_unauth_search.json()["code"] == 40101

        # 2. Unauthorized roles -> 403 / 40301 + RBAC_FORBIDDEN audit row
        for blocked_user in (designer, ops, admin):
            r_forb = await client.post(
                "/api/v1/cs/assistant-and-qc-loop",
                headers={"Authorization": f"Bearer {_tok(blocked_user)}"},
                json={"action": "GET_SPU_CARD", "spu_code": bare_code},
            )
            assert r_forb.status_code == 403
            assert r_forb.json()["code"] == 40301

        audit_rows = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(
                    GovAuditLog.action_code == "RBAC_FORBIDDEN",
                    GovAuditLog.operator_id == designer.id,
                )
            )
        ).scalars().all()
        assert len(audit_rows) >= 1

        # 3. Authorized cross-dept roles (CS head, PROD head, WAREHOUSE_QC) succeed & degrade gracefully
        for ok_user in (cs_head, prod_head, wh_user):
            r_ok = await client.post(
                "/api/v1/cs/assistant-and-qc-loop",
                headers={"Authorization": f"Bearer {_tok(ok_user)}"},
                json={"action": "GET_SPU_CARD", "spu_code": bare_code},
            )
            assert r_ok.status_code == 200, r_ok.text
            card = r_ok.json()["data"]["spu_param_card"]
            assert card["inventory_snapshot_available"] is False
            assert card["total_sellable_qty"] == 0
            assert card["channel_totals"] == {
                "DOUYIN": 0,
                "TMALL": 0,
                "WECHAT_VIDEO": 0,
                "XIAOHONGSHU": 0,
            }
            assert card["skus"][0]["stock_status"] == "OUT_OF_STOCK"
            assert "洗护说明" in card["missing_experience_fields"]
            assert "unit_cost_price" not in r_ok.text
            assert "promo_floor_price" not in r_ok.text

        # 4. Blank query -> 422 / 40001
        r_blank = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers={"Authorization": f"Bearer {_tok(cs_head)}"},
            json={"action": "GET_SPU_CARD", "spu_code": "   ", "keyword": ""},
        )
        assert r_blank.status_code == 422
        assert r_blank.json()["code"] == 40001

        # 5. Non-existent SPU / keyword -> 404
        r_404 = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers={"Authorization": f"Bearer {_tok(cs_head)}"},
            json={"action": "GET_SPU_CARD", "spu_code": "SPU-DOES-NOT-EXIST-999"},
        )
        assert r_404.status_code == 404

        r_kw_404 = await client.post(
            "/api/v1/cs/assistant-and-qc-loop",
            headers={"Authorization": f"Bearer {_tok(cs_head)}"},
            json={"action": "GET_SPU_CARD", "keyword": "完全不存在的商品名称XYZ"},
        )
        assert r_kw_404.status_code == 404
