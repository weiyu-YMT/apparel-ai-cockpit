"""RULE-036 physical cost-field stripping & customer privacy masking utilities.

Enforces GEMINI.md Redline #1 & Spec 07 Ch3.2:
- Only ROLE_PROC_SPEC, ROLE_GM, and ROLE_DEPT_HEAD (dept_code in PROC/PROD) may view
  procurement cost and supplier settlement fields.
- For all other roles, sensitive keys MUST be physically removed from DTOs/dicts prior
  to JSON serialization (never set to None or hidden only in frontend).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel

COST_AUTHORIZED_ROLES: frozenset[str] = frozenset({"ROLE_PROC_SPEC", "ROLE_GM"})
COST_AUTHORIZED_HEAD_DEPTS: frozenset[str] = frozenset({"PROC", "PROD"})

# Union of GEMINI.md / Spec 07 exact DB/DTO keys (6) + Spec 01 RULE-036 aliases (3)
COST_SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "unit_cost_price",
        "total_order_amount",
        "hist_price_diff_rate",
        "coop_mode_snapshot",
        "settlement_terms_json",
        "deduction_amount",
        # Defensive aliases referenced in Spec 01 RULE-036
        "cost_price",
        "supplier_quote",
        "rebate_terms",
    }
)

_CN_MOBILE_RE = re.compile(r"(?<!\d)(1[3-9]\d)(\d{4})(\d{4})(?!\d)")


class UserContextProtocol(Protocol):
    """Minimal user security context contract consumed by RULE-036 helpers."""

    @property
    def roles(self) -> Sequence[str]: ...

    @property
    def dept_code(self) -> str: ...


@dataclass(frozen=True, slots=True)
class SimpleUserContext:
    """Lightweight immutable user context used in tests and middleware stubs."""

    user_id: int
    dept_code: str
    roles: tuple[str, ...] = ()


def can_view_cost(user_ctx: UserContextProtocol | None) -> bool:
    """Return True iff user_ctx holds a role authorized to view procurement cost fields."""
    if user_ctx is None:
        return False
    role_set = set(user_ctx.roles)
    if role_set & COST_AUTHORIZED_ROLES:
        return True
    return (
        "ROLE_DEPT_HEAD" in role_set
        and user_ctx.dept_code in COST_AUTHORIZED_HEAD_DEPTS
    )


def strip_sensitive_fields(payload: Any, user_ctx: UserContextProtocol | None) -> Any:
    """Recursively remove COST_SENSITIVE_KEYS from payloads for unauthorized roles.

    Supports Pydantic BaseModel instances (converted via model_dump(mode="json")),
    dicts, lists, and tuples. Preserves original payload untouched for authorized users.
    """
    if can_view_cost(user_ctx):
        return payload
    if isinstance(payload, BaseModel):
        return strip_sensitive_fields(payload.model_dump(mode="json"), user_ctx)
    if isinstance(payload, dict):
        return {
            key: strip_sensitive_fields(val, user_ctx)
            for key, val in payload.items()
            if key not in COST_SENSITIVE_KEYS
        }
    if isinstance(payload, list):
        return [strip_sensitive_fields(item, user_ctx) for item in payload]
    if isinstance(payload, tuple):
        return tuple(strip_sensitive_fields(item, user_ctx) for item in payload)
    return payload


def mask_phone_numbers(text: str) -> str:
    """Mask mainland China 11-digit mobile numbers as `138****1234` (RULE-036)."""
    return _CN_MOBILE_RE.sub(r"\1****\3", text)
