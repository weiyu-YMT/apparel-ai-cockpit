"""Unified API response envelope, pagination, Decimal and timezone helpers (Spec 02)."""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.core.logging import SHANGHAI_TZ, get_trace_id

T = TypeVar("T")

_TWO_PLACES = Decimal("0.01")


def quantize_money(value: Decimal) -> Decimal:
    """Round monetary/rate Decimal strictly to 2 decimal places (never use float)."""
    return value.quantize(_TWO_PLACES, rounding=ROUND_HALF_UP)


def to_shanghai_iso(dt: datetime) -> str:
    """Convert any datetime to ISO-8601 Asia/Shanghai (+08:00) string."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ).isoformat(timespec="seconds")
    return dt.astimezone(SHANGHAI_TZ).isoformat(timespec="seconds")


class ApiResponse(BaseModel, Generic[T]):
    """Spec 02 unified REST JSON response envelope."""

    model_config = ConfigDict(populate_by_name=True)

    code: int = Field(default=0, description="业务状态码：0表示成功，其余为5位业务错误码")
    message: str = Field(default="OK", description="执行结果可读提示文案")
    trace_id: str = Field(default_factory=get_trace_id, description="全链路审计追踪ID (req-<12hex>)")
    data: T | None = Field(default=None, description="业务负载对象")


class PaginationParams(BaseModel):
    """Spec 02 standard pagination & sorting query parameters."""

    page: int = Field(default=1, ge=1, description="页码（从1开始）")
    page_size: int = Field(default=20, ge=1, le=100, description="每页条数（默认20，最大100）")
    sort_by: str | None = Field(default=None, description="排序字段名")
    sort_order: Literal["asc", "desc"] = Field(default="desc", description="排序方向")


class PaginatedData(BaseModel, Generic[T]):
    """Standard paginated collection payload aligned with Spec 02 (total, page, page_size, records)."""

    total: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
    records: list[T] = Field(default_factory=list)
