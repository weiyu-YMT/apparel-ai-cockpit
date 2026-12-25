"""Live PG16 + Redis + MinIO E2E tests for DEV-026 (API-018/019/025 BANNER_LINK & JOB-003).

Covers:
1. TC-019 / REQ-021 / REQ-023 (API-018 + API-019 + Live MinIO `raw-vault` WORM):
   - SPU without archived raw photo -> `RUN_WHITE_BG` & `AUDIT_IMAGE` both hard-blocked with `422 / 42213`.
   - Real multipart `POST /api/v1/visual/white-bg/archive-raw` computes exact SHA-256, writes WORM
     object into live MinIO `raw-vault` via `raw_vault_writer`, persists `raw_sha256_hash`, serves
     read-only `/packages/{spu_code}/raw-preview`, and handles duplicate archival idempotently.
   - Irregular craft tag (`HOLLOW_LACE`) -> `route_mode='MANUAL_QUEUE'` (`white_bg_route_mode='MANUAL_DESIGNER'`).
   - `SET_BENCHMARK` persists lighting parameters with `40901` optimistic lock.
   - Real pixel multipart `POST /white-bg/{pkg_id}/measure-upload`:
     * Identical garment PNG -> `ΔE=0.00, SSIM=1.0000`, `fast_pass_locked=False`, `PASS` -> `APPROVED`.
     * Color-shifted PNG (`ΔE > 2.50`) -> `fast_pass_locked=True`, `PASS` blocked with `422 / 42214`,
       `REJECT_RED_ALERT` creates **`CHK-032` HIGH red alert ticket** in PG16 + `gov_audit_log`!
   - `RULE-036` zero cost leakage verified across all visual responses.
2. TC-021 / REQ-026 / JOB-003 (`API-025 BANNER_LINK` & `/api/v1/risk/banners`):
   - Register banners via `POST /api/v1/risk/banners` & list via `GET /api/v1/risk/banners`.
   - Live probe simulation via `run_banner_deadlink_patrol_job` (`JOB-003` with Redis lock `lock:job:banner_patrol`):
     * HTTP 404 dead link -> `patrol_result='DEAD_LINK'` + `CHK-017` yellow ticket.
     * HTTP 200 wrong SPU body -> `patrol_result='TARGET_MISMATCH'` + `CHK-017` yellow ticket.
     * HTTP 403 / CAPTCHA anti-bot -> degrades cleanly to `degraded_to_manual=True` &
       `manual_banner_checklist` (`《视觉装修岗每日巡店打卡单》`) with zero crash & zero false dead-link!
"""

from __future__ import annotations

import hashlib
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

from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.desensitize import COST_SENSITIVE_KEYS
from app.core.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.product import ProdSpuMaster
from app.models.visual import VisShopBannerPatrol
from app.services.banner_patrol_service import BannerHttpProbeResult
from app.tasks.risk_patrol_tasks import BANNER_PATROL_LOCK_NAME, run_banner_deadlink_patrol_job


@pytest.fixture
async def clean_redis_dev026() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys = [RedisKeys.job_lock_key(BANNER_PATROL_LOCK_NAME)]
    for pattern in ("idem:API-018*", "idem:API-019*", "idem:API-025*", "patrol:full_scan_cd:*", "cfg:rules:*"):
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


def _make_garment_png(base_rgb: tuple[int, int, int], bg_rgb: tuple[int, int, int]) -> bytes:
    img = Image.new("RGB", (64, 64), bg_rgb)
    px = img.load()
    assert px is not None
    r0, g0, b0 = base_rgb
    for y in range(10, 54):
        for x in range(12, 52):
            delta = 18 if ((x + y) % 4 < 2) else -18
            px[x, y] = (
                max(0, min(240, r0 + delta)),
                max(0, min(240, g0 + delta)),
                max(0, min(240, b0 + delta)),
            )
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def _seed_active_spu(session: AsyncSession, spu_code: str, actor_id: int) -> ProdSpuMaster:
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name="高定蕾丝真丝连衣裙",
        standard_title="2026春夏桑蚕丝蕾丝连衣裙",
        category_path="女装/连衣裙",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
        exec_standard="FZ/T 81004-2022",
        safety_category="B",
        master_status="VALIDATED_ACTIVE",
        created_by=actor_id,
        updated_by=actor_id,
    )
    session.add(spu)
    await session.flush()
    return spu


