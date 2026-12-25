"""End-to-end HTTP tests for two-layer RULE-036 physical cost-field stripping (Pydantic + ASGI)."""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.desensitize import (
    COST_SENSITIVE_KEYS,
    DesensitizedBaseModel,
    SimpleUserContext,
    use_user_context,
)
from app.core.security import RoleCode, UserContext, build_user_context, create_access_token, get_current_user
from app.main import create_app
from app.models.governance import SysUser
from app.schemas.common import ApiResponse


class _ProbeCostDto(DesensitizedBaseModel):
    spu_code: str
    retail_price: str
    unit_cost_price: str
    total_order_amount: str
    hist_price_diff_rate: str
    coop_mode_snapshot: str
    settlement_terms_json: dict[str, Any]
    deduction_amount: str
    cost_price: str
    supplier_quote: str
    rebate_terms: str


def _tc001_raw_payload() -> dict[str, Any]:
    return {
        "spu_code": "SPU-2026AW-088",
        "retail_price": "1299.00",
        "unit_cost_price": "320.00",
        "total_order_amount": "96000.00",
        "hist_price_diff_rate": "12.50",
        "coop_mode_snapshot": "FOB",
        "settlement_terms_json": {"net_days": 30, "deposit_pct": 30},
        "deduction_amount": "1500.00",
        "cost_price": "320.00",
        "supplier_quote": "320.00",
        "rebate_terms": "annual_3pct",
        "nested": [{"sku_code": "SKU-2026AW-088-C01-M", "unit_cost_price": "320.00"}],
    }


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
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


@pytest.mark.unit
def test_layer1_desensitized_base_model_fail_closed_and_role_aware() -> None:
    """Layer 1 Pydantic v2 model strips cost keys when unauthenticated or unauthorized."""
    dto = _ProbeCostDto(
        spu_code="SPU-2026AW-088",
        retail_price=str(Decimal("1299.00")),
        unit_cost_price=str(Decimal("320.00")),
        total_order_amount="96000.00",
        hist_price_diff_rate="12.50",
        coop_mode_snapshot="FOB",
        settlement_terms_json={"net_days": 30},
        deduction_amount="1500.00",
        cost_price="320.00",
        supplier_quote="320.00",
        rebate_terms="annual_3pct",
    )

    # No active ContextVar user -> fail-closed
    dumped_anon = dto.model_dump()
    assert dumped_anon == {"spu_code": "SPU-2026AW-088", "retail_price": "1299.00"}

    # Unauthorized designer -> physically stripped
    with use_user_context(SimpleUserContext(user_id=2005, dept_code="VISUAL", roles=("ROLE_DESIGNER",))):
        dumped_designer = dto.model_dump()
    assert dumped_designer == {"spu_code": "SPU-2026AW-088", "retail_price": "1299.00"}

    # Authorized GM -> preserved intact
    with use_user_context(SimpleUserContext(user_id=9001, dept_code="GM_OFFICE", roles=("ROLE_GM",))):
        dumped_gm = dto.model_dump()
    assert dumped_gm["unit_cost_price"] == "320.00"
    assert dumped_gm["settlement_terms_json"] == {"net_days": 30}


