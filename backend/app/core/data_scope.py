"""SQLAlchemy 2.0 row-level DataScope query filter injectors (REQ-001 / TBD-005)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol, TypeVar

from sqlalchemy import Select, false, or_
from sqlalchemy.sql.elements import ColumnElement

from app.models.governance import GovAlertTicket
from app.models.procurement import ProcPurchaseOrder

T = TypeVar("T", bound=tuple[Any, ...])

# Authoritative bridge between sys_user.dept_code and cfg_check_rule_dict / gov_alert_ticket dept_name
DEPT_CODE_TO_NAME: dict[str, str] = {
    "PROD": "商品组",
    "VISUAL": "视觉组",
    "OPS": "运营组",
    "PROC": "采购组",
    "CS": "客服组",
    "WAREHOUSE": "仓配组",
    "COMPLIANCE": "合规风控",
    "GM_OFFICE": "总经办",
    "IT": "IT运维",
}

FIVE_BIZ_DEPT_CODE_TO_NAME: dict[str, str] = {
    "PROD": "商品组",
    "VISUAL": "视觉组",
    "OPS": "运营组",
    "PROC": "采购组",
    "CS": "客服组",
}

DEPT_NAME_TO_CODE: dict[str, str] = {v: k for k, v in DEPT_CODE_TO_NAME.items()}

DEPT_HEAD_NOTIFY_LABEL: dict[str, str] = {
    "PROD": "商品主管",
    "VISUAL": "视觉主管",
    "OPS": "运营主管",
    "PROC": "采购主管",
    "CS": "客服主管",
}

_FULL_DEPT_SCOPE_ROLES: frozenset[str] = frozenset(
    {"ROLE_GM", "ROLE_SYS_ADMIN", "ROLE_COMPLIANCE", "ROLE_DATA_SPEC"}
)
_FULL_ALERT_SCOPE_ROLES: frozenset[str] = frozenset(
    {"ROLE_GM", "ROLE_COMPLIANCE", "ROLE_SYS_ADMIN"}
)
_FULL_CHANNEL_SCOPE_ROLES: frozenset[str] = frozenset(
    {"ROLE_GM", "ROLE_COMPLIANCE", "ROLE_DATA_SPEC", "ROLE_SYS_ADMIN"}
)


class DataScopeContextProtocol(Protocol):
    """Minimal security context interface required by SQLAlchemy DataScope filters."""

    @property
    def user_id(self) -> int: ...

    @property
    def dept_code(self) -> str: ...

    @property
    def roles(self) -> Sequence[str]: ...

    @property
    def managed_channels(self) -> Sequence[str]: ...


def dept_code_to_name(dept_code: str) -> str:
    """Resolve Chinese department display name from English sys_user.dept_code."""
    return DEPT_CODE_TO_NAME.get(dept_code, dept_code)


def apply_dept_scope(
    stmt: Select[T],
    dept_col: ColumnElement[Any],
    user_ctx: DataScopeContextProtocol,
    *,
    use_chinese_name: bool = False,
) -> Select[T]:
    """Restrict query to user's department unless user holds a global-scope role."""
    role_set = set(user_ctx.roles)
    if role_set & _FULL_DEPT_SCOPE_ROLES:
        return stmt

    if use_chinese_name:
        target = FIVE_BIZ_DEPT_CODE_TO_NAME.get(user_ctx.dept_code)
        if not target:
            return stmt.where(false())
        return stmt.where(dept_col == target)

    if not user_ctx.dept_code:
        return stmt.where(false())
    return stmt.where(dept_col == user_ctx.dept_code)


def apply_channel_scope(
    stmt: Select[T],
    channel_col: ColumnElement[Any],
    user_ctx: DataScopeContextProtocol,
) -> Select[T]:
    """Restrict channel-scoped tables by `managed_channels_json` (fail-closed for ROLE_OPS_CHANNEL)."""
    role_set = set(user_ctx.roles)
    if role_set & _FULL_CHANNEL_SCOPE_ROLES:
        return stmt

    channels = [ch for ch in user_ctx.managed_channels if ch]
    if "ALL" in channels:
        return stmt

    if "ROLE_DEPT_HEAD" in role_set:
        if channels:
            return stmt.where(channel_col.in_(channels))
        return stmt

    if "ROLE_OPS_CHANNEL" in role_set:
        if not channels:
            # Strict fail-closed: channel operator with no assigned channels sees 0 rows
            return stmt.where(false())
        return stmt.where(channel_col.in_(channels))

    if channels:
        return stmt.where(channel_col.in_(channels))
    return stmt


def apply_alert_ticket_scope(
    stmt: Select[T],
    user_ctx: DataScopeContextProtocol,
) -> Select[T]:
    """Apply multi-role & cross-dept collaboration DataScope on `gov_alert_ticket` (TBD-005).

    - GM / Compliance / SysAdmin: full visibility across all 5 departments.
    - Dept Head: own department tickets + directly assigned/created + cross-dept tickets where
      `notify_roles_snapshot` notifies this department head (e.g., `采购主管`, `商品主管`).
    - Warehouse QC: directly assigned/created + tickets notifying `后道仓管` / `仓库`.
    - Specialists: tickets assigned to self OR created by self (supports cross-dept collab).
    """
    role_set = set(user_ctx.roles)
    if role_set & _FULL_ALERT_SCOPE_ROLES:
        return stmt

    predicates: list[ColumnElement[bool]] = [
        GovAlertTicket.assignee_user_id == user_ctx.user_id,
        GovAlertTicket.created_by == user_ctx.user_id,
    ]

    if "ROLE_DEPT_HEAD" in role_set:
        dept_cn = FIVE_BIZ_DEPT_CODE_TO_NAME.get(user_ctx.dept_code)
        if dept_cn:
            predicates.append(GovAlertTicket.dept_name == dept_cn)
        head_label = DEPT_HEAD_NOTIFY_LABEL.get(user_ctx.dept_code)
        if head_label:
            predicates.append(GovAlertTicket.notify_roles_snapshot.contains(head_label))

    if "ROLE_WAREHOUSE_QC" in role_set:
        predicates.append(GovAlertTicket.notify_roles_snapshot.contains("后道仓管"))
        predicates.append(GovAlertTicket.notify_roles_snapshot.contains("仓库"))

    return stmt.where(or_(*predicates))


def apply_purchase_order_scope(
    stmt: Select[T],
    user_ctx: DataScopeContextProtocol,
) -> Select[T]:
    """Apply strict procurement row-level DataScope on `proc_purchase_order` (RULE-036).

    - GM: all purchase orders.
    - PROC / PROD Dept Head: all purchase orders.
    - ROLE_PROC_SPEC: own purchase orders (`created_by == user_id`).
    - All other roles (incl. VISUAL/OPS/CS heads, designers, CS, SysAdmin): fail-closed 0 rows.
    """
    role_set = set(user_ctx.roles)
    if "ROLE_GM" in role_set:
        return stmt
    if "ROLE_DEPT_HEAD" in role_set and user_ctx.dept_code in ("PROC", "PROD"):
        return stmt
    if "ROLE_PROC_SPEC" in role_set:
        return stmt.where(ProcPurchaseOrder.created_by == user_ctx.user_id)
    return stmt.where(false())