# =====================================================================
# 1. TC-019: Raw WORM Vault Archive (42213), Craft Routing & CIELAB/SSIM CHK-032
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_tc019_raw_worm_vault_42213_craft_routing_and_cielab_chk032(
    rolled_back_session: AsyncSession,
    clean_redis_dev026: None,
) -> None:
    """TC-019 E2E: 42213 gate, live MinIO WORM archive, craft routing, real ΔE>2.5 -> 42214 & CHK-032."""
    designer = _make_user("des26", "资深设计师林林", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    cs_spec = _make_user("cs26", "客服专员", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    rolled_back_session.add_all([designer, cs_spec])
    await rolled_back_session.flush()

    spu_no_raw = await _seed_active_spu(
        rolled_back_session, f"SPU-NORAW-{uuid.uuid4().hex[:4].upper()}", designer.id
    )
    # Deterministic SPU code for tiny content-addressed WORM raw-vault probe (avoids bucket sprawl)
    spu_main = await _seed_active_spu(rolled_back_session, "SPU-D26-WORM01", designer.id)

    app = _app_with_session(rolled_back_session)
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}
    cs_hdr = {"Authorization": f"Bearer {_tok(cs_spec)}"}

    raw_png = _make_garment_png(base_rgb=(176, 132, 92), bg_rgb=(226, 224, 220))
    good_wb_png = _make_garment_png(base_rgb=(176, 132, 92), bg_rgb=(255, 255, 255))
    shifted_wb_png = _make_garment_png(base_rgb=(210, 102, 68), bg_rgb=(255, 255, 255))
    expected_sha = hashlib.sha256(raw_png).hexdigest()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Unauthorized CS role blocked -> 403 / 40301
        r_cs = await ac.post(
            "/api/v1/visual/white-bg/pipeline",
            json={"action": "RUN_WHITE_BG", "spu_code": spu_no_raw.spu_code},
            headers=cs_hdr,
        )
        assert r_cs.status_code == 403
        assert r_cs.json()["code"] == 40301

        # 1) TC-019 Style A: Without archived raw photo -> BOTH RUN_WHITE_BG and AUDIT_IMAGE return 422 / 42213!
        r_42213_wb = await ac.post(
            "/api/v1/visual/white-bg/pipeline",
            json={"action": "RUN_WHITE_BG", "spu_code": spu_no_raw.spu_code, "craft_tags": ["REGULAR"]},
            headers=des_hdr,
        )
        assert r_42213_wb.status_code == 422
        assert r_42213_wb.json()["code"] == 42213

        r_42213_aud = await ac.post(
            "/api/v1/visual/white-bg/audit-and-benchmark",
            json={"mode": "AUDIT_IMAGE", "spu_code": spu_no_raw.spu_code},
            headers=des_hdr,
        )
        assert r_42213_aud.status_code == 422
        assert r_42213_aud.json()["code"] == 42213

        # 2) Real multipart WORM archive into live MinIO `raw-vault`
        idem_raw = f"dev026-raw-{uuid.uuid4().hex[:12]}"
        r_arch = await ac.post(
            "/api/v1/visual/white-bg/archive-raw",
            files={"file": ("studio_raw.png", raw_png, "image/png")},
            data={"spu_code": spu_main.spu_code},
            headers={**des_hdr, IDEMPOTENCY_HEADER: idem_raw},
        )
        assert r_arch.status_code == 200, r_arch.text
        d_arch = r_arch.json()["data"]
        assert d_arch["raw_sha256"] == expected_sha
        assert d_arch["raw_vault_url"].startswith("s3://raw-vault/raw/SPU-D26-WORM01/")
        pkg_id = d_arch["package_id"]
        ver = d_arch["version"]
        for k in COST_SENSITIVE_KEYS:
            assert k not in d_arch

        # Idempotent replay returns same SHA-256 without error
        r_arch_rep = await ac.post(
            "/api/v1/visual/white-bg/archive-raw",
            files={"file": ("studio_raw.png", raw_png, "image/png")},
            data={"spu_code": spu_main.spu_code},
            headers={**des_hdr, IDEMPOTENCY_HEADER: idem_raw},
        )
        assert r_arch_rep.status_code == 200
        assert r_arch_rep.headers.get(REPLAY_HEADER) == "true"

        # Read-only raw preview endpoint streams archived studio bytes back
        r_prev = await ac.get(f"/api/v1/visual/packages/{spu_main.spu_code}/raw-preview", headers=des_hdr)
        assert r_prev.status_code == 200
        assert r_prev.headers.get("x-content-type-options") == "nosniff"
        assert hashlib.sha256(r_prev.content).hexdigest() == expected_sha

        # 3) TC-019 Style B: Irregular craft tag HOLLOW_LACE -> route_mode='MANUAL_QUEUE'
        r_lace = await ac.post(
            "/api/v1/visual/white-bg/pipeline",
            json={
                "action": "RUN_WHITE_BG",
                "spu_code": spu_main.spu_code,
                "craft_tags": ["HOLLOW_LACE"],
                "version": ver,
            },
            headers=des_hdr,
        )
        assert r_lace.status_code == 200, r_lace.text
        assert r_lace.json()["data"]["route_mode"] == "MANUAL_QUEUE"
        assert r_lace.json()["data"]["white_bg_route_mode"] == "MANUAL_DESIGNER"
        ver = r_lace.json()["data"]["version"]

        # 4) API-019 SET_BENCHMARK + stale version 409 / 40901
        r_bench = await ac.post(
            "/api/v1/visual/white-bg/audit-and-benchmark",
            json={
                "mode": "SET_BENCHMARK",
                "package_id": pkg_id,
                "max_delta_e": "2.50",
                "min_texture_ssim": "0.9800",
                "color_temp_k": 5500,
                "exposure_ev": "0.00",
                "color_family": "大地驼色系",
                "version": ver,
            },
            headers=des_hdr,
        )
        assert r_bench.status_code == 200, r_bench.text
        assert r_bench.json()["data"]["lighting_benchmark_json"]["color_temp_k"] == 5500
        ver = r_bench.json()["data"]["version"]

        r_stale = await ac.post(
            "/api/v1/visual/white-bg/audit-and-benchmark",
            json={"mode": "SET_BENCHMARK", "package_id": pkg_id, "color_temp_k": 6000, "version": ver - 1},
            headers=des_hdr,
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901

        # 5) Real pixel measure-upload with identical garment on pure white -> ΔE=0.00, SSIM=1.0000 -> PASS APPROVED!
        r_good = await ac.post(
            f"/api/v1/visual/white-bg/{pkg_id}/measure-upload",
            files={"white_bg_file": ("wb_good.png", good_wb_png, "image/png")},
            data={"audit_decision": "PASS", "version": str(ver)},
            headers=des_hdr,
        )
        assert r_good.status_code == 200, r_good.text
        d_good = r_good.json()["data"]
        assert d_good["delta_e_measured"] == "0.00"
        assert d_good["texture_ssim_score"] == "1.0000"
        assert d_good["fast_pass_locked"] is False
        assert d_good["color_audit_status"] == "APPROVED"
        ver = d_good["version"]

        # 6) TC-019 Style C: Color-shifted candidate -> PASS blocked with 422 / 42214; REJECT triggers CHK-032 RED!
        r_block_pass = await ac.post(
            f"/api/v1/visual/white-bg/{pkg_id}/measure-upload",
            files={"white_bg_file": ("wb_shifted.png", shifted_wb_png, "image/png")},
            data={"audit_decision": "PASS", "version": str(ver)},
            headers=des_hdr,
        )
        assert r_block_pass.status_code == 422
        assert r_block_pass.json()["code"] == 42214

        r_red = await ac.post(
            f"/api/v1/visual/white-bg/{pkg_id}/measure-upload",
            files={"white_bg_file": ("wb_shifted.png", shifted_wb_png, "image/png")},
            data={"audit_decision": "REJECT_RED_ALERT", "audit_comment": "偏红严重退回重做", "version": str(ver)},
            headers=des_hdr,
        )
        assert r_red.status_code == 200, r_red.text
        d_red = r_red.json()["data"]
        assert Decimal(d_red["delta_e_measured"]) > Decimal("2.50")
        assert d_red["delta_e_exceeded"] is True
        assert d_red["fast_pass_locked"] is True
        assert d_red["color_audit_status"] == "REJECTED_RED_ALERT"
        assert d_red["alert_ticket_no"] is not None

        tkt = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(GovAlertTicket.ticket_no == d_red["alert_ticket_no"])
            )
        ).scalar_one()
        assert tkt.rule_code == "CHK-032"
        assert tkt.severity_level == "HIGH"

        audits = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(GovAuditLog.entity_id == spu_main.spu_code)
            )
        ).scalars().all()
        assert len(audits) >= 4


