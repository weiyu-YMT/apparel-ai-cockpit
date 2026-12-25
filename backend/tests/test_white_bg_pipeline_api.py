"""Live PG16 + Redis + MinIO E2E tests for DEV-030 (API-018 RUN_WHITE_BG 80/20 pipeline).

Covers:
1. Regular craft 4-step locked-texture pipeline on live MinIO `raw-vault` -> `biz-assets`:
   - Real SHA-256 WORM archive, `RUN_WHITE_BG` generates aligned master + 4 standard platform crops
     (`tmall_white_bg_800`, `square_1_1_800`, `portrait_3_4_900x1200`, `douyin_card_800`).
   - Verified `bg_corner_rgb == [255, 255, 255]`, `bg_pure_white_ok is True`, `ΔE <= 2.50`,
     `SSIM >= 0.9800`.
   - Read-only `GET /packages/{spu_code}/white-bg-preview/{crop_key}` returns PNG with `nosniff`.
   - Idempotent replay (`X-Idempotent-Replayed: true`), optimistic lock (`409 / 40901`),
     zero `RULE-036` cost leakage.
   - Seamless 1-click chained `API-019` (`AUDIT_IMAGE`, `PASS`) comparing `raw-vault` against
     generated `aligned_master` -> `APPROVED`!
2. 20% Non-regular craft DB routing + Batch Run + Manual Designer Queue:
   - `HOLLOW_LACE` / `SHEER_MESH` / `SEQUIN_REFLECT` 100% routed to `MANUAL_DESIGNER` with ZERO
     auto-cutout output (even if caller passes `craft_tags=["REGULAR"]`).
   - Missing raw SPU blocked with `42213` inside `POST /white-bg/batch-run` without aborting batch.
   - `GET /white-bg/manual-queue` exposes 80/20 telemetry counts and craft-tag filtering.
3. Quantitative SSIM `< 0.9800` circuit breaker, 10s timeout degradation, and async Celery dispatch.
"""

from __future__ import annotations

import contextlib
import io
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.color_fidelity_engine import ColorFidelityMeasurement
from app.ai_engine.white_bg_pipeline import WhiteBgPipelineOutput
from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.desensitize import COST_SENSITIVE_KEYS
from app.core.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER
from app.core.redis_client import close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.core.storage import get_storage
from app.main import create_app
from app.models.governance import CfgCheckRuleDict, GovAuditLog, SysUser
from app.models.product import ProdSpuMaster
from app.models.visual import VisAssetPackage
from app.rules.rule_loader import RuleLoader
from app.schemas.visual_listing import WhiteBgPipelineRequest
from app.services.visual_fidelity_service import execute_white_bg_pipeline


@pytest.fixture
async def clean_redis_and_biz_assets() -> AsyncIterator[list[str]]:
    """Clean DEV-030 Redis idempotency keys & any uploaded MinIO `biz-assets` test objects."""
    await close_redis()
    uploaded_biz_keys: list[str] = []
    try:
        yield uploaded_biz_keys
    finally:
        storage = get_storage()
        for key in uploaded_biz_keys:
            with contextlib.suppress(Exception):
                await storage.delete_biz_asset(key)
        client = get_redis()
        keys: list[str] = []
        for pattern in ("idem:API-018*", "idem:API-019*", "cfg:rules:*"):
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


