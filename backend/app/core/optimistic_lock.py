"""Optimistic lock `version` controller & structured HTTP 409 / 40901 conflict helpers."""

from __future__ import annotations

from typing import Any, TypeVar

from fastapi import status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot
from app.core.desensitize import get_active_user_ctx, strip_sensitive_fields
from app.core.exceptions import BizError, ErrorCode
from app.models.base import Base

ModelT = TypeVar("ModelT", bound=Base)

DEFAULT_CONFLICT_MESSAGE = "记录已被他人更新，请刷新获取最新状态后再操作"


def _sanitize_latest_record(latest_record: Any | None) -> dict[str, Any] | None:
    if latest_record is None:
        return None
    snapshot = serialize_audit_snapshot(latest_record)
    stripped = strip_sensitive_fields(snapshot, get_active_user_ctx())
    assert isinstance(stripped, dict)
    return stripped


class OptimisticLockConflictError(BizError):
    """Structured HTTP 409 / 40901 conflict exception aligned with DEV-005 <OptimisticConflictModal>."""

    def __init__(
        self,
        *,
        entity_type: str,
        entity_id: str | int,
        expected_version: int,
        current_version: int,
        latest_record: Any | None = None,
        message: str = DEFAULT_CONFLICT_MESSAGE,
    ) -> None:
        sanitized = _sanitize_latest_record(latest_record)
        super().__init__(
            code=ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
            message=message,
            http_status=status.HTTP_409_CONFLICT,
            data={
                "entity_type": entity_type,
                "entity_id": str(entity_id),
                "expected_version": expected_version,
                "current_version": current_version,
                "new_version": current_version,
                "latest_record": sanitized,
            },
        )
        self.expected_version = expected_version
        self.current_version = current_version
        self.new_version = current_version


def assert_version_match(
    entity: Any,
    expected_version: int,
    *,
    entity_type: str | None = None,
    entity_id: str | int | None = None,
    latest_record: Any | None = None,
    message: str = DEFAULT_CONFLICT_MESSAGE,
) -> None:
    """Assert loaded entity's `version` equals `expected_version`, else raise HTTP 409 / 40901."""
    if not hasattr(entity, "version"):
        raise ValueError(f"Entity {type(entity)!r} does not define optimistic lock column `version`")

    actual_version = int(entity.version)
    if actual_version != expected_version:
        resolved_type = entity_type or str(getattr(entity, "__tablename__", type(entity).__name__))
        resolved_id = entity_id if entity_id is not None else getattr(entity, "id", "")
        raise OptimisticLockConflictError(
            entity_type=resolved_type,
            entity_id=resolved_id,
            expected_version=expected_version,
            current_version=actual_version,
            latest_record=latest_record if latest_record is not None else entity,
            message=message,
        )


async def update_with_version(
    session: AsyncSession,
    model_cls: type[ModelT],
    *,
    entity_id: Any,
    expected_version: int,
    values: dict[str, Any],
    id_column: str = "id",
    updated_by: int | None = None,
    fetch_latest: bool = True,
    message: str = DEFAULT_CONFLICT_MESSAGE,
) -> ModelT | None:
    """Atomically execute `UPDATE ... SET version = version + 1 WHERE id = :id AND version = :v`.

    Returns:
        Updated ORM instance when the version matched and 1 row was updated.
        `None` when no record exists for `entity_id`.

    Raises:
        OptimisticLockConflictError (HTTP 409 / 40901): when the record exists with a newer version.
    """
    id_col = getattr(model_cls, id_column)
    version_col = model_cls.version  # type: ignore[attr-defined]

    update_values: dict[str, Any] = {
        k: v for k, v in values.items() if k not in ("id", "version", "created_at", "created_by")
    }
    update_values["version"] = version_col + 1
    if hasattr(model_cls, "updated_at"):
        update_values["updated_at"] = func.now()
    if updated_by is not None and hasattr(model_cls, "updated_by"):
        update_values["updated_by"] = updated_by

    stmt = (
        update(model_cls)
        .where(id_col == entity_id, version_col == expected_version)
        .values(**update_values)
        .returning(model_cls)
        .execution_options(synchronize_session="fetch")
    )
    updated_row = (await session.execute(stmt)).scalar_one_or_none()
    if updated_row is not None:
        return updated_row

    current_row = (
        await session.execute(select(model_cls).where(id_col == entity_id))
    ).scalar_one_or_none()
    if current_row is None:
        return None

    actual_version = int(current_row.version)  # type: ignore[attr-defined]
    raise OptimisticLockConflictError(
        entity_type=str(model_cls.__tablename__),
        entity_id=str(entity_id),
        expected_version=expected_version,
        current_version=actual_version,
        latest_record=current_row if fetch_latest else None,
        message=message,
    )
