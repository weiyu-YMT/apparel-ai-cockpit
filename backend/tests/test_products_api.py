"""Integration tests for API-009 (SPU/SKU, Excel import, RULE-009/036) & API-010 (TC-008~010)."""

from __future__ import annotations

import asyncio
import io
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.ocr_compliance import OcrComplianceEngine
from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.desensitize import COST_SENSITIVE_KEYS
from app.core.idempotency import IDEMPOTENCY_HEADER, REPLAY_HEADER
from app.core.redis_client import close_redis, get_redis
from app.core.security import RoleCode, build_user_context, create_access_token
from app.main import create_app
from app.models.channel import OpsChannelListing
from app.models.governance import GovAuditLog, SysUser
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.visual import VisAssetPackage

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
async def clean_redis_dev007() -> AsyncIterator[None]:
    await close_redis()
    yield
    client = get_redis()
    keys: list[str] = []
    for pattern in ("idem:API-009*", "idem:API-010*"):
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


def _build_excel_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _base_spu_payload(
    spu_code: str = "SPU-2026AW-088",
    sku_code: str = "SKU-2026AW-088-C01-M",
    *,
    skin_contact_type: str = "NON_DIRECT",
    origin_type: str = "DOMESTIC",
    unit_cost_price: str | None = "320.00",
    daily_sell_price: str = "1299.00",
) -> dict[str, Any]:
    return {
        "spu_code": spu_code,
        "spu_name": "桑蚕丝羊毛双面呢大衣",
        "standard_title": "桑蚕丝绵羊毛双面呢大衣女2026秋冬新款",
        "category_path": "女装>毛呢外套>双面呢大衣",
        "skin_contact_type": skin_contact_type,
        "origin_type": origin_type,
        "craft_complexity_tag": "REGULAR",
        "size_table_json": {
            "unit": "cm",
            "rows": [{"size": "M", "chest": 106, "length": 112}],
        },
        "care_and_selling_json": {"washing": "不可水洗，专业干洗"},
        "skus": [
            {
                "sku_code": sku_code,
                "skc_color_code": f"{spu_code}-C01",
                "color_name": "经典驼色",
                "size_code": "M",
                "tag_orig_price": "1999.00",
                "daily_sell_price": daily_sell_price,
                "promo_floor_price": "1099.00",
                "unit_cost_price": unit_cost_price,
            }
        ],
    }


