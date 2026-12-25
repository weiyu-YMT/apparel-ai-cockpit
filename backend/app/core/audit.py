"""Immutable transactional audit trail utilities writing to `gov_audit_log` (REQ-001/005/030)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.desensitize import get_active_user_ctx
from app.core.logging import get_trace_id
from app.models.governance import GovAuditLog
from app.schemas.common import to_shanghai_iso

# Sensitive auth/credential keys physically stripped from all audit snapshots (Spec 03 L993)
AUDIT_REDACTED_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "password_hash",
        "mobile_cipher",
        "secret",
        "jwt_secret_key",
        "access_token",
        "refresh_token",
        "api_key",
        "llm_api_key",
        "s3_secret_key",
        "s3_raw_writer_secret_key",
        "wecom_webhook_key",
    }
)


def _serialize_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return to_shanghai_iso(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Enum):
        return _serialize_value(value.value)
    if isinstance(value, dict):
        return {
            str(k): _serialize_value(v)
            for k, v in value.items()
            if str(k).lower() not in AUDIT_REDACTED_KEYS
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_serialize_value(item) for item in value]
    if isinstance(value, BaseModel):
        return _serialize_value(value.model_dump(mode="python"))
    if is_dataclass(value) and not isinstance(value, type):
        return _serialize_value(asdict(value))
    return str(value)


def serialize_audit_snapshot(obj: Any) -> dict[str, Any]:
    """Serialize ORM entity, Pydantic model, dataclass, or dict into a clean JSONB audit snapshot.

    - Preserves `Decimal` as exact decimal string (zero float precision loss).
    - Formats `datetime` as Asia/Shanghai ISO-8601 (`+08:00`).
    - Strips all keys in `AUDIT_REDACTED_KEYS` (`password_hash`, `mobile_cipher`, secrets).
    """
    if obj is None:
        return {}

    if isinstance(obj, dict):
        result = _serialize_value(obj)
        assert isinstance(result, dict)
        return result

    if isinstance(obj, BaseModel):
        result = _serialize_value(obj.model_dump(mode="python"))
        assert isinstance(result, dict)
        return result

    if is_dataclass(obj) and not isinstance(obj, type):
        result = _serialize_value(asdict(obj))
        assert isinstance(result, dict)
        return result

    if hasattr(obj, "__table__"):
        mapper = sa_inspect(type(obj)).mapper
        raw_dict: dict[str, Any] = {}
        for attr in mapper.column_attrs:
            col_key = attr.key
            if col_key.lower() in AUDIT_REDACTED_KEYS:
                continue
            raw_dict[col_key] = _serialize_value(getattr(obj, col_key))
        return raw_dict

    raise TypeError(f"Unsupported object type for audit snapshot serialization: {type(obj)!r}")


def _resolve_operator_identity(
    user_ctx: Any | None,
    operator_id: int | None,
    operator_name_role: str | None,
) -> tuple[int, str]:
    ctx = user_ctx if user_ctx is not None else get_active_user_ctx()
    resolved_id = operator_id
    resolved_label = operator_name_role

    if ctx is not None:
        if resolved_id is None and hasattr(ctx, "user_id"):
            resolved_id = int(ctx.user_id)
        if resolved_label is None:
            name = getattr(ctx, "real_name", None) or getattr(ctx, "username", "user")
            roles = getattr(ctx, "roles", ())
            resolved_label = f"{name}({','.join(str(r) for r in roles)})"

    if resolved_id is None:
        resolved_id = 0
    if not resolved_label:
        resolved_label = "system"
    return resolved_id, resolved_label[:128]


async def write_audit_log(
    session: AsyncSession,
    *,
    module_code: str,
    action_code: str,
    entity_type: str,
    entity_id: str | int,
    before_snapshot: Any = None,
    after_snapshot: Any = None,
    user_ctx: Any | None = None,
    operator_id: int | None = None,
    operator_name_role: str | None = None,
    client_ip: str = "",
    trace_id: str | None = None,
    flush: bool = True,
) -> GovAuditLog:
    """Append an immutable `gov_audit_log` row inside the caller's exact DB transaction.

    Intentionally NEVER calls `session.commit()` so business write + audit log commit or
    roll back atomically together.
    """
    op_id, op_label = _resolve_operator_identity(user_ctx, operator_id, operator_name_role)
    audit_row = GovAuditLog(
        trace_id=(trace_id or get_trace_id())[:64],
        module_code=module_code[:32],
        action_code=action_code[:64],
        entity_type=entity_type[:32],
        entity_id=str(entity_id)[:64],
        before_snapshot_json=serialize_audit_snapshot(before_snapshot),
        after_snapshot_json=serialize_audit_snapshot(after_snapshot),
        operator_id=op_id,
        operator_name_role=op_label,
        client_ip=client_ip[:48],
    )
    session.add(audit_row)
    if flush:
        await session.flush()
    return audit_row


class AuditMutationContext:
    """Mutable handle yielded by `audit_mutation()` for recording post-mutation state."""

    def __init__(self, entity_id: str | int, before_snapshot: dict[str, Any]) -> None:
        self.entity_id: str = str(entity_id)
        self.before_snapshot: dict[str, Any] = before_snapshot
        self.after_snapshot: dict[str, Any] = {}
        self.audit_row: GovAuditLog | None = None

    def set_entity_id(self, entity_id: str | int) -> None:
        self.entity_id = str(entity_id)

    def set_after(self, after_obj: Any) -> None:
        self.after_snapshot = serialize_audit_snapshot(after_obj)


@asynccontextmanager
async def audit_mutation(
    session: AsyncSession,
    *,
    module_code: str,
    action_code: str,
    entity_type: str,
    entity_id: str | int,
    before_obj: Any = None,
    user_ctx: Any | None = None,
    operator_id: int | None = None,
    operator_name_role: str | None = None,
    client_ip: str = "",
) -> AsyncIterator[AuditMutationContext]:
    """Same-transaction context manager capturing before/after snapshots into `gov_audit_log`.

    If an exception escapes the `async with` block, no audit log is flushed and the caller's
    transaction rollback leaves zero orphaned audit rows.
    """
    ctx = AuditMutationContext(
        entity_id=entity_id,
        before_snapshot=serialize_audit_snapshot(before_obj),
    )
    yield ctx
    ctx.audit_row = await write_audit_log(
        session,
        module_code=module_code,
        action_code=action_code,
        entity_type=entity_type,
        entity_id=ctx.entity_id,
        before_snapshot=ctx.before_snapshot,
        after_snapshot=ctx.after_snapshot,
        user_ctx=user_ctx,
        operator_id=operator_id,
        operator_name_role=operator_name_role,
        client_ip=client_ip,
        flush=True,
    )