def _make_studio_png(
    size: tuple[int, int] = (140, 180),
    base_rgb: tuple[int, int, int] = (158, 114, 82),
    bg_rgb: tuple[int, int, int] = (220, 216, 210),
) -> bytes:
    w, h = size
    img = Image.new("RGB", (w, h), bg_rgb)
    px = img.load()
    assert px is not None
    r0, g0, b0 = base_rgb
    for y in range(h // 6, h - h // 6):
        for x in range(w // 5, w - w // 5):
            weave = 20 if ((x * 2 + y) % 4 < 2) else -18
            px[x, y] = (
                max(0, min(240, r0 + weave)),
                max(0, min(240, g0 + weave)),
                max(0, min(240, b0 + weave)),
            )
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def _seed_spu(
    session: AsyncSession,
    spu_code: str,
    actor_id: int,
    *,
    craft_tag: str = "REGULAR",
    spu_name: str = "2026高支真丝衬衫",
) -> ProdSpuMaster:
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name=spu_name,
        standard_title=f"{spu_name}标准上新标题",
        category_path="女装/衬衫",
        skin_contact_type="DIRECT_SKIN",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 81004-2022",
        safety_category="B",
        craft_complexity_tag=craft_tag,
        master_status="VALIDATED_ACTIVE",
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(spu)
    await session.flush()
    return spu


def _collect_biz_keys(wb_urls: dict[str, Any], sink: list[str]) -> None:
    for entry in wb_urls.values():
        if isinstance(entry, dict) and isinstance(entry.get("key"), str):
            sink.append(entry["key"])


# =====================================================================
# 1. Regular Craft 4-Step Pipeline + 4 Crops + Preview + Chained API-019 PASS
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_dev030_regular_craft_4step_pipeline_minio_crops_preview_and_api019_pass(
    rolled_back_session: AsyncSession,
    clean_redis_and_biz_assets: list[str],
) -> None:
    """E2E: Regular craft RUN_WHITE_BG -> RGB(255,255,255), SSIM>=0.98, 4 crops, preview & API-019."""
    designer = _make_user("des30", "视觉设计师周周", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add(designer)
    await rolled_back_session.flush()

    # Deterministic SPU code for tiny content-addressed WORM raw-vault probe (zero bucket sprawl)
    spu = await _seed_spu(rolled_back_session, "SPU-D30-REG01", designer.id, craft_tag="REGULAR")
    app = _app_with_session(rolled_back_session)
    hdr = {"Authorization": f"Bearer {_tok(designer)}"}
    raw_png = _make_studio_png()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1) Archive studio raw photo into MinIO WORM raw-vault
        r_arch = await ac.post(
            "/api/v1/visual/white-bg/archive-raw",
            files={"file": ("studio_d30.png", raw_png, "image/png")},
            data={"spu_code": spu.spu_code},
            headers=hdr,
        )
        assert r_arch.status_code == 200, r_arch.text
        d_arch = r_arch.json()["data"]
        assert d_arch["pipeline_status"] == "ARCHIVED"
        assert d_arch["craft_complexity_tag"] == "REGULAR"
        ver = d_arch["version"]
        pkg_id = d_arch["package_id"]

        # 2) Run 4-step deterministic locked-texture AI white-bg pipeline with Idempotency-Key
        idem_key = f"dev030-wb-{uuid.uuid4().hex[:12]}"
        r_wb = await ac.post(
            "/api/v1/visual/white-bg/pipeline",
            json={
                "action": "RUN_WHITE_BG",
                "spu_code": spu.spu_code,
                "craft_tags": ["REGULAR"],
                "exposure_ev": "0.10",
                "version": ver,
            },
            headers={**hdr, IDEMPOTENCY_HEADER: idem_key},
        )
        assert r_wb.status_code == 200, r_wb.text
        d_wb = r_wb.json()["data"]
        _collect_biz_keys(d_wb["output_white_bg_urls"], clean_redis_and_biz_assets)

        assert d_wb["pipeline_status"] == "COMPLETED"
        assert d_wb["route_mode"] == "AI_BATCH"
        assert d_wb["white_bg_route_mode"] == "AI_BATCH"
        assert d_wb["craft_complexity_tag"] == "REGULAR"
        assert d_wb["bg_corner_rgb"] == [255, 255, 255]
        assert d_wb["bg_pure_white_ok"] is True
        assert d_wb["ssim_circuit_broken"] is False
        assert d_wb["degraded_to_manual"] is False
        assert Decimal(d_wb["color_delta_e"]) <= Decimal("2.50")
        assert Decimal(d_wb["texture_ssim"]) >= Decimal("0.9800")
        assert d_wb["aligned_master_preview_path"] == (
            f"/api/v1/visual/packages/{spu.spu_code}/white-bg-preview/aligned_master"
        )
        assert len(d_wb["generated_crops"]) == 4
        crop_keys = {c["crop_key"] for c in d_wb["generated_crops"]}
        assert crop_keys == {
            "tmall_white_bg_800",
            "square_1_1_800",
            "portrait_3_4_900x1200",
            "douyin_card_800",
        }
        for k in COST_SENSITIVE_KEYS:
            assert k not in d_wb
        ver = d_wb["version"]

        # 3) Idempotent replay
        r_rep = await ac.post(
            "/api/v1/visual/white-bg/pipeline",
            json={
                "action": "RUN_WHITE_BG",
                "spu_code": spu.spu_code,
                "craft_tags": ["REGULAR"],
                "exposure_ev": "0.10",
                "version": ver - 1,
            },
            headers={**hdr, IDEMPOTENCY_HEADER: idem_key},
        )
        assert r_rep.status_code == 200
        assert r_rep.headers.get(REPLAY_HEADER) == "true"

        # 4) Stale version optimistic lock -> 409 / 40901
        r_409 = await ac.post(
            "/api/v1/visual/white-bg/pipeline",
            json={"action": "RUN_WHITE_BG", "spu_code": spu.spu_code, "version": ver - 1},
            headers=hdr,
        )
        assert r_409.status_code == 409
        assert r_409.json()["code"] == 40901

        # 5) Invalid crop_key -> 422 / 40001 (ErrorCode.INVALID_PARAM_OR_ENUM)
        r_bad_crop = await ac.post(
            "/api/v1/visual/white-bg/pipeline",
            json={
                "action": "RUN_WHITE_BG",
                "spu_code": spu.spu_code,
                "crop_keys": ["invalid_crop_999"],
                "version": ver,
            },
            headers=hdr,
        )
        assert r_bad_crop.status_code == 422
        assert r_bad_crop.json()["code"] == 40001

        # 6) Read-only preview proxy for aligned_master & portrait_3_4_900x1200
        r_pm = await ac.get(d_wb["aligned_master_preview_path"], headers=hdr)
        assert r_pm.status_code == 200
        assert r_pm.headers.get("x-content-type-options") == "nosniff"
        with Image.open(io.BytesIO(r_pm.content)) as im_m:
            assert im_m.size == (140, 180)
            assert im_m.getpixel((0, 0)) == (255, 255, 255)

        r_p34 = await ac.get(
            f"/api/v1/visual/packages/{spu.spu_code}/white-bg-preview/portrait_3_4_900x1200",
            headers=hdr,
        )
        assert r_p34.status_code == 200
        with Image.open(io.BytesIO(r_p34.content)) as im_34:
            assert im_34.size == (900, 1200)
            assert im_34.getpixel((0, 0)) == (255, 255, 255)
            assert im_34.getpixel((899, 1199)) == (255, 255, 255)

        # Missing crop key -> 404
        r_miss_crop = await ac.get(
            f"/api/v1/visual/packages/{spu.spu_code}/white-bg-preview/no_such_crop",
            headers=hdr,
        )
        assert r_miss_crop.status_code == 404

        # 7) Seamless 1-click chained API-019 AUDIT_IMAGE PASS using stored raw-vault + aligned_master
        r_aud = await ac.post(
            "/api/v1/visual/white-bg/audit-and-benchmark",
            json={
                "mode": "AUDIT_IMAGE",
                "package_id": pkg_id,
                "audit_decision": "PASS",
                "audit_comment": "AI锁纹理纯白底复核通过",
                "version": ver,
            },
            headers=hdr,
        )
        assert r_aud.status_code == 200, r_aud.text
        d_aud = r_aud.json()["data"]
        assert d_aud["color_audit_status"] == "APPROVED"
        assert d_aud["fast_pass_locked"] is False
        assert Decimal(d_aud["delta_e_measured"]) <= Decimal("2.50")
        assert Decimal(d_aud["texture_ssim_score"]) >= Decimal("0.9800")

        # 8) GET /packages includes craft_complexity_tag & aligned_master_preview_path
        r_list = await ac.get(f"/api/v1/visual/packages?keyword={spu.spu_code}", headers=hdr)
        assert r_list.status_code == 200
        recs = r_list.json()["data"]["records"]
        assert len(recs) == 1
        assert recs[0]["craft_complexity_tag"] == "REGULAR"
        assert recs[0]["bg_pure_white_ok"] is True
        assert recs[0]["aligned_master_preview_path"] is not None


# =====================================================================
# 2. 20% Non-Regular DB Craft Routing + Batch Run + Manual Designer Queue
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_dev030_non_regular_db_craft_routing_batch_run_and_manual_queue(
    rolled_back_session: AsyncSession,
    clean_redis_and_biz_assets: list[str],
) -> None:
    """E2E: 80/20 craft routing across 5 SPUs (1 regular, 3 non-regular DB tags, 1 missing raw 42213)."""
    designer = _make_user("des30b", "视觉设计师米米", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add(designer)
    await rolled_back_session.flush()

    spu_reg = await _seed_spu(rolled_back_session, "SPU-D30-BREG1", designer.id, craft_tag="REGULAR")
    spu_lace = await _seed_spu(
        rolled_back_session, "SPU-D30-BLACE", designer.id, craft_tag="HOLLOW_LACE", spu_name="法式镂空蕾丝裙"
    )
    spu_sheer = await _seed_spu(
        rolled_back_session, "SPU-D30-BSHEER", designer.id, craft_tag="SHEER_MESH", spu_name="轻纱透视防晒衫"
    )
    spu_seq = await _seed_spu(
        rolled_back_session, "SPU-D30-BSEQ1", designer.id, craft_tag="SEQUIN_REFLECT", spu_name="重工亮片晚礼服"
    )
    spu_noraw = await _seed_spu(
        rolled_back_session, f"SPU-D30-NR{uuid.uuid4().hex[:4].upper()}", designer.id, craft_tag="REGULAR"
    )

    app = _app_with_session(rolled_back_session)
    hdr = {"Authorization": f"Bearer {_tok(designer)}"}
    raw_png = _make_studio_png((96, 120))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Archive raw photos for the first 4 SPUs
        for s in (spu_reg, spu_lace, spu_sheer, spu_seq):
            ra = await ac.post(
                "/api/v1/visual/white-bg/archive-raw",
                files={"file": (f"{s.spu_code}.png", raw_png, "image/png")},
                data={"spu_code": s.spu_code},
                headers=hdr,
            )
            assert ra.status_code == 200, ra.text

        # Execute batch-run across all 5 SPUs (even forcing craft_tags=['REGULAR'] on SHEER_MESH!)
        r_batch = await ac.post(
            "/api/v1/visual/white-bg/batch-run",
            json={
                "spu_codes": [
                    spu_reg.spu_code,
                    spu_lace.spu_code,
                    spu_sheer.spu_code,
                    spu_seq.spu_code,
                    spu_noraw.spu_code,
                ],
                "craft_tag_overrides": {spu_sheer.spu_code: ["REGULAR"]},
                "crop_keys": ["tmall_white_bg_800", "portrait_3_4_900x1200"],
            },
            headers=hdr,
        )
        assert r_batch.status_code == 200, r_batch.text
        d_b = r_batch.json()["data"]
        assert d_b["total_count"] == 5
        assert d_b["ai_completed_count"] == 1
        assert d_b["routed_manual_count"] == 3
        assert d_b["blocked_count"] == 1

        by_code = {item["spu_code"]: item for item in d_b["results"]}
        assert by_code[spu_reg.spu_code]["ok"] is True
        assert by_code[spu_reg.spu_code]["pipeline_status"] == "COMPLETED"
        assert by_code[spu_reg.spu_code]["generated_crop_count"] == 2
        assert by_code[spu_reg.spu_code]["bg_pure_white_ok"] is True

        for non_reg_code, exp_tag in (
            (spu_lace.spu_code, "HOLLOW_LACE"),
            (spu_sheer.spu_code, "SHEER_MESH"),
            (spu_seq.spu_code, "SEQUIN_REFLECT"),
        ):
            it = by_code[non_reg_code]
            assert it["ok"] is True
            assert it["pipeline_status"] == "ROUTED_MANUAL"
            assert it["route_mode"] == "MANUAL_QUEUE"
            assert it["white_bg_route_mode"] == "MANUAL_DESIGNER"
            assert it["craft_complexity_tag"] == exp_tag
            assert it["generated_crop_count"] == 0

        assert by_code[spu_noraw.spu_code]["ok"] is False
        assert by_code[spu_noraw.spu_code]["error_code"] == 42213

        # Collect uploaded biz-assets keys for cleanup via detail endpoint
        r_det = await ac.get(f"/api/v1/visual/packages/{spu_reg.spu_code}", headers=hdr)
        assert r_det.status_code == 200
        _collect_biz_keys(r_det.json()["data"]["white_bg_urls_json"], clean_redis_and_biz_assets)

        # Query manual designer queue & filter by craft_tag=SHEER (maps to SHEER_MESH)
        r_mq = await ac.get("/api/v1/visual/white-bg/manual-queue", headers=hdr)
        assert r_mq.status_code == 200
        d_mq = r_mq.json()["data"]
        assert d_mq["manual_designer_count"] >= 3
        assert d_mq["ai_batch_count"] >= 1
        mq_codes = {rec["spu_code"] for rec in d_mq["records"]}
        assert {spu_lace.spu_code, spu_sheer.spu_code, spu_seq.spu_code}.issubset(mq_codes)
        assert spu_reg.spu_code not in mq_codes

        r_mq_sheer = await ac.get(
            "/api/v1/visual/white-bg/manual-queue?craft_tag=SHEER",
            headers=hdr,
        )
        assert r_mq_sheer.status_code == 200
        sheer_recs = r_mq_sheer.json()["data"]["records"]
        assert any(r["spu_code"] == spu_sheer.spu_code for r in sheer_recs)
        assert all(r["craft_complexity_tag"] == "SHEER_MESH" for r in sheer_recs)

        # Regression (#316-1): External non-S3 white-bg URL (API-017 legacy) must NOT produce a broken preview path
        spu_ext = await _seed_spu(
            rolled_back_session,
            f"SPU-D30-EXT{uuid.uuid4().hex[:4].upper()}",
            designer.id,
            craft_tag="REGULAR",
            spu_name="外链白底图兼容款",
        )
        rolled_back_session.add(
            VisAssetPackage(
                spu_id=spu_ext.id,
                spu_code=spu_ext.spu_code,
                package_version=1,
                is_current=True,
                white_bg_urls_json={"800x800": {"url": "https://cdn.example.com/legacy-wb.png"}},
                created_by=designer.id,
                updated_by=designer.id,
            )
        )
        await rolled_back_session.flush()
        r_ext_list = await ac.get(f"/api/v1/visual/packages?keyword={spu_ext.spu_code}", headers=hdr)
        assert r_ext_list.status_code == 200
        assert r_ext_list.json()["data"]["records"][0]["aligned_master_preview_path"] is None
        r_ext_det = await ac.get(f"/api/v1/visual/packages/{spu_ext.spu_code}", headers=hdr)
        assert r_ext_det.status_code == 200
        assert r_ext_det.json()["data"]["aligned_master_preview_path"] is None

        # Regression (#316-2): manual queue reads dynamic CHK-032 thresholds from DB
        chk032 = (
            await rolled_back_session.execute(
                select(CfgCheckRuleDict).where(CfgCheckRuleDict.rule_code == "CHK-032")
            )
        ).scalar_one()
        updated_cfg = dict(chk032.threshold_params_json or {})
        updated_cfg["max_delta_e"] = "1.80"
        updated_cfg["min_texture_ssim"] = "0.9920"
        chk032.threshold_params_json = updated_cfg
        await rolled_back_session.flush()
        await RuleLoader.invalidate_cache()

        r_mq_dyn = await ac.get(
            f"/api/v1/visual/white-bg/manual-queue?keyword={spu_lace.spu_code}",
            headers=hdr,
        )
        assert r_mq_dyn.status_code == 200
        dyn_rec = r_mq_dyn.json()["data"]["records"][0]
        assert dyn_rec["max_delta_e"] == "1.80"
        assert dyn_rec["min_texture_ssim"] == "0.9920"

        r_pkg_dyn = await ac.get(
            f"/api/v1/visual/packages?keyword={spu_lace.spu_code}",
            headers=hdr,
        )
        assert r_pkg_dyn.status_code == 200
        pkg_dyn = r_pkg_dyn.json()["data"]["records"][0]
        assert pkg_dyn["max_delta_e"] == "1.80"
        assert pkg_dyn["min_texture_ssim"] == "0.9920"


# =====================================================================
# 3. SSIM < 0.9800 Circuit Breaker, Timeout Degradation & Async Dispatch
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_dev030_ssim_circuit_breaker_timeout_and_async_dispatch(
    rolled_back_session: AsyncSession,
    clean_redis_and_biz_assets: list[str],
) -> None:
    """Verify SSIM<0.9800 auto-circuit-break to MANUAL_DESIGNER, 10s timeout & async_mode dispatch."""
    designer = _make_user("des30c", "资深设计师阿杰", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add(designer)
    await rolled_back_session.flush()

    spu = await _seed_spu(rolled_back_session, "SPU-D30-CB01", designer.id, craft_tag="REGULAR")
    app = _app_with_session(rolled_back_session)
    hdr = {"Authorization": f"Bearer {_tok(designer)}"}
    raw_png = _make_studio_png((80, 100))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        ra = await ac.post(
            "/api/v1/visual/white-bg/archive-raw",
            files={"file": ("cb_raw.png", raw_png, "image/png")},
            data={"spu_code": spu.spu_code},
            headers=hdr,
        )
        assert ra.status_code == 200
        ver = ra.json()["data"]["version"]

    user_ctx = build_user_context(designer)

    # 1) Simulated SSIM < 0.9800 -> circuit-break to MANUAL_DESIGNER & zero crops published
    async def _low_ssim_measure(_raw: bytes, _cand: bytes) -> ColorFidelityMeasurement:
        return ColorFidelityMeasurement(
            measured_delta_e=Decimal("1.10"),
            texture_ssim_score=Decimal("0.9125"),
            sampled_grid_cells=9,
        )

    res_cb = await execute_white_bg_pipeline(
        rolled_back_session,
        user_ctx,
        WhiteBgPipelineRequest(action="RUN_WHITE_BG", spu_code=spu.spu_code, version=ver),
        measure_callable=_low_ssim_measure,
    )
    assert res_cb.pipeline_status == "DEGRADED_MANUAL"
    assert res_cb.route_mode == "MANUAL_QUEUE"
    assert res_cb.white_bg_route_mode == "MANUAL_DESIGNER"
    assert res_cb.ssim_circuit_broken is True
    assert res_cb.degraded_to_manual is True
    assert res_cb.texture_ssim == "0.9125"
    assert res_cb.generated_crops == []
    assert res_cb.output_white_bg_urls == {}
    ver = res_cb.version

    # Confirm it appears when filtering manual queue by only_circuit_broken=true
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r_cb_q = await ac.get(
            "/api/v1/visual/white-bg/manual-queue?only_circuit_broken=true",
            headers=hdr,
        )
        assert r_cb_q.status_code == 200
        d_cb_q = r_cb_q.json()["data"]
        assert d_cb_q["ssim_circuit_broken_count"] >= 1
        assert any(
            r["spu_code"] == spu.spu_code and r["ssim_circuit_broken"] is True
            for r in d_cb_q["records"]
        )

    # 2) Simulated 10s TimeoutError -> degrades cleanly to MANUAL_DESIGNER
    async def _timeout_pipeline(
        _raw: bytes,
        _ev: Decimal,
        _keys: tuple[str, ...],
    ) -> WhiteBgPipelineOutput:
        raise TimeoutError("simulated timeout")

    res_to = await execute_white_bg_pipeline(
        rolled_back_session,
        user_ctx,
        WhiteBgPipelineRequest(action="RUN_WHITE_BG", spu_code=spu.spu_code, version=ver),
        pipeline_callable=_timeout_pipeline,
    )
    assert res_to.pipeline_status == "DEGRADED_MANUAL"
    assert res_to.white_bg_route_mode == "MANUAL_DESIGNER"
    assert res_to.degraded_to_manual is True
    assert len(res_to.manual_checklist) >= 3
    ver = res_to.version

    # 3) Async Celery dispatch mode (`async_mode=True`) via injectable dispatcher
    captured_kwargs: list[dict[str, Any]] = []

    def _fake_dispatcher(kwargs: dict[str, Any]) -> str:
        captured_kwargs.append(kwargs)
        return "celery-task-dev030-001"

    res_async = await execute_white_bg_pipeline(
        rolled_back_session,
        user_ctx,
        WhiteBgPipelineRequest(
            action="RUN_WHITE_BG",
            spu_code=spu.spu_code,
            exposure_ev=Decimal("0.15"),
            async_mode=True,
            version=ver,
        ),
        async_dispatcher=_fake_dispatcher,
    )
    assert res_async.pipeline_status == "QUEUED_ASYNC"
    assert res_async.async_task_id == "celery-task-dev030-001"
    assert len(captured_kwargs) == 1
    assert captured_kwargs[0]["spu_code"] == spu.spu_code
    assert captured_kwargs[0]["exposure_ev"] == "0.15"

    # Verify audit trail recorded all 3 transitions in gov_audit_log
    audits = (
        await rolled_back_session.execute(
            select(GovAuditLog).where(GovAuditLog.entity_id == spu.spu_code)
        )
    ).scalars().all()
    action_codes = {a.action_code for a in audits}
    assert {
        "RAW_PHOTO_ARCHIVED_WORM",
        "WHITE_BG_SSIM_CIRCUIT_BROKEN",
        "WHITE_BG_PIPELINE_DEGRADED",
        "WHITE_BG_PIPELINE_QUEUED",
    }.issubset(action_codes)