@pytest.mark.integration
async def test_api_009_tc001_rule036_stripping_cs_hiding_and_cost_write_preservation(
    clean_redis_dev007: None,
    rolled_back_session: AsyncSession,
) -> None:
    """TC-001: Cost fields visible to PROD Head/GM, physically stripped for Designer/CS, preserved on DataSpec edit."""
    gm = _make_user("gm", "王总", "GM_OFFICE", "GM", [RoleCode.ROLE_GM])
    prod_head = _make_user("prod_h", "陈商品主管", "PROD", "MANAGEMENT", [RoleCode.ROLE_DEPT_HEAD])
    data_spec = _make_user("data", "林数据", "OPS", "EMPLOYEE", [RoleCode.ROLE_DATA_SPEC])
    designer = _make_user("des", "李四", "VISUAL", "EMPLOYEE", [RoleCode.ROLE_DESIGNER])
    cs_spec = _make_user("cs", "吴客服", "CS", "EMPLOYEE", [RoleCode.ROLE_CS_SPEC])
    rolled_back_session.add_all([gm, prod_head, data_spec, designer, cs_spec])
    await rolled_back_session.flush()

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Unauthorized Designer cannot write API-009 -> 403 / 40301
        r_unauth = await client.post(
            "/api/v1/products/spu/save-validate",
            json=_base_spu_payload(),
            headers={"Authorization": f"Bearer {_tok(designer)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_unauth.status_code == 403
        assert r_unauth.json()["code"] == 40301

        # 2. PROD DeptHead creates SPU-2026AW-088 with unit_cost_price=320.00
        r_create = await client.post(
            "/api/v1/products/spu/save-validate",
            json=_base_spu_payload(),
            headers={"Authorization": f"Bearer {_tok(prod_head)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_create.status_code == 200
        c_data = r_create.json()["data"]
        assert c_data["spu_code"] == "SPU-2026AW-088"
        assert c_data["sku_count"] == 1
        assert c_data["skus"][0]["unit_cost_price"] == "320.00"

        # 3. GM sees unit_cost_price=320.00 on detail
        r_gm = await client.get(
            "/api/v1/products/spu/SPU-2026AW-088",
            headers={"Authorization": f"Bearer {_tok(gm)}"},
        )
        assert r_gm.status_code == 200
        assert r_gm.json()["data"]["skus"][0]["unit_cost_price"] == "320.00"
        assert r_gm.json()["data"]["skus"][0]["promo_floor_price"] == "1099.00"

        # 4. TC-001: Designer reads detail -> HTTP 200 & ZERO unit_cost_price / 320.00 leakage!
        r_des = await client.get(
            "/api/v1/products/spu/SPU-2026AW-088",
            headers={"Authorization": f"Bearer {_tok(designer)}"},
        )
        assert r_des.status_code == 200
        assert "320.00" not in r_des.text
        for cost_key in COST_SENSITIVE_KEYS:
            assert cost_key not in r_des.json()["data"]["skus"][0]

        # 5. CS specialist reads detail -> cost stripped AND promo_floor_price/primary_supplier_id hidden
        r_cs = await client.get(
            "/api/v1/products/spu/SPU-2026AW-088",
            headers={"Authorization": f"Bearer {_tok(cs_spec)}"},
        )
        assert r_cs.status_code == 200
        assert "320.00" not in r_cs.text
        assert r_cs.json()["data"]["primary_supplier_id"] is None
        assert r_cs.json()["data"]["skus"][0]["promo_floor_price"] is None

        # 6. DataSpec updates SPU without sending unit_cost_price -> preserves existing 320.00 in DB!
        edit_payload = _base_spu_payload(unit_cost_price=None, daily_sell_price="1259.00")
        edit_payload["spu_id"] = c_data["spu_id"]
        edit_payload["version"] = 1
        r_edit = await client.post(
            "/api/v1/products/spu/save-validate",
            json=edit_payload,
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_edit.status_code == 200
        assert "320.00" not in r_edit.text

        sku_db = (
            await rolled_back_session.execute(
                select(ProdSkuMaster).where(ProdSkuMaster.sku_code == "SKU-2026AW-088-C01-M")
            )
        ).scalar_one()
        assert sku_db.unit_cost_price == Decimal("320.00")
        assert sku_db.daily_sell_price == Decimal("1259.00")

        # 7. List endpoint returns saved SPU with keyword filter
        r_list = await client.get(
            "/api/v1/products/spu?keyword=088",
            headers={"Authorization": f"Bearer {_tok(designer)}"},
        )
        assert r_list.status_code == 200
        assert r_list.json()["data"]["total"] == 1


@pytest.mark.integration
async def test_api_009_tc008_duplicate_40902_excel_batch_import_and_downstream_recheck(
    clean_redis_dev007: None,
    rolled_back_session: AsyncSession,
) -> None:
    """TC-008: Duplicate SKU 40902, missing size chart 42208, .xlsx import errors & RULE-009 recheck."""
    data_spec = _make_user("data", "林数据", "OPS", "EMPLOYEE", [RoleCode.ROLE_DATA_SPEC])
    rolled_back_session.add(data_spec)
    await rolled_back_session.flush()

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Missing size_table_json -> 422 / 42208
        bad_payload = _base_spu_payload()
        bad_payload["size_table_json"] = {}
        r_42208 = await client.post(
            "/api/v1/products/spu/save-validate",
            json=bad_payload,
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_42208.status_code == 422
        assert r_42208.json()["code"] == 42208

        # 2. Seed SPU-2026AW-088
        r_ok = await client.post(
            "/api/v1/products/spu/save-validate",
            json=_base_spu_payload(),
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_ok.status_code == 200
        spu_id = r_ok.json()["data"]["spu_id"]

        # 3. Duplicate SKU on a new SPU -> HTTP 409 / 40902
        dup_sku_payload = _base_spu_payload(
            spu_code="SPU-2026AW-089",
            sku_code="SKU-2026AW-088-C01-M",
        )
        r_dup = await client.post(
            "/api/v1/products/spu/save-validate",
            json=dup_sku_payload,
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_dup.status_code == 409
        assert r_dup.json()["code"] == 40902

        # 4. Excel batch import containing existing SKU-2026AW-088-C01-M -> 409 / 40902 row error!
        headers = [
            "spu_code",
            "spu_name",
            "category_path",
            "skc_color_code",
            "color_name",
            "size_code",
            "sku_code",
            "tag_orig_price",
            "daily_sell_price",
            "promo_floor_price",
        ]
        dup_xlsx = _build_excel_bytes(
            headers,
            [
                [
                    "SPU-2026AW-090",
                    "羊毛针织衫",
                    "女装>针织衫",
                    "SPU-2026AW-090-C01",
                    "米白色",
                    "S",
                    "SKU-2026AW-088-C01-M",
                    "899.00",
                    "599.00",
                    "499.00",
                ]
            ],
        )
        r_xls_dup = await client.post(
            "/api/v1/products/spu/batch-import",
            files={"file": ("dup.xlsx", dup_xlsx, _XLSX_MIME)},
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_xls_dup.status_code == 409
        assert r_xls_dup.json()["code"] == 40902
        err_list = r_xls_dup.json()["data"]["errors"]
        assert err_list[0]["row_index"] == 2
        assert err_list[0]["column_name"] == "sku_code"
        assert err_list[0]["raw_value"] == "SKU-2026AW-088-C01-M"

        # 5. Excel batch import with invalid price (daily_sell > tag_orig) -> 422 / 42202
        bad_price_xlsx = _build_excel_bytes(
            headers,
            [
                [
                    "SPU-2026AW-091",
                    "错价款",
                    "女装>外套",
                    "SPU-2026AW-091-C01",
                    "黑色",
                    "M",
                    "SKU-2026AW-091-C01-M",
                    "500.00",
                    "600.00",
                    "450.00",
                ]
            ],
        )
        r_xls_bad = await client.post(
            "/api/v1/products/spu/batch-import",
            files={"file": ("bad.xlsx", bad_price_xlsx, _XLSX_MIME)},
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_xls_bad.status_code == 422
        assert r_xls_bad.json()["code"] == 42202
        assert r_xls_bad.json()["data"]["errors"][0]["column_name"] == "daily_sell_price"

        # 5b. Excel batch import with blank skc_color_code / color_name / size_code -> 422 / 42202
        blank_cell_xlsx = _build_excel_bytes(
            headers,
            [
                [
                    "SPU-2026AW-093",
                    "缺字段款",
                    "女装>外套",
                    "",
                    "",
                    "",
                    "SKU-2026AW-093-C01-M",
                    "599.00",
                    "499.00",
                    "399.00",
                ]
            ],
        )
        r_xls_blank = await client.post(
            "/api/v1/products/spu/batch-import",
            files={"file": ("blank.xlsx", blank_cell_xlsx, _XLSX_MIME)},
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_xls_blank.status_code == 422
        assert r_xls_blank.json()["code"] == 42202
        blank_cols = {e["column_name"] for e in r_xls_blank.json()["data"]["errors"]}
        assert {"skc_color_code", "color_name", "size_code"}.issubset(blank_cols)

        # 5c. Excel batch import with duplicate (spu_code, skc_color_code, size_code) -> 409 / 40902 (no 500!)
        dup_cs_xlsx = _build_excel_bytes(
            headers,
            [
                [
                    "SPU-2026AW-094",
                    "同色同码冲突款",
                    "女装>大衣",
                    "SPU-2026AW-094-C01",
                    "驼色",
                    "M",
                    "SKU-2026AW-094-C01-M1",
                    "999.00",
                    "799.00",
                    "699.00",
                ],
                [
                    "SPU-2026AW-094",
                    "同色同码冲突款",
                    "女装>大衣",
                    "SPU-2026AW-094-C01",
                    "驼色",
                    "M",
                    "SKU-2026AW-094-C01-M2",
                    "999.00",
                    "799.00",
                    "699.00",
                ],
            ],
        )
        r_xls_dup_cs = await client.post(
            "/api/v1/products/spu/batch-import",
            files={"file": ("dup_cs.xlsx", dup_cs_xlsx, _XLSX_MIME)},
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_xls_dup_cs.status_code == 409
        assert r_xls_dup_cs.json()["code"] == 40902
        assert r_xls_dup_cs.json()["data"]["errors"][0]["row_index"] == 3
        assert r_xls_dup_cs.json()["data"]["errors"][0]["column_name"] == "size_code"

        # 6. Valid Excel batch import + Idempotency replay + payload mismatch 40901 on different file
        good_xlsx = _build_excel_bytes(
            headers,
            [
                [
                    "SPU-2026AW-092",
                    "法式亚麻衬衫",
                    "女装>衬衫",
                    "SPU-2026AW-092-C01",
                    "燕麦色",
                    "S",
                    "SKU-2026AW-092-C01-S",
                    "699.00",
                    "499.00",
                    "399.00",
                ],
                [
                    "SPU-2026AW-092",
                    "法式亚麻衬衫",
                    "女装>衬衫",
                    "SPU-2026AW-092-C01",
                    "燕麦色",
                    "M",
                    "SKU-2026AW-092-C01-M",
                    "699.00",
                    "499.00",
                    "399.00",
                ],
            ],
        )
        import_key = str(uuid.uuid4())
        r_imp = await client.post(
            "/api/v1/products/spu/batch-import",
            files={"file": ("good.xlsx", good_xlsx, _XLSX_MIME)},
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: import_key},
        )
        assert r_imp.status_code == 200
        assert r_imp.headers.get(REPLAY_HEADER) == "false"
        assert r_imp.json()["data"]["imported_spu_count"] == 1
        assert r_imp.json()["data"]["imported_sku_count"] == 2

        r_imp_replay = await client.post(
            "/api/v1/products/spu/batch-import",
            files={"file": ("good.xlsx", good_xlsx, _XLSX_MIME)},
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: import_key},
        )
        assert r_imp_replay.status_code == 200
        assert r_imp_replay.headers.get(REPLAY_HEADER) == "true"

        r_imp_mismatch = await client.post(
            "/api/v1/products/spu/batch-import",
            files={"file": ("other.xlsx", bad_price_xlsx, _XLSX_MIME)},
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: import_key},
        )
        assert r_imp_mismatch.status_code == 409
        assert r_imp_mismatch.json()["code"] == 40901

        # 7. RULE-009 downstream NEED_RECHECK + preserve existing fabric_composition_json when omitted
        spu_row = (
            await rolled_back_session.execute(select(ProdSpuMaster).where(ProdSpuMaster.id == spu_id))
        ).scalar_one()
        verified_comp = [
            {"part": "面料", "fibers": [{"name": "绵羊毛", "pct": "85.0"}, {"name": "桑蚕丝", "pct": "15.0"}]}
        ]
        spu_row.fabric_composition_json = verified_comp
        spu_row.master_status = "VALIDATED_ACTIVE"
        spu_row.erp_sync_status = "SYNCED"
        pkg = VisAssetPackage(spu_id=spu_id, spu_code="SPU-2026AW-088")
        rolled_back_session.add(pkg)
        await rolled_back_session.flush()

        listing = OpsChannelListing(
            spu_id=spu_id,
            spu_code="SPU-2026AW-088",
            asset_package_id=pkg.id,
            channel_code="TMALL",
            channel_title="桑蚕丝绵羊毛双面呢大衣",
            attr_check_status="PASS",
            listing_status="READY_TO_PUBLISH",
        )
        rolled_back_session.add(listing)
        await rolled_back_session.flush()

        # Omit fabric_composition_json on price update -> MUST preserve verified_comp (never wipe to [])
        edit_active = _base_spu_payload(daily_sell_price="1399.00")
        edit_active["spu_id"] = spu_id
        edit_active["version"] = spu_row.version
        r_recheck = await client.post(
            "/api/v1/products/spu/save-validate",
            json=edit_active,
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_recheck.status_code == 200
        assert r_recheck.json()["data"]["downstream_recheck_triggered"] is True
        assert r_recheck.json()["data"]["affected_listing_count"] == 1

        await rolled_back_session.refresh(listing)
        await rolled_back_session.refresh(spu_row)
        assert spu_row.fabric_composition_json == verified_comp
        assert listing.attr_check_status == "PENDING"
        assert listing.listing_status == "DRAFT"
        assert listing.online_patrol_snapshot_json["need_recheck"] is True
        assert spu_row.erp_sync_status == "PENDING_CONFIRM"

        # Adding a brand-new SKU on VALIDATED_ACTIVE + SYNCED SPU also triggers RULE-009 recheck!
        spu_row.erp_sync_status = "SYNCED"
        listing.attr_check_status = "PASS"
        listing.listing_status = "READY_TO_PUBLISH"
        await rolled_back_session.flush()

        add_sku_payload = _base_spu_payload(daily_sell_price="1399.00")
        add_sku_payload["spu_id"] = spu_id
        add_sku_payload["version"] = spu_row.version
        add_sku_payload["skus"].append(
            {
                "sku_code": "SKU-2026AW-088-C01-L",
                "skc_color_code": "SPU-2026AW-088-C01",
                "color_name": "经典驼色",
                "size_code": "L",
                "tag_orig_price": "1999.00",
                "daily_sell_price": "1399.00",
                "promo_floor_price": "1099.00",
            }
        )
        r_add_sku = await client.post(
            "/api/v1/products/spu/save-validate",
            json=add_sku_payload,
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_add_sku.status_code == 200
        assert r_add_sku.json()["data"]["sku_count"] == 2
        assert r_add_sku.json()["data"]["downstream_recheck_triggered"] is True
        await rolled_back_session.refresh(spu_row)
        assert spu_row.fabric_composition_json == verified_comp
        assert spu_row.erp_sync_status == "PENDING_CONFIRM"

        # Stale version edit -> 409 / 40901
        r_stale = await client.post(
            "/api/v1/products/spu/save-validate",
            json=edit_active,
            headers={"Authorization": f"Bearer {_tok(data_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["code"] == 40901


@pytest.mark.integration
async def test_api_010_tc009_tc010_42209_42210_ocr_timeout_degrade_and_activation(
    clean_redis_dev007: None,
    rolled_back_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TC-009 & TC-010: Block C-class direct-skin/deprecated std (42209), bad sum/fake material (42210), OCR degrade."""
    prod_spec = _make_user("prod", "张商品", "PROD", "EMPLOYEE", [RoleCode.ROLE_PROD_SPEC])
    rolled_back_session.add(prod_spec)
    await rolled_back_session.flush()

    test_app = _app_with_session(rolled_back_session)
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Create DIRECT_SKIN silk camisole (TC-009) & IMPORTED coat
        r1 = await client.post(
            "/api/v1/products/spu/save-validate",
            json=_base_spu_payload(
                spu_code="SPU-2026AW-091",
                sku_code="SKU-2026AW-091-C01-S",
                skin_contact_type="DIRECT_SKIN",
                origin_type="DOMESTIC",
            ),
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r1.status_code == 200

        r2 = await client.post(
            "/api/v1/products/spu/save-validate",
            json=_base_spu_payload(
                spu_code="SPU-2026AW-IMP",
                sku_code="SKU-2026AW-IMP-C01-M",
                skin_contact_type="NON_DIRECT",
                origin_type="IMPORTED",
            ),
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r2.status_code == 200

        valid_comp = [
            {"part": "面料", "fibers": [{"name": "绵羊毛", "pct": "85.0"}, {"name": "桑蚕丝", "pct": "15.0"}]}
        ]

        # 1. TC-009: DIRECT_SKIN with safety_category=C -> 422 / 42209, master_status stays DRAFT
        r_c = await client.post(
            "/api/v1/products/SPU-2026AW-091/compliance-validate",
            json={
                "exec_standard": "GB/T 18132-2016",
                "safety_category": "C",
                "fabric_composition_json": valid_comp,
                "standard_title": "桑蚕丝绵羊毛打底衫",
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_c.status_code == 422
        assert r_c.json()["code"] == 42209

        # 2. Deprecated standard -> 422 / 42209 with recommended_replacement
        r_dep = await client.post(
            "/api/v1/products/SPU-2026AW-091/compliance-validate",
            json={
                "exec_standard": "GB/T 2664-2009",
                "safety_category": "B",
                "fabric_composition_json": valid_comp,
                "standard_title": "桑蚕丝绵羊毛打底衫",
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_dep.status_code == 422
        assert r_dep.json()["code"] == 42209
        assert r_dep.json()["data"]["recommended_replacement"] == "GB/T 2664-2017"

        # 3. IMPORTED missing customs_decl_url -> 422 / 42209
        r_imp = await client.post(
            "/api/v1/products/SPU-2026AW-IMP/compliance-validate",
            json={
                "exec_standard": "GB/T 2664-2017",
                "safety_category": "B",
                "fabric_composition_json": valid_comp,
                "standard_title": "桑蚕丝绵羊毛双面呢大衣",
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_imp.status_code == 422
        assert r_imp.json()["code"] == 42209

        # 4. TC-010A: Composition sums to 95.0% -> 422 / 42210
        r_95 = await client.post(
            "/api/v1/products/SPU-2026AW-091/compliance-validate",
            json={
                "exec_standard": "GB/T 2664-2017",
                "safety_category": "B",
                "fabric_composition_json": [
                    {"part": "面料", "fibers": [{"name": "绵羊毛", "pct": "85.0"}, {"name": "桑蚕丝", "pct": "10.0"}]}
                ],
                "standard_title": "桑蚕丝绵羊毛打底衫",
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_95.status_code == 422
        assert r_95.json()["code"] == 42210

        # 5. TC-010B: Valid composition but title claims unverified 山羊绒 -> 422 / 42210
        r_fake = await client.post(
            "/api/v1/products/SPU-2026AW-091/compliance-validate",
            json={
                "exec_standard": "GB/T 2664-2017",
                "safety_category": "B",
                "fabric_composition_json": valid_comp,
                "standard_title": "奢华山羊绒双面呢大衣",
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_fake.status_code == 422
        assert r_fake.json()["code"] == 42210
        assert "山羊绒" in r_fake.json()["data"]["unverified_material_words"]

        # 6. OCR hangtag text disagrees with entered composition -> 422 / 42210
        r_ocr_diff = await client.post(
            "/api/v1/products/SPU-2026AW-091/compliance-validate",
            json={
                "exec_standard": "GB/T 2664-2017",
                "safety_category": "B",
                "fabric_composition_json": valid_comp,
                "standard_title": "桑蚕丝绵羊毛大衣",
                "hangtag_img_url": "https://oss/hangtag-091.jpg",
                "hangtag_ocr_text": "面料：绵羊毛100%",
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_ocr_diff.status_code == 422
        assert r_ocr_diff.json()["code"] == 42210
        assert len(r_ocr_diff.json()["data"]["ocr_diff_warnings"]) >= 1

        # Confirm SPU stayed DRAFT untouched after all failed attempts
        spu_check = (
            await rolled_back_session.execute(
                select(ProdSpuMaster).where(ProdSpuMaster.spu_code == "SPU-2026AW-091")
            )
        ).scalar_one()
        assert spu_check.master_status == "DRAFT"

        # 7. Happy path with matching hangtag OCR -> VALIDATED_ACTIVE + audit log
        r_pass = await client.post(
            "/api/v1/products/SPU-2026AW-091/compliance-validate",
            json={
                "exec_standard": "GB/T 2664-2017",
                "safety_category": "B",
                "qc_report_url": "https://oss/qc-091.pdf",
                "hangtag_img_url": "https://oss/hangtag-091.jpg",
                "hangtag_ocr_text": "面料：绵羊毛85% 桑蚕丝15%",
                "fabric_composition_json": valid_comp,
                "standard_title": "桑蚕丝绵羊毛修身打底衫",
                "version": 1,
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_pass.status_code == 200
        pass_data = r_pass.json()["data"]
        assert pass_data["std_check_status"] == "PASS"
        assert pass_data["comp_check_status"] == "PASS"
        assert pass_data["master_status"] == "VALIDATED_ACTIVE"
        assert pass_data["degraded_to_manual"] is False
        assert pass_data["new_version"] == 2

        audit_actions = (
            await rolled_back_session.execute(
                select(GovAuditLog.action_code).where(GovAuditLog.entity_id == "SPU-2026AW-091")
            )
        ).scalars().all()
        assert "SPU_COMPLIANCE_VALIDATED" in audit_actions

        # 8. Slow OCR provider timeout -> cleanly degrades to manual checklist (NEVER blocks!)
        class _TimeoutProvider:
            async def extract_text(self, _url: str) -> str:
                await asyncio.sleep(0.5)
                return ""

        monkeypatch.setattr(
            "app.services.product_service.OcrComplianceEngine",
            lambda: OcrComplianceEngine(provider=_TimeoutProvider(), timeout_sec=0.05),
        )
        r_degraded = await client.post(
            "/api/v1/products/SPU-2026AW-IMP/compliance-validate",
            json={
                "exec_standard": "GB/T 2664-2017",
                "safety_category": "B",
                "customs_decl_url": "https://oss/customs-imp.pdf",
                "hangtag_img_url": "https://oss/hangtag-imp.jpg",
                "fabric_composition_json": valid_comp,
                "standard_title": "桑蚕丝绵羊毛进口双面呢大衣",
                "manual_confirm": True,
            },
            headers={"Authorization": f"Bearer {_tok(prod_spec)}", IDEMPOTENCY_HEADER: str(uuid.uuid4())},
        )
        assert r_degraded.status_code == 200
        deg_data = r_degraded.json()["data"]
        assert deg_data["degraded_to_manual"] is True
        assert len(deg_data["manual_checklist"]) >= 3
        assert deg_data["master_status"] == "VALIDATED_ACTIVE"
