"""Live PG16 + Redis + MinIO tests for API-011 ERP sync, timeout Excel fallback, CHK-055 & JOB-004."""

from __future__ import annotations

import asyncio
import contextlib
import io
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.erp_adapter import (
    ERP_EXPORT_PREFIX,
    ErpDualChannelAdapter,
    OpenApiErpDriver,
)
from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.idempotency import IDEMPOTENCY_HEADER
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.core.storage import close_storage, get_storage
from app.main import create_app
from app.models.channel import OpsChannelListing
from app.models.governance import GovAlertTicket, GovAuditLog, SysUser
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.visual import VisAssetPackage
from app.tasks.erp_tasks import ERP_PATROL_LOCK_NAME, run_erp_sync_patrol_job


@pytest.fixture
async def clean_erp_env() -> AsyncIterator[list[str]]:
    """Track MinIO test export objects & clean Redis keys so 0 artifacts leak."""
    await close_redis()
    uploaded_keys: list[str] = []
    yield uploaded_keys
    storage = get_storage()
    for obj_key in uploaded_keys:
        with contextlib.suppress(Exception):
            await storage.delete_biz_asset(obj_key)
    close_storage()

    client = get_redis()
    keys_to_del = [
        RedisKeys.RULES_ALL_ACTIVE,
        RedisKeys.job_lock_key(ERP_PATROL_LOCK_NAME),
    ]
    keys_to_del.extend([k async for k in client.scan_iter(match="idem:API-011*")])
    if keys_to_del:
        await client.delete(*keys_to_del)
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


async def _seed_spu_and_sku(
    session: AsyncSession,
    *,
    spu_code: str,
    sku_code: str,
    master_status: str = "VALIDATED_ACTIVE",
    erp_sync_status: str = "UNSYNCED",
    erp_spu_code: str | None = None,
    daily_sell_price: Decimal = Decimal("1299.00"),
    unit_cost_price: Decimal = Decimal("320.00"),
    published: bool = False,
) -> tuple[ProdSpuMaster, ProdSkuMaster]:
    spu = ProdSpuMaster(
        spu_code=spu_code,
        spu_name="桑蚕丝绵羊毛双面呢大衣",
        standard_title="桑蚕丝绵羊毛双面呢大衣女2026秋冬",
        category_path="女装>毛呢外套>双面呢大衣",
        exec_standard="GB/T 2664-2017",
        safety_category="B",
        master_status=master_status,
        erp_sync_status=erp_sync_status,
        erp_spu_code=erp_spu_code,
    )
    session.add(spu)
    await session.flush()

    sku = ProdSkuMaster(
        spu_id=spu.id,
        spu_code=spu_code,
        skc_color_code=f"{spu_code}-C01",
        color_name="经典驼色",
        size_code="M",
        sku_code=sku_code,
        tag_orig_price=Decimal("1999.00"),
        daily_sell_price=daily_sell_price,
        promo_floor_price=Decimal("1099.00"),
        unit_cost_price=unit_cost_price,
    )
    session.add(sku)
    await session.flush()

    if published:
        pkg = VisAssetPackage(spu_id=spu.id, spu_code=spu_code)
        session.add(pkg)
        await session.flush()
        listing = OpsChannelListing(
            spu_id=spu.id,
            spu_code=spu_code,
            asset_package_id=pkg.id,
            channel_code="TMALL",
            channel_title=spu.standard_title,
            attr_check_status="PASS",
            visual_precheck_status="PASS",
            listing_status="PUBLISHED",
        )
        session.add(listing)
        await session.flush()

    return spu, sku


