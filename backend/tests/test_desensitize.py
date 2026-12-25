"""Unit tests for RULE-036 physical cost-field stripping & privacy masking (TC-001 redline)."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel

from app.core.desensitize import (
    COST_SENSITIVE_KEYS,
    SimpleUserContext,
    can_view_cost,
    mask_phone_numbers,
    strip_sensitive_fields,
)


def _sample_spu_and_po_payload() -> dict[str, Any]:
    """Mirrors Spec 04 TC-001 fixture (SPU-2026AW-088 with sentinel unit_cost_price=320.00)."""
    return {
        "spu_code": "SPU-2026AW-088",
        "title": "桑蚕丝羊毛双面呢大衣",
        "tag_price": "1999.00",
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
        "skus": [
            {
                "sku_code": "SKU-2026AW-088-C01-M",
                "retail_price": "1299.00",
                "unit_cost_price": "320.00",
                "nested_supplier": {
                    "supplier_code": "SUP-HZ-019",
                    "settlement_terms_json": {"bank": "ICBC"},
                    "deduction_amount": "500.00",
                },
            }
        ],
    }


class _SampleCostDto(BaseModel):
    spu_code: str
    retail_price: Decimal
    unit_cost_price: Decimal
    total_order_amount: Decimal
    settlement_terms_json: dict[str, Any]


@pytest.mark.unit
@pytest.mark.parametrize(
    "user_ctx",
    [
        SimpleUserContext(user_id=2005, dept_code="VISUAL", roles=("ROLE_DESIGNER",)),
        SimpleUserContext(user_id=2006, dept_code="CS", roles=("ROLE_CS_SPEC",)),
        SimpleUserContext(user_id=2008, dept_code="OPS", roles=("ROLE_OPS_CHANNEL",)),
        SimpleUserContext(user_id=2009, dept_code="PROD", roles=("ROLE_DATA_SPEC",)),
        SimpleUserContext(user_id=3002, dept_code="VISUAL", roles=("ROLE_DEPT_HEAD",)),
        SimpleUserContext(user_id=3003, dept_code="OPS", roles=("ROLE_DEPT_HEAD",)),
        SimpleUserContext(user_id=3004, dept_code="CS", roles=("ROLE_DEPT_HEAD",)),
        SimpleUserContext(user_id=4001, dept_code="OPS", roles=()),
        None,
    ],
)
def test_unauthorized_roles_physically_strip_all_cost_keys_and_sentinel(
    user_ctx: SimpleUserContext | None,
) -> None:
    """CI Gate #4 / TC-001: unauthorized responses physically strip all cost keys and '320.00'."""
    assert can_view_cost(user_ctx) is False

    stripped = strip_sensitive_fields(_sample_spu_and_po_payload(), user_ctx)
    assert stripped["spu_code"] == "SPU-2026AW-088"
    assert stripped["retail_price"] == "1299.00"
    assert stripped["skus"][0]["sku_code"] == "SKU-2026AW-088-C01-M"
    assert stripped["skus"][0]["nested_supplier"] == {"supplier_code": "SUP-HZ-019"}

    for sensitive_key in COST_SENSITIVE_KEYS:
        assert sensitive_key not in stripped
        assert sensitive_key not in stripped["skus"][0]
        assert sensitive_key not in stripped["skus"][0]["nested_supplier"]

    raw_json = json.dumps(stripped, ensure_ascii=False)
    for sensitive_key in COST_SENSITIVE_KEYS:
        assert re.search(rf'"{re.escape(sensitive_key)}"', raw_json) is None
    assert "320.00" not in raw_json
    assert "96000.00" not in raw_json


@pytest.mark.unit
@pytest.mark.parametrize(
    "user_ctx",
    [
        SimpleUserContext(user_id=2007, dept_code="PROC", roles=("ROLE_PROC_SPEC",)),
        SimpleUserContext(user_id=9001, dept_code="GM_OFFICE", roles=("ROLE_GM",)),
        SimpleUserContext(user_id=3005, dept_code="PROC", roles=("ROLE_DEPT_HEAD",)),
        SimpleUserContext(user_id=3001, dept_code="PROD", roles=("ROLE_DEPT_HEAD",)),
        SimpleUserContext(
            user_id=2010, dept_code="OPS", roles=("ROLE_OPS_CHANNEL", "ROLE_PROC_SPEC")
        ),
    ],
)
def test_authorized_roles_preserve_cost_fields(user_ctx: SimpleUserContext) -> None:
    """Authorized roles retain all procurement cost and settlement fields intact."""
    assert can_view_cost(user_ctx) is True

    payload = _sample_spu_and_po_payload()
    result = strip_sensitive_fields(payload, user_ctx)
    assert result["unit_cost_price"] == "320.00"
    assert result["total_order_amount"] == "96000.00"
    assert result["settlement_terms_json"] == {"net_days": 30, "deposit_pct": 30}
    assert result["skus"][0]["unit_cost_price"] == "320.00"


@pytest.mark.unit
def test_strip_sensitive_fields_handles_pydantic_model() -> None:
    """Pydantic v2 DTO models are converted and physically stripped for unauthorized users."""
    dto = _SampleCostDto(
        spu_code="SPU-2026AW-088",
        retail_price=Decimal("1299.00"),
        unit_cost_price=Decimal("320.00"),
        total_order_amount=Decimal("96000.00"),
        settlement_terms_json={"net_days": 30},
    )
    designer = SimpleUserContext(user_id=2005, dept_code="VISUAL", roles=("ROLE_DESIGNER",))
    stripped = strip_sensitive_fields(dto, designer)
    assert stripped == {"spu_code": "SPU-2026AW-088", "retail_price": "1299.00"}


@pytest.mark.unit
def test_mask_phone_numbers_redacts_cn_mobile() -> None:
    """RULE-036 privacy helper masks 11-digit mainland China mobile numbers."""
    text = "买家电话13812345678，备用19987654321，订单号2026122400001234"
    masked = mask_phone_numbers(text)
    assert "138****5678" in masked
    assert "199****4321" in masked
    assert "13812345678" not in masked
    assert "2026122400001234" in masked
