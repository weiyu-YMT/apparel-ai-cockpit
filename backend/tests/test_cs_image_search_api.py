"""Live PG16 pgvector HNSW + Redis E2E tests for DEV-031 (API-032 IMAGE_SEARCH / REQ-054 / TC-029).

Covers:
1. Real PG16 `vis_image_vector_index` (`vector(512)` + `USING hnsw (embedding vector_cosine_ops)`)
   multi-scale indexing under least-privilege `app_rw_user` (zero DELETE — ON CONFLICT DO UPDATE).
2. Multipart `POST /api/v1/cs/image-search` (Ctrl+V clipboard screenshot flow) & unified JSON
   `POST /api/v1/cs/assistant-and-qc-loop` (`action="IMAGE_SEARCH"`):
   - Cropped local cuff & collar detail screenshots recall exact parent SPU at Rank #1 in TOP5
     within `<= 3000ms` SLA (`within_sla=True`).
   - Multi-channel stock accurately aggregated & negative stock strictly clamped to `0`.
   - Clicking Rank #1 seamlessly loads `GET_SPU_CARD`.
   - Unrelated foreign neon noise image triggers `low_confidence_warning=True` + `manual_guidance_tip`.
   - Corrupt upload & 10s AI timeout degrade cleanly (`degraded_to_manual=True`).
   - Strict `RULE-036` zero cost (`unit_cost_price`, `320.00`), zero floor price (`450.00`), and
     zero supplier identity leakage!
3. RBAC enforcement (`ROLE_DESIGNER` denied `40301` on CS image search; `ROLE_CS_SPEC` denied `40301`
   on vector indexing) + `vis_asset_package COMPLETE` hook dispatches async vector indexing!
"""

from __future__ import annotations

import base64
import io
import json
import math
import random
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.image_embedding_engine import QueryEmbeddingResult
from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.desensitize import COST_SENSITIVE_KEYS
from app.core.redis_client import close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.channel import OpsChannelInventorySnap
from app.models.governance import GovAuditLog, SysUser
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupSupplierProfile
from app.models.visual import VisAssetPackage
from app.schemas.visual_listing import (
    VisualAssetMeta,
    VisualPackageCollectRequest,
    VisualPackageItemInput,
)
from app.services.cs_image_search_service import (
    MAX_QUERY_IMAGE_BYTES,
    search_similar_styles_by_image,
)
from app.services.visual_package_service import collect_visual_packages
from app.tasks.visual_tasks import index_visual_package_vectors_async


@pytest.fixture
async def clean_redis_dev031() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in ("idem:API-032*", "cs:spu_card:SPU-D31-*", "cfg:rules:*"):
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