def _parse_xlsx_rows(xlsx_bytes: bytes) -> tuple[list[str], list[list[Any]]]:
    wb = load_workbook(io.BytesIO(xlsx_bytes), read_only=True, data_only=True)
    ws = wb.active
    assert ws is not None
    all_rows = [list(r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    headers = [str(c) for c in all_rows[0]]
    return headers, all_rows[1:]


@pytest.mark.integration
async def test_api_011_excel_fallback_42212_preview_rule036_cost_isolation_and_receipt(
    clean_erp_env: list[str],
    rolled_back_session: AsyncSession,
) -> None:
    """EXCEL_FALLBACK: 42212 DRAFT block, preview, MinIO .xlsx download, RULE-036 cost isolation & receipt."""
    prod_head = _make_user("prod_h", "陈商品主管", "PROD", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    prod_spec = _make_user("prod_s", "张商品", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    rolled_back_session.add_all([prod_head, prod_spec])
    await rolled_back_session.flush()

    await _seed_spu_and_sku(
        rolled_back_session,
        spu_code="SPU-2026AW-DRF",
        sku_code="SKU-2026AW-DRF-C01-M",
        master_status="DRAFT",
    )
    spu_ok, _ = await _seed_spu_and_sku(
        rolled_back_session,
        spu_code="SPU-2026AW-088",
        sku_code="SKU-2026AW-088-C01-M",
        master_status="VALIDATED_ACTIVE",
    )

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. DRAFT SPU blocked by 422 / 42212
        r_draft = await client.post(
            "/api/v1/products/erp-sync-and-check",
            json={"mode": "PUSH_SINGLE", "spu_codes": ["SPU-2026AW-DRF"], "manual_confirm": True},
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_draft.status_code == 422
        assert r_draft.json()["code"] == 42212

        # 2. manual_confirm=False returns preview without mutating DB or leaking cost to ROLE_PROD_SPEC
        r_prev = await client.post(
            "/api/v1/products/erp-sync-and-check",
            json={"mode": "PUSH_SINGLE", "spu_codes": ["SPU-2026AW-088"], "manual_confirm": False},
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_prev.status_code == 200
        assert r_prev.json()["data"]["preview_only"] is True
        assert "320.00" not in r_prev.text
        assert "unit_cost_price" not in r_prev.json()["data"]["erp_draft_preview"][0]

        # 3. ROLE_PROD_SPEC exports EXCEL_FALLBACK -> real .xlsx in MinIO WITHOUT cost column!
        r_spec_exp = await client.post(
            "/api/v1/products/erp-sync-and-check",
            json={"mode": "PUSH_SINGLE", "spu_codes": ["SPU-2026AW-088"], "manual_confirm": True},
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_spec_exp.status_code == 200
        d_spec = r_spec_exp.json()["data"]
        assert d_spec["adapter_mode"] == "EXCEL_FALLBACK"
        assert d_spec["degraded_to_excel"] is False
        assert d_spec["erp_export_package_name"].endswith("-nocost.xlsx")
        clean_erp_env.append(f"{ERP_EXPORT_PREFIX}{d_spec['erp_export_package_name']}")

        r_dl_nocost = await client.get(
            d_spec["erp_export_file_url"],
            headers={"Authorization": f"Bearer {_tok(prod_spec)}"},
        )
        assert r_dl_nocost.status_code == 200
        hdrs_nc, rows_nc = _parse_xlsx_rows(r_dl_nocost.content)
        assert all("成本" not in h and "unit_cost_price" not in h for h in hdrs_nc)
        assert len(rows_nc) == 1
        assert "320.00" not in str(rows_nc[0])
        assert rows_nc[0][0] == "SPU-2026AW-088"

        # 4. PROD DeptHead exports -> -cost.xlsx contains 320.00; ROLE_PROD_SPEC CANNOT download it (40301)!
        r_head_exp = await client.post(
            "/api/v1/products/erp-sync-and-check",
            json={"mode": "PUSH_SINGLE", "spu_codes": ["SPU-2026AW-088"], "manual_confirm": True},
            headers={"Authorization": f"Bearer {_tok(prod_head)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_head_exp.status_code == 200
        d_head = r_head_exp.json()["data"]
        assert d_head["erp_export_package_name"].endswith("-cost.xlsx")
        clean_erp_env.append(f"{ERP_EXPORT_PREFIX}{d_head['erp_export_package_name']}")

        r_dl_cost_ok = await client.get(
            d_head["erp_export_file_url"],
            headers={"Authorization": f"Bearer {_tok(prod_head)}"},
        )
        assert r_dl_cost_ok.status_code == 200
        hdrs_c, rows_c = _parse_xlsx_rows(r_dl_cost_ok.content)
        assert any("unit_cost_price" in h for h in hdrs_c)
        assert "320.00" in [str(v) for v in rows_c[0]]

        r_dl_cost_denied = await client.get(
            d_head["erp_export_file_url"],
            headers={"Authorization": f"Bearer {_tok(prod_spec)}"},
        )
        assert r_dl_cost_denied.status_code == 403
        assert r_dl_cost_denied.json()["code"] == 40301

        # 5. Manual receipt confirmation transitions erp_sync_status -> SYNCED
        r_confirm = await client.post(
            "/api/v1/products/erp-sync-and-check",
            json={
                "mode": "CONFIRM_MANUAL_RECEIPT",
                "manual_erp_receipts": {"SPU-2026AW-088": "ERP-JST-00088"},
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_confirm.status_code == 200
        assert r_confirm.json()["data"]["synced_count"] == 1
        await rolled_back_session.refresh(spu_ok)
        assert spu_ok.erp_sync_status == "SYNCED"
        assert spu_ok.erp_spu_code == "ERP-JST-00088"


@pytest.mark.integration
async def test_api_011_open_api_success_and_timeout_auto_excel_fallback_50201(
    clean_erp_env: list[str],
    rolled_back_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DEV-008 DoD: Simulated ERP OpenAPI timeout auto-returns downloadable Excel fallback URL (50201)."""
    prod_spec = _make_user("prod_s", "张商品", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    rolled_back_session.add(prod_spec)
    await rolled_back_session.flush()

    spu_ok, _ = await _seed_spu_and_sku(
        rolled_back_session,
        spu_code="SPU-2026AW-API",
        sku_code="SKU-2026AW-API-C01-M",
        master_status="VALIDATED_ACTIVE",
    )

    # Case A: OpenAPI timeout -> automatic Excel fallback with degraded_to_excel=True & fallback_error_code=50201
    async def _slow_transport(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.5)
        return httpx.Response(200, json={})

    slow_client = httpx.AsyncClient(transport=httpx.MockTransport(_slow_transport))
    timeout_adapter = ErpDualChannelAdapter(
        mode="OPEN_API",
        open_api_driver=OpenApiErpDriver(
            base_url="http://erp.internal/api",
            api_key="erp_secret_key_888",
            timeout_sec=0.05,
            http_client=slow_client,
        ),
    )
    monkeypatch.setattr(
        "app.services.erp_sync_service.ErpDualChannelAdapter",
        lambda: timeout_adapter,
    )

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            r_timeout = await client.post(
                "/api/v1/products/erp-sync-and-check",
                json={"mode": "PUSH_SINGLE", "spu_codes": ["SPU-2026AW-API"], "manual_confirm": True},
                headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
            )
            assert r_timeout.status_code == 200
            d_to = r_timeout.json()["data"]
            assert d_to["degraded_to_excel"] is True
            assert d_to["fallback_error_code"] == 50201
            assert "erp_secret_key_888" not in (d_to["fallback_reason"] or "")
            assert d_to["erp_export_file_url"].startswith("/api/v1/products/erp-packages/")
            clean_erp_env.append(f"{ERP_EXPORT_PREFIX}{d_to['erp_export_package_name']}")

            # Verify fallback Excel URL is genuinely downloadable and parseable!
            r_dl = await client.get(
                d_to["erp_export_file_url"],
                headers={"Authorization": f"Bearer {_tok(prod_spec)}"},
            )
            assert r_dl.status_code == 200
            _, rows = _parse_xlsx_rows(r_dl.content)
            assert rows[0][0] == "SPU-2026AW-API"

            # Audit log records ERP_PUSH_FALLBACK_EXCEL
            audit_actions = (
                await rolled_back_session.execute(
                    select(GovAuditLog.action_code).where(GovAuditLog.entity_id == "SPU-2026AW-API")
                )
            ).scalars().all()
            assert "ERP_PUSH_FALLBACK_EXCEL" in audit_actions

        # Case B: OpenAPI 200 OK -> direct SYNCED + erp_spu_code populated
        def _ok_transport(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"erp_spu_codes": {"SPU-2026AW-API": "ERP-LIVE-999"}})

        ok_client = httpx.AsyncClient(transport=httpx.MockTransport(_ok_transport))
        ok_adapter = ErpDualChannelAdapter(
            mode="OPEN_API",
            open_api_driver=OpenApiErpDriver(
                base_url="http://erp.internal/api",
                api_key="erp_secret_key_888",
                timeout_sec=2.0,
                http_client=ok_client,
            ),
        )
        monkeypatch.setattr(
            "app.services.erp_sync_service.ErpDualChannelAdapter",
            lambda: ok_adapter,
        )
        try:
            async with AsyncClient(transport=transport, base_url="http://testserver") as client:
                r_ok = await client.post(
                    "/api/v1/products/erp-sync-and-check",
                    json={"mode": "PUSH_SINGLE", "spu_codes": ["SPU-2026AW-API"], "manual_confirm": True},
                    headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
                )
                assert r_ok.status_code == 200
                assert r_ok.json()["data"]["synced_count"] == 1
                assert r_ok.json()["data"]["degraded_to_excel"] is False
                await rolled_back_session.refresh(spu_ok)
                assert spu_ok.erp_sync_status == "SYNCED"
                assert spu_ok.erp_spu_code == "ERP-LIVE-999"
        finally:
            await ok_client.aclose()
    finally:
        await slow_client.aclose()


@pytest.mark.integration
async def test_api_011_tc012_batch_patrol_pauses_promotion_triggers_chk055_and_auto_unpauses(
    clean_erp_env: list[str],
    rolled_back_session: AsyncSession,
) -> None:
    """TC-012 & JOB-004: Published SPU missing/mismatched -> promotion_paused + CHK-055; unpauses when fixed."""
    prod_spec = _make_user("prod_s", "张商品", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    rolled_back_session.add(prod_spec)
    await rolled_back_session.flush()

    # 1. Published & synced SPU-088 (clean)
    spu_088, _ = await _seed_spu_and_sku(
        rolled_back_session,
        spu_code="SPU-2026AW-088",
        sku_code="SKU-2026AW-088-C01-M",
        erp_sync_status="SYNCED",
        erp_spu_code="ERP-088",
        daily_sell_price=Decimal("1299.00"),
        published=True,
    )
    # 2. Published but UNSYNCED SPU-093 (missing in ERP)
    spu_093, _ = await _seed_spu_and_sku(
        rolled_back_session,
        spu_code="SPU-2026AW-093",
        sku_code="SKU-2026AW-093-C01-M",
        erp_sync_status="UNSYNCED",
        erp_spu_code=None,
        daily_sell_price=Decimal("899.00"),
        published=True,
    )
    # 3. Published SPU-094 with 100-yuan ERP price drift
    spu_094, _ = await _seed_spu_and_sku(
        rolled_back_session,
        spu_code="SPU-2026AW-094",
        sku_code="SKU-2026AW-094-C01-M",
        erp_sync_status="SYNCED",
        erp_spu_code="ERP-094",
        daily_sell_price=Decimal("999.00"),
        published=True,
    )

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Run BATCH_PATROL with daily ERP snapshots
        r_patrol = await client.post(
            "/api/v1/products/erp-sync-and-check",
            json={
                "mode": "BATCH_PATROL",
                "erp_snapshots": [
                    {
                        "spu_code": "SPU-2026AW-088",
                        "erp_spu_code": "ERP-088",
                        "spu_name": "桑蚕丝绵羊毛双面呢大衣",
                        "sku_prices": {"SKU-2026AW-088-C01-M": "1299.00"},
                    },
                    {
                        "spu_code": "SPU-2026AW-094",
                        "erp_spu_code": "ERP-094",
                        "spu_name": "桑蚕丝绵羊毛双面呢大衣",
                        "sku_prices": {"SKU-2026AW-094-C01-M": "899.00"},
                    },
                ],
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_patrol.status_code == 200
        d_p = r_patrol.json()["data"]
        assert d_p["synced_spu_codes"] == ["SPU-2026AW-088"]
        abnormal_by_code = {item["spu_code"]: item for item in d_p["diff_abnormal_spus"]}
        assert set(abnormal_by_code.keys()) == {"SPU-2026AW-093", "SPU-2026AW-094"}
        assert abnormal_by_code["SPU-2026AW-093"]["promotion_paused"] is True
        assert abnormal_by_code["SPU-2026AW-094"]["promotion_paused"] is True

        await rolled_back_session.refresh(spu_088)
        await rolled_back_session.refresh(spu_093)
        await rolled_back_session.refresh(spu_094)
        assert spu_088.promotion_paused is False
        assert spu_093.promotion_paused is True and spu_093.erp_sync_status == "DIFF_ABNORMAL"
        assert spu_094.promotion_paused is True and spu_094.erp_sync_status == "DIFF_ABNORMAL"

        # Verify CHK-055 alert tickets were generated in gov_alert_ticket
        tickets = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(
                    GovAlertTicket.rule_code == "CHK-055",
                    GovAlertTicket.target_entity_key.in_(["SPU-2026AW-093", "SPU-2026AW-094"]),
                )
            )
        ).scalars().all()
        assert len(tickets) == 2
        assert all(t.severity_level == "LOW" and t.dept_name == "商品组" for t in tickets)

        # Now fix ERP snapshots for SPU-093 & SPU-094 -> re-patrol MUST auto-unpause promotion_paused!
        r_recover = await client.post(
            "/api/v1/products/erp-sync-and-check",
            json={
                "mode": "BATCH_PATROL",
                "erp_snapshots": [
                    {
                        "spu_code": "SPU-2026AW-088",
                        "erp_spu_code": "ERP-088",
                        "spu_name": "桑蚕丝绵羊毛双面呢大衣",
                        "sku_prices": {"SKU-2026AW-088-C01-M": "1299.00"},
                    },
                    {
                        "spu_code": "SPU-2026AW-093",
                        "erp_spu_code": "ERP-093",
                        "spu_name": "桑蚕丝绵羊毛双面呢大衣",
                        "sku_prices": {"SKU-2026AW-093-C01-M": "899.00"},
                    },
                    {
                        "spu_code": "SPU-2026AW-094",
                        "erp_spu_code": "ERP-094",
                        "spu_name": "桑蚕丝绵羊毛双面呢大衣",
                        "sku_prices": {"SKU-2026AW-094-C01-M": "999.00"},
                    },
                ],
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_recover.status_code == 200
        d_rec = r_recover.json()["data"]
        assert d_rec["diff_abnormal_spus"] == []
        assert set(d_rec["unpaused_spu_codes"]) == {"SPU-2026AW-093", "SPU-2026AW-094"}

        await rolled_back_session.refresh(spu_093)
        await rolled_back_session.refresh(spu_094)
        assert spu_093.promotion_paused is False and spu_093.erp_sync_status == "SYNCED"
        assert spu_094.promotion_paused is False and spu_094.erp_sync_status == "SYNCED"

    # JOB-004 runner + Redis distributed lock guard
    redis_client = get_redis()
    job_res = await run_erp_sync_patrol_job(rolled_back_session, redis_client=redis_client)
    assert job_res["status"] == "COMPLETED"
    assert job_res["synced_count"] == 3
    assert await redis_client.exists(RedisKeys.job_lock_key(ERP_PATROL_LOCK_NAME)) == 0

    lock_key = RedisKeys.job_lock_key(ERP_PATROL_LOCK_NAME)
    await redis_client.set(lock_key, "held-by-other", ex=60)
    locked_res = await run_erp_sync_patrol_job(rolled_back_session, redis_client=redis_client)
    assert locked_res["status"] == "SKIPPED_LOCKED"