# =====================================================================
# 2. TC-021 & JOB-003: Banner Dead-Link Patrol (CHK-017) & Anti-Bot Fallback
# =====================================================================


@pytest.mark.integration
@pytest.mark.asyncio
async def test_tc021_banner_register_deadlink_mismatch_antibot_fallback_and_job003(
    rolled_back_session: AsyncSession,
    clean_redis_dev026: None,
) -> None:
    """TC-021 & JOB-003: Banner CRUD, 404 DEAD_LINK -> CHK-017, SPU mismatch -> CHK-017, 403 anti-bot checklist."""
    designer = _make_user("des_bn", "视觉装修岗小陈", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    rolled_back_session.add(designer)
    await rolled_back_session.flush()

    spu_ok = await _seed_active_spu(
        rolled_back_session, f"SPU-BN-{uuid.uuid4().hex[:5].upper()}", designer.id
    )
    app = _app_with_session(rolled_back_session)
    des_hdr = {"Authorization": f"Bearer {_tok(designer)}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Register 4 online homepage banners across channels
        banners_to_create = [
            ("TMALL", "KV01_DEAD", "https://shop.example.com/item/404-gone", spu_ok.spu_code),
            ("DOUYIN", "KV02_MISMATCH", "https://shop.example.com/item/wrong-spu", spu_ok.spu_code),
            ("XIAOHONGSHU", "KV03_CAPTCHA", "https://shop.example.com/item/waf-captcha", spu_ok.spu_code),
            ("WECHAT_VIDEO", "KV04_OK", "https://shop.example.com/item/ok-live", spu_ok.spu_code),
        ]
        for ch, slot, jump_url, spu_c in banners_to_create:
            r_reg = await ac.post(
                "/api/v1/risk/banners",
                json={
                    "channel_code": ch,
                    "shop_code": "MAIN_FLAGSHIP",
                    "slot_code": slot,
                    "banner_img_url": f"https://cdn.example.com/{slot}.jpg",
                    "target_jump_url": jump_url,
                    "expected_spu_code": spu_c,
                    "is_online": True,
                },
                headers=des_hdr,
            )
            assert r_reg.status_code == 200, r_reg.text

        r_list = await ac.get("/api/v1/risk/banners", headers=des_hdr)
        assert r_list.status_code == 200
        assert r_list.json()["data"]["total"] == 4

    # Execute JOB-003 with deterministic HTTP probe simulating 404, mismatch, anti-bot 403, and 200 OK
    async def _mock_probe(url: str) -> BannerHttpProbeResult:
        if "404-gone" in url:
            return BannerHttpProbeResult(http_status=404, body_snippet="Not Found")
        if "wrong-spu" in url:
            return BannerHttpProbeResult(http_status=200, body_snippet="<html>其他款 SPU-OTHER-999</html>")
        if "waf-captcha" in url:
            return BannerHttpProbeResult(
                http_status=403,
                anti_bot_or_timeout=True,
                reason="命中平台反爬验证码(HTTP 403)，已降级生成人工巡店打卡单",
            )
        return BannerHttpProbeResult(http_status=200, body_snippet=f"<html>正品旗舰店 {spu_ok.spu_code}</html>")

    job_res = await run_banner_deadlink_patrol_job(
        rolled_back_session,
        probe_callable=_mock_probe,
    )
    assert job_res["status"] == "COMPLETED"
    assert job_res["scanned_cnt"] == 4
    assert job_res["medium_hits"] == 2  # KV01_DEAD + KV02_MISMATCH (0 false positives on KV03/KV04!)
    assert job_res["degraded_to_manual"] is True
    assert job_res["manual_checklist_cnt"] == 1
    assert len(job_res["tickets"]) == 2

    # Verify DB patrol results updated accurately
    db_banners = {
        b.slot_code: b
        for b in (
            await rolled_back_session.execute(select(VisShopBannerPatrol))
        ).scalars().all()
    }
    assert db_banners["KV01_DEAD"].patrol_result == "DEAD_LINK"
    assert db_banners["KV01_DEAD"].last_http_status == 404
    assert db_banners["KV02_MISMATCH"].patrol_result == "TARGET_MISMATCH"
    assert db_banners["KV04_OK"].patrol_result == "OK"

    # Verify both alerts are CHK-017 MEDIUM
    tickets = (
        await rolled_back_session.execute(
            select(GovAlertTicket).where(GovAlertTicket.ticket_no.in_(job_res["tickets"]))
        )
    ).scalars().all()
    assert len(tickets) == 2
    assert all(t.rule_code == "CHK-017" and t.severity_level == "MEDIUM" for t in tickets)