def _make_garment_image(pattern: str, size: tuple[int, int] = (180, 220)) -> Image.Image:
    w, h = size
    img = Image.new("RGB", (w, h), (255, 255, 255))
    px = img.load()
    assert px is not None
    x0, x1 = w // 6, w - (w // 6)
    y0, y1 = h // 10, h - (h // 10)
    for y in range(y0, y1):
        for x in range(x0, x1):
            if pattern == "camel_twill":
                d = 18 if ((x * 2 + y) % 6 < 3) else -16
                px[x, y] = (176 + d, 130 + d, 84 + d)
            elif pattern == "navy_stripe":
                px[x, y] = (26, 50, 108) if ((y // 8) % 2 == 0) else (232, 236, 244)
            elif pattern == "crimson_silk":
                sh = int(12 * math.sin(x * 0.25))
                px[x, y] = (max(0, min(245, 170 + sh)), 26, 46)
            elif pattern == "emerald_plaid":
                is_bar = (x % 14 < 3) or (y % 14 < 3)
                px[x, y] = (16, 72, 42) if is_bar else (34, 136, 84)
            else:
                rib = 18 if (x % 4 < 2) else -14
                px[x, y] = (56 + rib, 58 + rib, 64 + rib)
    return img


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


async def _seed_catalog_spu(
    session: AsyncSession,
    *,
    spu_code: str,
    spu_name: str,
    supplier_id: int,
    actor_id: int,
    raw_pool_qty: int,
    channel_json: dict[str, int],
) -> tuple[ProdSpuMaster, VisAssetPackage]:
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name=spu_name,
        standard_title=f"2026秋冬{spu_name}",
        category_path="女装/外套",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 81007-2022",
        safety_category="B",
        primary_supplier_id=supplier_id,
        master_status="VALIDATED_ACTIVE",
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(spu)
    await session.flush()

    sku = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=f"{spu_code}-C01",
        sku_code=f"{spu_code}-C01-M",
        color_name="经典色",
        size_code="M",
        tag_orig_price=Decimal("899.00"),
        daily_sell_price=Decimal("599.00"),
        promo_floor_price=Decimal("450.00"),
        unit_cost_price=Decimal("320.00"),
        safety_stock_threshold=10,
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(sku)
    await session.flush()

    inv = OpsChannelInventorySnap(
        sku_id=sku.id,
        sku_code=sku.sku_code,
        spu_code=spu_code,
        raw_sellable_pool_qty=raw_pool_qty,
        channel_sellable_json=channel_json,
        created_by=actor_id,
        updated_by=actor_id,
    )
    pkg = VisAssetPackage(
        spu_id=spu.id,
        spu_code=spu_code,
        package_version=1,
        is_current=True,
        package_complete_status="COMPLETE",
        main_1x1_urls_json=[{"url": f"https://cdn.example.com/{spu_code}_1x1.png", "width": 800, "height": 800}],
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add_all([inv, pkg])
    await session.flush()
    return spu, pkg


@pytest.mark.integration
@pytest.mark.asyncio
async def test_dev031_pgvector_hnsw_local_detail_ctrlv_top5_sla_stock_clamping_and_rule036(
    rolled_back_session: AsyncSession,
    clean_redis_dev031: None,
) -> None:
    """E2E: PG16 pgvector HNSW TOP5 local-detail recall <=3s, stock clamp >=0, low-conf & RULE-036."""
    designer = _make_user("des31", "视觉专员小安", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    cs_spec = _make_user("cs31", "客服专员小晴", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    rolled_back_session.add_all([designer, cs_spec])
    await rolled_back_session.flush()

    supplier = SupSupplierProfile(
        supplier_code=f"SUP-D31-{uuid.uuid4().hex[:5].upper()}",
        supplier_name="绝密高定代工厂有限公司",
        supplier_type="EXISTING",
        settlement_terms_json={"deposit_pct": 30, "secret_cost_term": "320.00"},
        created_by=designer.id,
        updated_by=designer.id,
    )
    rolled_back_session.add(supplier)
    await rolled_back_session.flush()

    # Seed 5 visually distinct apparel styles (including 1 negative-stock style to verify >=0 clamping)
    specs = [
        (
            "camel_twill",
            "SPU-D31-CAMEL",
            "法式驼色斜纹羊毛风衣",
            45,
            {"DOUYIN": 20, "TMALL": 15, "WECHAT_VIDEO": 5, "XIAOHONGSHU": 5},
        ),
        (
            "navy_stripe",
            "SPU-D31-NAVY1",
            "藏青条纹针织毛衣",
            18,
            {"DOUYIN": 10, "TMALL": 8, "WECHAT_VIDEO": 0, "XIAOHONGSHU": 0},
        ),
        (
            "crimson_silk",
            "SPU-D31-CRIMS",
            "酒红重磅桑蚕丝礼服裙",
            -12,
            {"DOUYIN": -5, "TMALL": -7, "WECHAT_VIDEO": 0, "XIAOHONGSHU": 0},
        ),
        (
            "emerald_plaid",
            "SPU-D31-PLAID",
            "祖母绿格纹毛呢半身裙",
            30,
            {"DOUYIN": 12, "TMALL": 10, "WECHAT_VIDEO": 4, "XIAOHONGSHU": 4},
        ),
        (
            "charcoal_rib",
            "SPU-D31-CHARC",
            "炭灰坑条羊绒开衫",
            0,
            {"DOUYIN": 0, "TMALL": 0, "WECHAT_VIDEO": 0, "XIAOHONGSHU": 0},
        ),
    ]
    garment_images: dict[str, Image.Image] = {}
    for pat, code, name, pool, ch_map in specs:
        await _seed_catalog_spu(
            rolled_back_session,
            spu_code=code,
            spu_name=name,
            supplier_id=supplier.id,
            actor_id=designer.id,
            raw_pool_qty=pool,
            channel_json=ch_map,
        )
        garment_images[pat] = _make_garment_image(pat)

    app = _app_with_session(rolled_back_session)
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}
    cs_hdr = {"Authorization": f"Bearer {_tok(cs_spec)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # RBAC: CS spec denied on visual package admin list & indexing (403/40301),
        # allowed on read-only preview proxy (404 when ungenerated, never 403)
        r_cs_pkg_deny = await ac.get("/api/v1/visual/packages", headers=cs_hdr)
        assert r_cs_pkg_deny.status_code == 403
        assert r_cs_pkg_deny.json()["code"] == 40301

        r_cs_prev_ok_rbac = await ac.get(
            "/api/v1/visual/packages/SPU-D31-CAMEL/white-bg-preview/aligned_master",
            headers=cs_hdr,
        )
        assert r_cs_prev_ok_rbac.status_code == 404  # RBAC passed; crop simply not uploaded in this test

        r_cs_idx_deny = await ac.post(
            "/api/v1/cs/image-search/index",
            json={"spu_code": "SPU-D31-CAMEL", "images": []},
            headers=cs_hdr,
        )
        assert r_cs_idx_deny.status_code == 403
        assert r_cs_idx_deny.json()["code"] == 40301

        r_des_srch_deny = await ac.post(
            "/api/v1/cs/image-search",
            files={"file": ("crop.png", _png_bytes(garment_images["camel_twill"]), "image/png")},
            headers=des_hdr,
        )
        assert r_des_srch_deny.status_code == 403
        assert r_des_srch_deny.json()["code"] == 40301

        # 1) Index all 5 styles into live PG16 pgvector HNSW under app_rw_user (zero DELETE!)
        for pat, code, *_ in specs:
            r_idx = await ac.post(
                "/api/v1/cs/image-search/index",
                json={
                    "spu_code": code,
                    "include_storage_assets": False,
                    "images": [
                        {
                            "slice_type": "WHITE_BG",
                            "source_url": f"s3://biz-assets/white-bg/{code}.png",
                            "image_base64": _b64(_png_bytes(garment_images[pat])),
                        }
                    ],
                },
                headers=des_hdr,
            )
            assert r_idx.status_code == 200, r_idx.text
            d_idx = r_idx.json()["data"]
            assert d_idx["embedding_dim"] == 512
            assert d_idx["indexed_slice_count"] == 6

        # Re-index camel style to confirm idempotent ON CONFLICT DO UPDATE (version -> 2, zero DELETE)
        r_reidx = await ac.post(
            "/api/v1/cs/image-search/index",
            json={
                "spu_code": "SPU-D31-CAMEL",
                "include_storage_assets": False,
                "images": [
                    {
                        "slice_type": "WHITE_BG",
                        "source_url": "s3://biz-assets/white-bg/SPU-D31-CAMEL.png",
                        "image_base64": _b64(_png_bytes(garment_images["camel_twill"])),
                    }
                ],
            },
            headers=des_hdr,
        )
        assert r_reidx.status_code == 200
        ver_max = (
            await rolled_back_session.execute(
                text(
                    "SELECT MAX(version) FROM vis_image_vector_index "
                    "WHERE spu_code = 'SPU-D31-CAMEL' AND is_deleted = FALSE"
                )
            )
        ).scalar_one()
        assert int(ver_max) == 2

        # Stats endpoint reflects HNSW readiness
        r_stats = await ac.get("/api/v1/cs/image-search/stats", headers=cs_hdr)
        assert r_stats.status_code == 200
        d_stats = r_stats.json()["data"]
        assert d_stats["indexed_spu_count"] >= 5
        assert d_stats["indexed_vector_count"] >= 30
        assert d_stats["embedding_dim"] == 512
        assert d_stats["index_type"] == "HNSW_COSINE"

        # 2) Multipart Ctrl+V local cuff detail screenshot -> Rank #1 CAMEL within <=3000ms SLA!
        camel_cuff_patch = _png_bytes(garment_images["camel_twill"].crop((40, 135, 100, 195)))
        r_srch = await ac.post(
            "/api/v1/cs/image-search",
            files={"file": ("ctrl_v_cuff.png", camel_cuff_patch, "image/png")},
            data={"top_k": "5", "channel_code": "TMALL"},
            headers=cs_hdr,
        )
        assert r_srch.status_code == 200, r_srch.text
        d_srch = r_srch.json()["data"]
        assert d_srch["within_sla"] is True
        assert d_srch["elapsed_ms"] <= 3000
        assert d_srch["degraded_to_manual"] is False
        assert d_srch["low_confidence_warning"] is False
        assert len(d_srch["top_matches"]) == 5

        top1 = d_srch["top_matches"][0]
        assert top1["rank"] == 1
        assert top1["spu_code"] == "SPU-D31-CAMEL"
        assert Decimal(top1["similarity_score"]) >= Decimal("0.8000")
        assert top1["total_available_stock"] == 45
        assert top1["in_stock_qty"] == 45
        assert top1["channel_stocks"]["TMALL"] == 15
        assert top1["stock_status"] == "IN_STOCK"
        assert top1["sales_status"] == "ON_SALE"

        # Verify negative stock SPU in TOP5 is strictly clamped to 0 (Redline #4)
        by_code = {m["spu_code"]: m for m in d_srch["top_matches"]}
        assert by_code["SPU-D31-CRIMS"]["total_available_stock"] == 0
        assert by_code["SPU-D31-CRIMS"]["stock_status"] == "OUT_OF_STOCK"
        assert all(v >= 0 for v in by_code["SPU-D31-CRIMS"]["channel_stocks"].values())

        # Strict RULE-036 security scan: 0 cost, 0 floor price, 0 supplier leakage!
        raw_json = json.dumps(r_srch.json(), ensure_ascii=False)
        for forbidden_key in COST_SENSITIVE_KEYS:
            assert forbidden_key not in raw_json
        for forbidden_tok in ("320.00", "450.00", "promo_floor_price", "supplier_name", "绝密高定代工厂"):
            assert forbidden_tok not in raw_json

        # 3) Unified API-032 JSON IMAGE_SEARCH with cropped navy collar patch + click-through GET_SPU_CARD
        navy_collar_patch = _png_bytes(garment_images["navy_stripe"].crop((55, 25, 125, 95)))
        r_api032 = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            json={
                "action": "IMAGE_SEARCH",
                "image_base64": f"data:image/png;base64,{_b64(navy_collar_patch)}",
                "top_k": 5,
            },
            headers=cs_hdr,
        )
        assert r_api032.status_code == 200, r_api032.text
        d_a = r_api032.json()["data"]
        assert d_a["action"] == "IMAGE_SEARCH"
        assert d_a["top_matches"][0]["spu_code"] == "SPU-D31-NAVY1"
        assert d_a["image_search_result"]["within_sla"] is True

        # Seamless click-through to GET_SPU_CARD
        r_card = await ac.post(
            "/api/v1/cs/assistant-and-qc-loop",
            json={"action": "GET_SPU_CARD", "spu_code": d_a["top_matches"][0]["spu_code"]},
            headers=cs_hdr,
        )
        assert r_card.status_code == 200
        assert r_card.json()["data"]["spu_param_card"]["spu_code"] == "SPU-D31-NAVY1"

        # 4) Unrelated foreign neon noise image -> low_confidence_warning=True + manual_guidance_tip
        rng = random.Random(20261226)
        noise = Image.new("RGB", (96, 96))
        npx = noise.load()
        assert npx is not None
        for y in range(96):
            for x in range(96):
                npx[x, y] = (245, 10, 240) if rng.random() < 0.5 else (10, 240, 235)
        r_low = await ac.post(
            "/api/v1/cs/image-search",
            files={"file": ("foreign_noise.png", _png_bytes(noise), "image/png")},
            headers=cs_hdr,
        )
        assert r_low.status_code == 200
        d_low = r_low.json()["data"]
        assert d_low["low_confidence_warning"] is True
        assert "未找到高置信度" in d_low["manual_guidance_tip"]
        assert d_low["top_matches"][0]["is_low_confidence"] is True

        # 5) Corrupt upload -> degrades cleanly to manual guidance (HTTP 200, zero 500!)
        r_bad = await ac.post(
            "/api/v1/cs/image-search",
            files={"file": ("corrupt.png", b"corrupt-non-png-bytes", "image/png")},
            headers=cs_hdr,
        )
        assert r_bad.status_code == 200
        d_bad = r_bad.json()["data"]
        assert d_bad["degraded_to_manual"] is True
        assert d_bad["low_confidence_warning"] is True
        assert len(d_bad["manual_guidance_tip"]) > 10

        # 6) Oversized (>10MB) upload bounded at read(MAX_QUERY_IMAGE_BYTES + 1) -> 422 / 40001
        r_big = await ac.post(
            "/api/v1/cs/image-search",
            files={"file": ("huge.png", b"\x89PNG" + b"0" * MAX_QUERY_IMAGE_BYTES, "image/png")},
            headers=cs_hdr,
        )
        assert r_big.status_code == 422
        assert r_big.json()["code"] == 40001

        # Audit log recorded VISUAL_VECTORS_INDEXED
        audits = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(
                    GovAuditLog.action_code == "VISUAL_VECTORS_INDEXED",
                    GovAuditLog.entity_id == "SPU-D31-CAMEL",
                )
            )
        ).scalars().all()
        assert len(audits) >= 2


@pytest.mark.integration
@pytest.mark.asyncio
async def test_dev031_complete_package_hook_dispatches_vector_indexing_and_timeout_fallback(
    rolled_back_session: AsyncSession,
    clean_redis_dev031: None,
) -> None:
    """Verify COMPLETE package dispatches async vector indexing & 10s timeout degrades cleanly."""
    asset_spec = _make_user("as31", "素材专员小鱼", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_ASSET_SPEC])
    rolled_back_session.add(asset_spec)
    await rolled_back_session.flush()

    spu = ProdSpuMaster(
        spu_code=f"SPU-D31-HK{uuid.uuid4().hex[:4].upper()}",
        spu_name="五槽位齐套自动建索连衣裙",
        standard_title="2026秋冬连衣裙标准款",
        category_path="女装/连衣裙",
        skin_contact_type="DIRECT_SKIN",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 81004-2022",
        safety_category="B",
        master_status="VALIDATED_ACTIVE",
        created_by=asset_spec.id,
        updated_by=asset_spec.id,
    )
    rolled_back_session.add(spu)
    await rolled_back_session.flush()

    rolled_back_session.add(
        ProdSkuMaster(
            spu_id=spu.id,
            spu_code=spu.spu_code,
            skc_color_code=f"{spu.spu_code}-BLK",
            sku_code=f"{spu.spu_code}-BLK-M",
            color_name="经典黑",
            size_code="M",
            tag_orig_price=Decimal("499.00"),
            daily_sell_price=Decimal("399.00"),
            promo_floor_price=Decimal("320.00"),
            created_by=asset_spec.id,
            updated_by=asset_spec.id,
        )
    )
    await rolled_back_session.flush()

    dispatched: list[tuple[str, int, int]] = []

    def _capture_dispatch(spu_code: str, pkg_id: int, actor_id: int) -> str:
        dispatched.append((spu_code, pkg_id, actor_id))
        return "celery-vec-task-001"

    res = await collect_visual_packages(
        rolled_back_session,
        build_user_context(asset_spec),
        VisualPackageCollectRequest(
            items=[
                VisualPackageItemInput(
                    spu_code=spu.spu_code,
                    main_1x1_assets=[VisualAssetMeta(url="https://cdn.example.com/1x1.jpg", width=800, height=800)],
                    main_3x4_assets=[VisualAssetMeta(url="https://cdn.example.com/3x4.jpg", width=750, height=1000)],
                    white_bg_assets={
                        "800x800": VisualAssetMeta(url="https://cdn.example.com/wb.jpg", width=800, height=800)
                    },
                    skc_color_imgs={f"{spu.spu_code}-BLK": VisualAssetMeta(url="https://cdn.example.com/blk.jpg")},
                    detail_slices=[VisualAssetMeta(url="https://cdn.example.com/d1.jpg", is_size_chart=True)],
                )
            ]
        ),
        vector_index_dispatcher=_capture_dispatch,
    )
    assert res.complete_count == 1
    assert len(dispatched) == 1
    assert dispatched[0][0] == spu.spu_code

    # Regression (#329-1): external-URL-only API-017 package returns SKIPPED cleanly
    skip_res = await index_visual_package_vectors_async(
        spu_code=spu.spu_code,
        package_id=dispatched[0][1],
        actor_user_id=asset_spec.id,
        session=rolled_back_session,
    )
    assert skip_res["status"] == "SKIPPED"
    assert skip_res["spu_code"] == spu.spu_code
    assert "暂无可提取" in skip_res["reason"]

    # 10s TimeoutError in search degrades gracefully
    async def _timeout_extract(_raw: bytes) -> QueryEmbeddingResult:
        raise TimeoutError("simulated timeout")

    to_res = await search_similar_styles_by_image(
        rolled_back_session,
        image_bytes=b"12345678",
        extract_callable=_timeout_extract,
    )
    assert to_res.degraded_to_manual is True
    assert to_res.low_confidence_warning is True
    assert "超时" in to_res.degraded_reason