ROLE_COST_HTTP_CASES: list[tuple[str, str, str, bool]] = [
    # Unauthorized roles (must physically strip ALL 9 keys & "320.00" sentinel)
    (RoleCode.ROLE_DESIGNER.value, "VISUAL", "EMPLOYEE", False),
    (RoleCode.ROLE_CS_SPEC.value, "CS", "EMPLOYEE", False),
    (RoleCode.ROLE_OPS_CHANNEL.value, "OPS", "EMPLOYEE", False),
    (RoleCode.ROLE_DATA_SPEC.value, "OPS", "EMPLOYEE", False),
    (RoleCode.ROLE_ASSET_SPEC.value, "VISUAL", "EMPLOYEE", False),
    (RoleCode.ROLE_LISTING_SPEC.value, "VISUAL", "EMPLOYEE", False),
    (RoleCode.ROLE_PROD_SPEC.value, "PROD", "EMPLOYEE", False),
    (RoleCode.ROLE_WAREHOUSE_QC.value, "WAREHOUSE", "EMPLOYEE", False),
    (RoleCode.ROLE_COMPLIANCE.value, "COMPLIANCE", "MANAGEMENT", False),
    (RoleCode.ROLE_DEPT_HEAD.value, "VISUAL", "MANAGEMENT", False),
    (RoleCode.ROLE_DEPT_HEAD.value, "OPS", "MANAGEMENT", False),
    (RoleCode.ROLE_DEPT_HEAD.value, "CS", "MANAGEMENT", False),
    (RoleCode.ROLE_SYS_ADMIN.value, "IT", "ADMIN", False),
    # Authorized roles (must preserve cost & settlement fields)
    (RoleCode.ROLE_PROC_SPEC.value, "PROC", "EMPLOYEE", True),
    (RoleCode.ROLE_GM.value, "GM_OFFICE", "GM", True),
    (RoleCode.ROLE_DEPT_HEAD.value, "PROC", "MANAGEMENT", True),
    (RoleCode.ROLE_DEPT_HEAD.value, "PROD", "MANAGEMENT", True),
]


@pytest.mark.integration
@pytest.mark.parametrize(("role_code", "dept_code", "db_tier", "can_see_cost"), ROLE_COST_HTTP_CASES)
async def test_http_two_layer_desensitization_across_all_13_roles(
    db_session: AsyncSession,
    role_code: str,
    dept_code: str,
    db_tier: str,
    can_see_cost: bool,
) -> None:
    """E2E HTTP proof: BOTH DesensitizedBaseModel AND raw dict routes strip cost keys for non-cost roles."""
    user = SysUser(
        username=f"cost_{uuid.uuid4().hex[:10]}",
        real_name=f"成本测试-{role_code}",
        dept_code=dept_code,
        tier_level=db_tier,
        role_codes_json=[role_code],
    )
    db_session.add(user)
    await db_session.flush()
    token, _ = create_access_token(build_user_context(user))

    test_app = create_app()

    @test_app.get("/api/v1/_test/spu-dto")
    async def spu_dto_endpoint(
        _user: UserContext = Depends(get_current_user),
    ) -> ApiResponse[_ProbeCostDto]:
        return ApiResponse[_ProbeCostDto](
            data=_ProbeCostDto(
                spu_code="SPU-2026AW-088",
                retail_price="1299.00",
                unit_cost_price="320.00",
                total_order_amount="96000.00",
                hist_price_diff_rate="12.50",
                coop_mode_snapshot="FOB",
                settlement_terms_json={"net_days": 30},
                deduction_amount="1500.00",
                cost_price="320.00",
                supplier_quote="320.00",
                rebate_terms="annual_3pct",
            )
        )

    @test_app.get("/api/v1/_test/spu-raw-dict")
    async def spu_raw_dict_endpoint(
        _user: UserContext = Depends(get_current_user),
    ) -> dict[str, Any]:
        # Intentionally returns an unstripped raw dict to prove Layer 2 ASGI middleware catches it!
        return {"code": 0, "message": "OK", "trace_id": "req-rawprobe0001", "data": _tc001_raw_payload()}

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    test_app.dependency_overrides[get_db_session] = _override_db
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        for path in ("/api/v1/_test/spu-dto", "/api/v1/_test/spu-raw-dict"):
            resp = await client.get(path, headers={"Authorization": f"Bearer {token}"})
            assert resp.status_code == 200, resp.text
            raw_text = resp.text
            body = resp.json()
            assert body["data"]["spu_code"] == "SPU-2026AW-088"
            assert body["data"]["retail_price"] == "1299.00"
            assert int(resp.headers["content-length"]) == len(resp.content)

            if can_see_cost:
                assert body["data"]["unit_cost_price"] == "320.00"
                assert body["data"]["total_order_amount"] == "96000.00"
                assert body["data"]["settlement_terms_json"]["net_days"] == 30
            else:
                for key in COST_SENSITIVE_KEYS:
                    assert key not in body["data"]
                    assert re.search(rf'"{re.escape(key)}"', raw_text) is None
                assert "320.00" not in raw_text
                assert "96000.00" not in raw_text
