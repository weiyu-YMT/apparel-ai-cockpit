"""Integration & security tests for DEV-014: API-017/020/021/022 (TC-018, TC-020, 10s breaker).

Covers:
1. TC-018 five-slot media completeness (API-017): missing 3:4 & missing 藏青色 SKC -> INCOMPLETE,
   42212 on DRAFT SPU, 42215 blocking INCOMPLETE/promotion_paused SPUs in API-020, completion -> COMPLETE.
2. TC-020 full 4-channel pipeline (API-020 -> API-021 -> API-022): Douyin missing qc_report +
   藏青色 SKU mapped to 驼色 image -> INTERCEPTED + CHK-003 & CHK-025; Tmall 12+4 PASS -> READY_TO_PUBLISH;
   API-022 splits published_list=[TMALL] (.xlsx in MinIO, 0 cost cols) vs intercepted_list=[DOUYIN],
   raises 42216 when all drafts intercepted; PATROL_BYPASS catches SPU-095 -> CHK-027.
3. 10s visual AI timeout circuit breaker (graceful manual checklist 50301 + strict 503/50301),
   INTERCEPT_OBSERVATION_ONLY toggle, and Visual Dept Head logged OCR false-positive override.
4. RBAC (`40101`, `40301` + `RBAC_FORBIDDEN` audit), optimistic lock `40901`, `@idempotent` replay,
   and strict cleanup of MinIO `biz-assets/listing-exports/*` + Redis + rolled-back PG16.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.ecom_adapter import LISTING_EXPORT_PREFIX
from app.ai_engine.visual_precheck import (
    VisualPrecheckEngine,
    VisualPrecheckInput,
    VisualPrecheckOutcome,
)
from app.core.config import Settings, get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.exceptions import BizError
from app.core.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER
from app.core.redis_client import close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.core.storage import get_storage
from app.main import create_app
from app.models.channel import OpsChannelListing
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.visual import VisAssetPackage
from app.schemas.visual_listing import ListingPrecheckRequest, VisualOverrideItem
from app.services.listing_service import run_listing_precheck


@pytest.fixture
async def clean_redis_and_minio_dev014() -> AsyncIterator[list[str]]:
    await close_redis()
    created_minio_keys: list[str] = []
    yield created_minio_keys
    client = get_redis()
    keys: list[str] = []
    for pattern in (
        "idem:API-017*",
        "idem:API-020*",
        "idem:API-021*",
        "idem:API-022*",
        "cs:spu_card:*",
        "cfg:rules:*",
    ):
        keys.extend([k async for k in client.scan_iter(match=pattern)])
    if keys:
        await client.delete(*keys)
    await close_redis()
    storage = get_storage()
    for obj_key in created_minio_keys:
        with contextlib.suppress(Exception):
            await storage.delete_biz_asset(obj_key)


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


async def _seed_two_color_spu(
    session: AsyncSession,
    *,
    spu_code: str,
    actor_id: int,
    master_status: str = "VALIDATED_ACTIVE",
    promotion_paused: bool = False,
    qc_report_url: str | None = "https://minio.local/biz-assets/qc-088.pdf",
) -> tuple[ProdSpuMaster, str, str]:
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name="高奢双面绵羊毛桑蚕丝大衣",
        standard_title="秋冬季双面绵羊毛桑蚕丝宽松大衣",
        category_path="女装/外套/毛呢大衣",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 81007-2022",
        safety_category="C",
        qc_report_url=qc_report_url,
        fabric_composition_json=[
            {
                "part": "面料",
                "fibers": [
                    {"name": "绵羊毛", "pct": 85.0},
                    {"name": "桑蚕丝", "pct": 15.0},
                ],
            }
        ],
        size_table_json={"unit": "cm", "sizes": ["M", "L"]},
        care_and_selling_json={"wash": "专业干洗"},
        default_ship_window="48H",
        promotion_paused=promotion_paused,
        master_status=master_status,
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(spu)
    await session.flush()

    skc_camel = f"{spu_code}-CAMEL"
    skc_navy = f"{spu_code}-NAVY"
    session.add_all(
        [
            ProdSkuMaster(
                spu_id=spu.id,
                spu_code=spu_code,
                skc_color_code=skc_camel,
                color_name="驼色",
                size_code="M",
                sku_code=f"SKU-{spu_code}-CAMEL-M",
                tag_orig_price=Decimal("1699.00"),
                daily_sell_price=Decimal("1299.00"),
                promo_floor_price=Decimal("1099.00"),
                unit_cost_price=Decimal("188.50"),
                created_by=actor_id,
                updated_by=actor_id,
            ),
            ProdSkuMaster(
                spu_id=spu.id,
                spu_code=spu_code,
                skc_color_code=skc_navy,
                color_name="藏青色",
                size_code="L",
                sku_code=f"SKU-{spu_code}-NAVY-L",
                tag_orig_price=Decimal("1699.00"),
                daily_sell_price=Decimal("1299.00"),
                promo_floor_price=Decimal("1099.00"),
                unit_cost_price=Decimal("188.50"),
                created_by=actor_id,
                updated_by=actor_id,
            ),
        ]
    )
    await session.flush()
    return spu, skc_camel, skc_navy


@pytest.mark.asyncio
async def test_tc018_five_slot_package_completeness_and_draft_precondition_42212_42215(
    rolled_back_session: AsyncSession,
    clean_redis_and_minio_dev014: list[str],
) -> None:
    asset_spec = _make_user("asset", "苏素材", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_ASSET_SPEC])
    ops = _make_user("ops", "周运营", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    rolled_back_session.add_all([asset_spec, ops])
    await rolled_back_session.flush()

    suffix = uuid.uuid4().hex[:5].upper()
    spu_draft, _, _ = await _seed_two_color_spu(
        rolled_back_session,
        spu_code=f"SPU-DR-{suffix}",
        actor_id=asset_spec.id,
        master_status="DRAFT",
    )
    spu_088, skc_camel, skc_navy = await _seed_two_color_spu(
        rolled_back_session,
        spu_code=f"SPU-88-{suffix}",
        actor_id=asset_spec.id,
    )
    spu_paused, _, _ = await _seed_two_color_spu(
        rolled_back_session,
        spu_code=f"SPU-PZ-{suffix}",
        actor_id=asset_spec.id,
        promotion_paused=True,
    )

    app = _app_with_session(rolled_back_session)
    asset_headers = {"Authorization": f"Bearer {_tok(asset_spec)}"}
    ops_headers = {"Authorization": f"Bearer {_tok(ops)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. DRAFT SPU blocked by API-017 with 422 / 42212
        r_draft = await client.post(
            "/api/v1/visual/packages/collect",
            headers={**asset_headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())},
            json={"items": [{"spu_code": spu_draft.spu_code}]},
        )
        assert r_draft.status_code == 422
        assert r_draft.json()["code"] == 42212

        # 2. TC-018: Missing 3:4 main image & missing 藏青色 SKC image -> INCOMPLETE
        r_inc = await client.post(
            "/api/v1/visual/packages/collect",
            headers={**asset_headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())},
            json={
                "batch_no": "BATCH-2026W4",
                "items": [
                    {
                        "spu_code": spu_088.spu_code,
                        "main_1x1_assets": [
                            {"url": "https://img.local/88-1x1.jpg", "width": 800, "height": 800}
                        ],
                        "main_3x4_assets": [],  # Missing 3:4!
                        "white_bg_assets": {
                            "800x800": {"url": "https://img.local/88-wb.jpg", "width": 800, "height": 800}
                        },
                        "skc_color_imgs": {
                            skc_camel: {"url": "https://img.local/88-camel.jpg", "detected_color": "驼色"}
                            # Missing skc_navy (藏青色)!
                        },
                        "detail_slices": [
                            {"url": "https://img.local/88-detail-1.jpg", "is_size_chart": True}
                        ],
                    }
                ],
            },
        )
        assert r_inc.status_code == 200, r_inc.text
        res0 = r_inc.json()["data"]["results"][0]
        assert res0["is_complete"] is False
        assert res0["package_complete_status"] == "INCOMPLETE"
        assert res0["main_1x1_ok"] is True
        assert res0["main_3x4_ok"] is False
        assert res0["white_bg_ok"] is True
        assert res0["missing_skc_colors"] == ["藏青色"]
        assert "缺3:4竖版主图" in res0["missing_slots"]
        assert "缺SKU颜色图: 藏青色" in res0["missing_slots"]

        # 3. API-020 blocks INCOMPLETE & promotion_paused SPUs -> 422 / 42215
        r_block = await client.post(
            "/api/v1/listings/drafts/batch-generate",
            headers={**ops_headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())},
            json={"spu_codes": [spu_088.spu_code, spu_paused.spu_code]},
        )
        assert r_block.status_code == 422
        assert r_block.json()["code"] == 42215
        assert len(r_block.json()["data"]["skipped_spus"]) == 2

        # 4. Complete missing 3:4 + 藏青色 SKC image -> immediate COMPLETE!
        r_ok = await client.post(
            "/api/v1/visual/packages/collect",
            headers={**asset_headers, IDEMPOTENCY_HEADER: str(uuid.uuid4())},
            json={
                "items": [
                    {
                        "spu_code": spu_088.spu_code,
                        "main_1x1_assets": [
                            {"url": "https://img.local/88-1x1.jpg", "width": 1000, "height": 1000}
                        ],
                        "main_3x4_assets": [
                            {"url": "https://img.local/88-3x4.jpg", "width": 750, "height": 1000}
                        ],
                        "white_bg_assets": {
                            "800x800": {"url": "https://img.local/88-wb.jpg", "width": 800, "height": 800}
                        },
                        "skc_color_imgs": {
                            skc_camel: {"url": "https://img.local/88-camel.jpg", "detected_color": "驼色"},
                            skc_navy: {"url": "https://img.local/88-navy.jpg", "detected_color": "藏青色"},
                        },
                        "detail_slices": [
                            {"url": "https://img.local/88-detail-1.jpg", "is_size_chart": True}
                        ],
                        "version": res0["version"],
                    }
                ]
            },
        )
        assert r_ok.status_code == 200, r_ok.text
        res_ok = r_ok.json()["data"]["results"][0]
        assert res_ok["is_complete"] is True
        assert res_ok["package_complete_status"] == "COMPLETE"
        assert res_ok["missing_skc_colors"] == []
        assert res_ok["has_size_chart_slice"] is True

        # 5. GET list & detail
        r_list = await client.get(
            "/api/v1/visual/packages",
            headers=asset_headers,
            params={"keyword": spu_088.spu_code, "package_complete_status": "COMPLETE"},
        )
        assert r_list.status_code == 200
        assert r_list.json()["data"]["total"] == 1

        r_det = await client.get(
            f"/api/v1/visual/packages/{spu_088.spu_code}",
            headers=asset_headers,
        )
        assert r_det.status_code == 200
        assert r_det.json()["data"]["is_complete"] is True


@pytest.mark.asyncio
async def test_tc020_four_channel_precheck_chk003_chk025_publish_42216_and_patrol_bypass_chk027(
    rolled_back_session: AsyncSession,
    clean_redis_and_minio_dev014: list[str],
) -> None:
    asset_spec = _make_user("asset", "苏素材", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_ASSET_SPEC])
    ops = _make_user("ops", "周运营", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    listing_spec = _make_user("lister", "钱上架", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_LISTING_SPEC])
    rolled_back_session.add_all([asset_spec, ops, listing_spec])
    await rolled_back_session.flush()

    suffix = uuid.uuid4().hex[:5].upper()
    spu_088, skc_camel, skc_navy = await _seed_two_color_spu(
        rolled_back_session,
        spu_code=f"SPU-20-{suffix}",
        actor_id=asset_spec.id,
    )
    app = _app_with_session(rolled_back_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Step 0: Collect COMPLETE five-slot package
        r_pkg = await client.post(
            "/api/v1/visual/packages/collect",
            headers={
                "Authorization": f"Bearer {_tok(asset_spec)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={
                "items": [
                    {
                        "spu_code": spu_088.spu_code,
                        "main_1x1_assets": [
                            {"url": "https://img.local/1x1.jpg", "width": 800, "height": 800, "dominant_hue": 35}
                        ],
                        "main_3x4_assets": [
                            {"url": "https://img.local/3x4.jpg", "width": 750, "height": 1000, "dominant_hue": 38}
                        ],
                        "white_bg_assets": {
                            "800x800": {"url": "https://img.local/wb.jpg", "width": 800, "height": 800}
                        },
                        "skc_color_imgs": {
                            skc_camel: {"url": "https://img.local/camel.jpg", "detected_color": "驼色"},
                            skc_navy: {"url": "https://img.local/navy.jpg", "detected_color": "藏青色"},
                        },
                        "detail_slices": [
                            {"url": "https://img.local/det.jpg", "is_size_chart": True}
                        ],
                    }
                ]
            },
        )
        assert r_pkg.status_code == 200, r_pkg.text

        # P1-03 gate: mark collected visual package color_audit_status='APPROVED' (API-019 pass)
        pkg_row = (
            await rolled_back_session.execute(
                select(VisAssetPackage).where(
                    VisAssetPackage.spu_id == spu_088.id,
                    VisAssetPackage.is_current.is_(True),
                )
            )
        ).scalar_one()
        pkg_row.color_audit_status = "APPROVED"
        await rolled_back_session.flush()

        # Step 1: API-020 generate 4-channel drafts (DOUYIN/TMALL/WECHAT_VIDEO/XIAOHONGSHU)
        r_gen = await client.post(
            "/api/v1/listings/drafts/batch-generate",
            headers={
                "Authorization": f"Bearer {_tok(ops)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={"spu_codes": [spu_088.spu_code]},
        )
        assert r_gen.status_code == 200, r_gen.text
        drafts = r_gen.json()["data"]["created_drafts"]
        assert len(drafts) == 4
        assert "unit_cost_price" not in r_gen.text
        assert "188.50" not in r_gen.text
        by_channel = {d["channel_code"]: d for d in drafts}
        dy_id = by_channel["DOUYIN"]["listing_id"]
        tm_id = by_channel["TMALL"]["listing_id"]

        # Inject TC-020 defects into DOUYIN draft via PATCH: missing qc_report_url + 藏青色 wrong 驼色 image!
        r_patch = await client.patch(
            f"/api/v1/listings/{dy_id}",
            headers={
                "Authorization": f"Bearer {_tok(ops)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={
                "version": by_channel["DOUYIN"]["version"],
                "pit_mapping_payload_json": {
                    "qc_report_url": "",
                    "pit_slots": {
                        "skc_color_imgs": {
                            skc_camel: {"url": "https://img.local/camel.jpg", "detected_color": "驼色"},
                            skc_navy: {"url": "https://img.local/wrong-camel.jpg", "detected_color": "驼色"},
                        }
                    },
                },
            },
        )
        assert r_patch.status_code == 200, r_patch.text

        # Stale version PATCH -> 409 / 40901
        r_stale = await client.patch(
            f"/api/v1/listings/{dy_id}",
            headers={
                "Authorization": f"Bearer {_tok(ops)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={"version": 1, "channel_title": "stale"},
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901

        # Step 2: API-021 dual precheck on [DOUYIN, TMALL]
        r_pre = await client.post(
            "/api/v1/listings/precheck",
            headers={
                "Authorization": f"Bearer {_tok(listing_spec)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={"listing_ids": [dy_id, tm_id]},
        )
        assert r_pre.status_code == 200, r_pre.text
        pre_data = r_pre.json()["data"]
        assert pre_data["ready_count"] == 1
        assert pre_data["intercepted_count"] == 1
        pre_by_id = {r["listing_id"]: r for r in pre_data["results"]}

        dy_res = pre_by_id[dy_id]
        assert dy_res["attr_12_passed"] is False
        assert dy_res["visual_4_passed"] is False
        assert dy_res["overall_status"] == "INTERCEPTED"
        assert any("质检报告" in msg for msg in dy_res["failed_attrs"])
        assert any("颜色错配" in msg for msg in dy_res["failed_visual_items"])
        assert len(dy_res["ticket_nos"]) == 2  # CHK-003 + CHK-025!

        tm_res = pre_by_id[tm_id]
        assert tm_res["attr_12_passed"] is True
        assert tm_res["visual_4_passed"] is True
        assert tm_res["overall_status"] == "READY_TO_PUBLISH"
        assert tm_res["ticket_nos"] == []
        customs_item = next(a for a in tm_res["attr_items"] if a["key"] == "customs_declaration")
        assert customs_item["status"] == "EXEMPT_DOMESTIC"

        # Verify CHK-003 & CHK-025 persisted in gov_alert_ticket
        tkts = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no.in_(dy_res["ticket_nos"]))
            )
        ).scalars().all()
        assert {t.rule_code for t in tkts} == {"CHK-003", "CHK-025"}

        # Step 3a: API-022 with ONLY intercepted draft -> HTTP 422 / 42216
        r_42216 = await client.post(
            "/api/v1/listings/batch-publish",
            headers={
                "Authorization": f"Bearer {_tok(listing_spec)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={"mode": "PUBLISH_READY", "listing_ids": [dy_id]},
        )
        assert r_42216.status_code == 422
        assert r_42216.json()["code"] == 42216

        # Step 3b: API-022 mixed batch [DOUYIN, TMALL] -> publishes TMALL, intercepts DOUYIN!
        r_pub = await client.post(
            "/api/v1/listings/batch-publish",
            headers={
                "Authorization": f"Bearer {_tok(listing_spec)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={"mode": "PUBLISH_READY", "listing_ids": [dy_id, tm_id]},
        )
        assert r_pub.status_code == 200, r_pub.text
        pub_data = r_pub.json()["data"]
        assert len(pub_data["published_list"]) == 1
        assert pub_data["published_list"][0]["channel_code"] == "TMALL"
        assert pub_data["published_list"][0]["pit_mapping_ok"] is True
        assert len(pub_data["intercepted_list"]) == 1
        assert pub_data["intercepted_list"][0]["channel_code"] == "DOUYIN"

        pkg_name = pub_data["export_package_name"]
        assert pkg_name and pkg_name.endswith(".xlsx")
        clean_redis_and_minio_dev014.append(f"{LISTING_EXPORT_PREFIX}{pkg_name}")

        # Download exported pit-mapping Excel pack and assert ONLY TMALL row & ZERO cost columns!
        r_dl = await client.get(
            f"/api/v1/listings/export-packages/{pkg_name}",
            headers={"Authorization": f"Bearer {_tok(listing_spec)}"},
        )
        assert r_dl.status_code == 200
        wb = load_workbook(io.BytesIO(r_dl.content), read_only=True)
        ws = wb.active
        assert ws is not None
        excel_rows = list(ws.iter_rows(values_only=True))
        wb.close()
        assert len(excel_rows) == 2  # Header + 1 TMALL row (DOUYIN NEVER exported!)
        assert excel_rows[1][0] == "TMALL"
        all_excel_text = " ".join(str(c) for row in excel_rows for c in row if c is not None)
        assert "DOUYIN" not in all_excel_text
        assert "unit_cost_price" not in all_excel_text
        assert "188.50" not in all_excel_text

        # Confirm DB state: TMALL=PUBLISHED, DOUYIN=INTERCEPTED
        tm_db = (
            await rolled_back_session.execute(
                select(OpsChannelListing).where(OpsChannelListing.id == tm_id)
            )
        ).scalar_one()
        dy_db = (
            await rolled_back_session.execute(
                select(OpsChannelListing).where(OpsChannelListing.id == dy_id)
            )
        ).scalar_one()
        assert tm_db.listing_status == "PUBLISHED"
        assert dy_db.listing_status == "INTERCEPTED"

        # Step 4: API-022 PATROL_BYPASS catches private unverified Xiaohongshu SPU-095 -> CHK-027
        r_patrol = await client.post(
            "/api/v1/listings/batch-publish",
            headers={
                "Authorization": f"Bearer {_tok(listing_spec)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={
                "mode": "PATROL_BYPASS",
                "online_listings": [
                    {
                        "spu_code": spu_088.spu_code,
                        "channel_code": "TMALL",
                        "platform_item_id": pub_data["published_list"][0]["platform_item_id"],
                    },
                    {
                        "spu_code": f"SPU-95-{suffix}",
                        "channel_code": "XIAOHONGSHU",
                        "platform_item_id": "XHS-BYPASS-999",
                    },
                ],
            },
        )
        assert r_patrol.status_code == 200, r_patrol.text
        patrol_data = r_patrol.json()["data"]
        assert len(patrol_data["bypass_findings"]) == 1
        assert patrol_data["bypass_findings"][0]["spu_code"] == f"SPU-95-{suffix}"
        assert len(patrol_data["bypass_alert_tickets"]) == 1
        bypass_tkt = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(
                    GovAlertTicket.ticket_no == patrol_data["bypass_alert_tickets"][0]
                )
            )
        ).scalar_one()
        assert bypass_tkt.rule_code == "CHK-027"
        assert bypass_tkt.severity_level == "MEDIUM"

        # Verify GET /api/v1/listings returns accurate tab counts
        r_list = await client.get(
            "/api/v1/listings",
            headers={"Authorization": f"Bearer {_tok(ops)}"},
        )
        assert r_list.status_code == 200
        tabs = r_list.json()["data"]["tab_counts"]
        assert tabs["published"] >= 1
        assert tabs["intercepted"] >= 1


@pytest.mark.asyncio
async def test_visual_precheck_10s_timeout_breaker_observation_mode_and_head_exemption(
    rolled_back_session: AsyncSession,
    clean_redis_and_minio_dev014: list[str],
) -> None:
    vis_head = _make_user("vhead", "林视主", "VISUAL", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    listing_spec = _make_user("lister", "钱上架", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_LISTING_SPEC])
    rolled_back_session.add_all([vis_head, listing_spec])
    await rolled_back_session.flush()

    suffix = uuid.uuid4().hex[:5].upper()
    spu, skc_camel, skc_navy = await _seed_two_color_spu(
        rolled_back_session,
        spu_code=f"SPU-AI-{suffix}",
        actor_id=vis_head.id,
    )
    pkg = VisAssetPackage(
        spu_id=spu.id,
        spu_code=spu.spu_code,
        main_1x1_urls_json=[
            {"url": "https://img.local/1x1.jpg", "width": 800, "height": 800, "ocr_text": "全网销量第一大衣"}
        ],
        main_3x4_urls_json=[{"url": "https://img.local/3x4.jpg", "width": 750, "height": 1000}],
        white_bg_urls_json={"800x800": {"url": "https://img.local/wb.jpg", "width": 800, "height": 800}},
        skc_color_imgs_json={
            skc_camel: {"url": "https://img.local/c.jpg", "detected_color": "驼色"},
            skc_navy: {"url": "https://img.local/n.jpg", "detected_color": "藏青色"},
        },
        detail_slices_json=[{"url": "https://img.local/d.jpg", "is_size_chart": True}],
        color_audit_status="APPROVED",
        package_complete_status="COMPLETE",
        created_by=vis_head.id,
        updated_by=vis_head.id,
    )
    rolled_back_session.add(pkg)
    await rolled_back_session.flush()

    app = _app_with_session(rolled_back_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_gen = await client.post(
            "/api/v1/listings/drafts/batch-generate",
            headers={
                "Authorization": f"Bearer {_tok(listing_spec)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={"spu_codes": [spu.spu_code], "target_channels": ["TMALL"]},
        )
        assert r_gen.status_code == 200
        lid = r_gen.json()["data"]["created_drafts"][0]["listing_id"]

    # 1. Slow visual provider exceeding timeout -> graceful degradation to 4-item manual checklist
    class _SlowVisualProvider:
        async def evaluate(self, _payload: VisualPrecheckInput) -> VisualPrecheckOutcome:
            await asyncio.sleep(0.5)
            return VisualPrecheckOutcome(passed=True)

    slow_engine = VisualPrecheckEngine(provider=_SlowVisualProvider(), timeout_sec=0.05)
    lister_ctx = build_user_context(listing_spec)
    vhead_ctx = build_user_context(vis_head)

    res_deg = await run_listing_precheck(
        rolled_back_session,
        lister_ctx,
        ListingPrecheckRequest(listing_ids=[lid], strict_ai_required=False),
        visual_engine=slow_engine,
    )
    assert res_deg.degraded_count == 1
    item_deg = res_deg.results[0]
    assert item_deg.degraded_to_manual is True
    assert item_deg.fallback_error_code == 50301
    assert len(item_deg.manual_checklist) == 4
    assert item_deg.visual_4_passed is False
    assert item_deg.overall_status == "DRAFT"  # Never falsely READY_TO_PUBLISH!

    # Strict mode raises HTTP 503 / 50301
    with pytest.raises(BizError) as exc_info:
        await run_listing_precheck(
            rolled_back_session,
            lister_ctx,
            ListingPrecheckRequest(listing_ids=[lid], strict_ai_required=True),
            visual_engine=slow_engine,
        )
    assert exc_info.value.http_status == 503
    assert exc_info.value.code == 50301

    # 2. INTERCEPT_OBSERVATION_ONLY=True logs CHK-025 while allowing READY_TO_PUBLISH
    obs_settings = Settings(INTERCEPT_OBSERVATION_ONLY=True)
    res_obs = await run_listing_precheck(
        rolled_back_session,
        lister_ctx,
        ListingPrecheckRequest(listing_ids=[lid]),
        settings=obs_settings,
    )
    assert res_obs.observation_only is True
    assert res_obs.results[0].visual_4_passed is False
    assert res_obs.results[0].overall_status == "READY_TO_PUBLISH"
    assert len(res_obs.results[0].ticket_nos) == 1

    # 3. Non-Visual-Head trying OCR false-positive override -> 403 / 40301
    with pytest.raises(BizError) as forb_exc:
        await run_listing_precheck(
            rolled_back_session,
            lister_ctx,
            ListingPrecheckRequest(
                listing_ids=[lid],
                manual_overrides=[
                    VisualOverrideItem(
                        listing_id=lid,
                        check_key="image_ocr_forbidden_words",
                        override_reason="误判印花纹理",
                    )
                ],
            ),
        )
    assert forb_exc.value.http_status == 403
    assert forb_exc.value.code == 40301

    # 4. Visual Dept Head logged false-positive exemption -> EXEMPTED & READY_TO_PUBLISH
    res_exempt = await run_listing_precheck(
        rolled_back_session,
        vhead_ctx,
        ListingPrecheckRequest(
            listing_ids=[lid],
            manual_overrides=[
                VisualOverrideItem(
                    listing_id=lid,
                    check_key="image_ocr_forbidden_words",
                    override_reason="视觉主管复核确认为艺术花纹误识，实拍无违禁文案",
                )
            ],
        ),
    )
    assert res_exempt.results[0].visual_4_passed is True
    assert res_exempt.results[0].overall_status == "READY_TO_PUBLISH"
    ocr_item = next(
        v for v in res_exempt.results[0].visual_items if v.key == "image_ocr_forbidden_words"
    )
    assert ocr_item.status == "EXEMPTED"


@pytest.mark.asyncio
async def test_visual_and_listing_rbac_and_idempotency(
    rolled_back_session: AsyncSession,
    clean_redis_and_minio_dev014: list[str],
) -> None:
    asset_spec = _make_user("asset", "苏素材", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_ASSET_SPEC])
    ops = _make_user("ops", "周运营", "OPS", "EMPLOYEE", [RoleCode.ROLE_OPS_CHANNEL])
    cs_spec = _make_user("cs", "林客服", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    proc_spec = _make_user("proc", "赵采购", "PROC", "EMPLOYEE", [RoleCode.ROLE_PROC_SPEC])
    admin = _make_user("adm", "系管", "IT", "ADMIN", [RoleCode.ROLE_SYS_ADMIN])
    rolled_back_session.add_all([asset_spec, ops, cs_spec, proc_spec, admin])
    await rolled_back_session.flush()

    suffix = uuid.uuid4().hex[:5].upper()
    spu, _, _ = await _seed_two_color_spu(
        rolled_back_session, spu_code=f"SPU-RB-{suffix}", actor_id=asset_spec.id
    )
    app = _app_with_session(rolled_back_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Unauthenticated -> 401 / 40101
        for url in ("/api/v1/visual/packages", "/api/v1/listings"):
            r_un = await client.get(url)
            assert r_un.status_code == 401
            assert r_un.json()["code"] == 40101

        # 2. CS / PROC / ADMIN blocked from visual packages & listings (403 / 40301 + audit)
        for blocked in (cs_spec, proc_spec, admin):
            r_v = await client.get(
                "/api/v1/visual/packages",
                headers={"Authorization": f"Bearer {_tok(blocked)}"},
            )
            assert r_v.status_code == 403
            assert r_v.json()["code"] == 40301

            r_l = await client.get(
                "/api/v1/listings",
                headers={"Authorization": f"Bearer {_tok(blocked)}"},
            )
            assert r_l.status_code == 403
            assert r_l.json()["code"] == 40301

        # 3. ROLE_OPS_CHANNEL blocked from API-022 batch-publish (requires ops:listing:publish)
        r_ops_pub = await client.post(
            "/api/v1/listings/batch-publish",
            headers={
                "Authorization": f"Bearer {_tok(ops)}",
                IDEMPOTENCY_HEADER: str(uuid.uuid4()),
            },
            json={"mode": "PUBLISH_READY", "listing_ids": [1]},
        )
        assert r_ops_pub.status_code == 403
        assert r_ops_pub.json()["code"] == 40301

        # 4. API-017 @idempotent replay
        idem = str(uuid.uuid4())
        body = {"items": [{"spu_code": spu.spu_code}]}
        r1 = await client.post(
            "/api/v1/visual/packages/collect",
            headers={"Authorization": f"Bearer {_tok(asset_spec)}", IDEMPOTENCY_HEADER: idem},
            json=body,
        )
        assert r1.status_code == 200
        assert r1.headers.get(REPLAY_HEADER) == "false"

        r2 = await client.post(
            "/api/v1/visual/packages/collect",
            headers={"Authorization": f"Bearer {_tok(asset_spec)}", IDEMPOTENCY_HEADER: idem},
            json=body,
        )
        assert r2.status_code == 200
        assert r2.headers.get(REPLAY_HEADER) == "true"

        audit_rows = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(
                    GovAuditLog.action_code == "RBAC_FORBIDDEN",
                    GovAuditLog.operator_id == cs_spec.id,
                )
            )
        ).scalars().all()
        assert len(audit_rows) >= 1
