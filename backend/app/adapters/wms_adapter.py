"""Dual-channel WMS inbound reconciliation adapter (DEV-019 / Spec 07 SW-006 Redline #5).

Supports zero-cost `.xlsx`/`.csv` warehouse daily inbound/return sheet parsing with strict
row/column-level `ExcelRowError` reporting, plus clean OpenAPI extension hook.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import load_workbook

from app.adapters.base import ExternalAdapterMode
from app.core.config import Settings, get_settings
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.schemas.product import ExcelRowError

_WMS_HEADER_ALIASES: dict[str, str] = {
    "po_no": "po_no",
    "采购单号": "po_no",
    "sku_code": "sku_code",
    "sku编码": "sku_code",
    "sku": "sku_code",
    "ordered_qty": "ordered_qty",
    "采购下单数": "ordered_qty",
    "下单数量": "ordered_qty",
    "supplier_shipped_qty": "supplier_shipped_qty",
    "供应商发货数": "supplier_shipped_qty",
    "发货数": "supplier_shipped_qty",
    "warehouse_inbound_good_qty": "warehouse_inbound_good_qty",
    "入库良品数": "warehouse_inbound_good_qty",
    "良品入库": "warehouse_inbound_good_qty",
    "purchase_return_out_qty": "purchase_return_out_qty",
    "采退出库数": "purchase_return_out_qty",
    "采退数": "purchase_return_out_qty",
    "logistics_signed_at": "logistics_signed_at",
    "物流签收时间": "logistics_signed_at",
    "签收时间": "logistics_signed_at",
    "first_inbound_at": "first_inbound_at",
    "首次入库时间": "first_inbound_at",
    "入库时间": "first_inbound_at",
    "remark": "remark",
    "备注": "remark",
}


@dataclass(frozen=True, slots=True)
class WmsInboundRow:
    """Validated warehouse inbound & purchase-return row parsed from Excel/CSV."""

    po_no: str
    sku_code: str
    ordered_qty: int | None
    supplier_shipped_qty: int
    warehouse_inbound_good_qty: int
    purchase_return_out_qty: int
    logistics_signed_at: datetime | None
    first_inbound_at: datetime | None
    remark: str = ""


def _parse_dt(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=SHANGHAI_TZ) if raw.tzinfo is None else raw.astimezone(SHANGHAI_TZ)
    cleaned = str(raw).strip()
    if not cleaned:
        return None
    normalized = (
        cleaned.replace("/", "-").replace(" ", "T", 1)
        if (" " in cleaned and "T" not in cleaned)
        else cleaned
    )
    try:
        parsed = datetime.fromisoformat(normalized)
        return parsed.replace(tzinfo=SHANGHAI_TZ) if parsed.tzinfo is None else parsed.astimezone(SHANGHAI_TZ)
    except ValueError:
        return None


def _read_tabular_rows(file_bytes: bytes, filename: str) -> list[list[Any]]:
    lower_name = (filename or "").lower()
    if lower_name.endswith(".csv"):
        text_content = ""
        for enc in ("utf-8-sig", "utf-8", "gbk"):
            try:
                text_content = file_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if not text_content:
            raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "无法解码 WMS CSV 文件，请保存为 UTF-8 或标准 .xlsx")
        return [list(r) for r in csv.reader(io.StringIO(text_content))]

    try:
        wb = load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
        ws = wb.active
        if ws is None:
            raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "WMS Excel 文件不包含有效工作表")
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    except BizError:
        raise
    except Exception as exc:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"无法解析 WMS 出入库流水文件（支持 .xlsx / .csv）: {type(exc).__name__}",
        ) from exc


class WmsDualChannelAdapter:
    """SW-006 WMS adapter supporting Excel/CSV fallback parsing with row-level `ExcelRowError`."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    @property
    def mode(self) -> ExternalAdapterMode:
        return self._settings.ADAPTER_MODE_WMS

    def parse_inbound_sheet(self, file_bytes: bytes, filename: str) -> list[WmsInboundRow]:
        """Parse `.xlsx`/`.csv` warehouse inbound sheet; raises `422 / 42202` with `ExcelRowError[]`."""
        all_rows = _read_tabular_rows(file_bytes, filename)
        if len(all_rows) < 2:
            raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "WMS 出入库对账模板至少须包含表头与 1 行数据")

        raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
        col_map: dict[str, int] = {}
        for idx, hdr in enumerate(raw_headers):
            canonical = _WMS_HEADER_ALIASES.get(hdr.lower()) or _WMS_HEADER_ALIASES.get(hdr)
            if canonical:
                col_map[canonical] = idx

        required = ("po_no", "sku_code", "warehouse_inbound_good_qty")
        missing = [c for c in required if c not in col_map]
        if missing:
            raise BizError(
                ErrorCode.EXCEL_TEMPLATE_INVALID,
                f"WMS 出入库模板缺少必需列: {', '.join(missing)}",
                data={
                    "errors": [
                        ExcelRowError(
                            row_index=1,
                            column_name=col,
                            raw_value="",
                            error_msg=f"表头缺少必需列 {col}",
                        ).model_dump()
                        for col in missing
                    ]
                },
            )

        errors: list[ExcelRowError] = []
        parsed: list[WmsInboundRow] = []

        def _cell(row: list[Any], key: str) -> Any:
            pos = col_map.get(key)
            return row[pos] if (pos is not None and pos < len(row)) else None

        def _parse_int(row_idx: int, row: list[Any], key: str, *, default: int = 0) -> int:
            raw = _cell(row, key)
            if raw is None or str(raw).strip() == "":
                return default
            try:
                dec = Decimal(str(raw).strip())
                val = int(dec)
                if dec != Decimal(val) or val < 0:
                    raise ValueError("non-neg int required")
                return val
            except (InvalidOperation, ValueError):
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name=key,
                        raw_value=str(raw),
                        error_msg=f"{key} 必须为非负整数",
                    )
                )
                return default

        for row_idx, row in enumerate(all_rows[1:], start=2):
            if all(c is None or str(c).strip() == "" for c in row):
                continue

            po_no = str(_cell(row, "po_no") or "").strip().upper()
            if len(po_no) < 4:
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="po_no",
                        raw_value=po_no,
                        error_msg="采购单号 po_no 不能为空",
                    )
                )
                continue

            sku_code = str(_cell(row, "sku_code") or "").strip().upper()
            if len(sku_code) < 6:
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="sku_code",
                        raw_value=sku_code,
                        error_msg="SKU 编码格式无效",
                    )
                )
                continue

            raw_ord = _cell(row, "ordered_qty")
            ordered_q: int | None = None
            if raw_ord is not None and str(raw_ord).strip() != "":
                ordered_q = _parse_int(row_idx, row, "ordered_qty", default=0)
                if ordered_q <= 0:
                    errors.append(
                        ExcelRowError(
                            row_index=row_idx,
                            column_name="ordered_qty",
                            raw_value=str(raw_ord),
                            error_msg="采购下单数必须大于 0",
                        )
                    )

            ship_q = _parse_int(row_idx, row, "supplier_shipped_qty", default=0)
            good_q = _parse_int(row_idx, row, "warehouse_inbound_good_qty", default=0)
            ret_q = _parse_int(row_idx, row, "purchase_return_out_qty", default=0)

            raw_signed = _cell(row, "logistics_signed_at")
            signed_dt = _parse_dt(raw_signed)
            if raw_signed is not None and str(raw_signed).strip() != "" and signed_dt is None:
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="logistics_signed_at",
                        raw_value=str(raw_signed),
                        error_msg="物流签收时间格式非法（推荐 ISO-8601 或 YYYY-MM-DD HH:MM:SS）",
                    )
                )

            raw_inb = _cell(row, "first_inbound_at")
            inb_dt = _parse_dt(raw_inb)
            if raw_inb is not None and str(raw_inb).strip() != "" and inb_dt is None:
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="first_inbound_at",
                        raw_value=str(raw_inb),
                        error_msg="入库时间格式非法（推荐 ISO-8601 或 YYYY-MM-DD HH:MM:SS）",
                    )
                )

            parsed.append(
                WmsInboundRow(
                    po_no=po_no,
                    sku_code=sku_code,
                    ordered_qty=ordered_q,
                    supplier_shipped_qty=ship_q,
                    warehouse_inbound_good_qty=good_q,
                    purchase_return_out_qty=ret_q,
                    logistics_signed_at=signed_dt,
                    first_inbound_at=inb_dt,
                    remark=str(_cell(row, "remark") or "").strip()[:512],
                )
            )

        if errors:
            raise BizError(
                ErrorCode.EXCEL_TEMPLATE_INVALID,
                f"WMS 出入库对账文件存在 {len(errors)} 处校验错误",
                data={"errors": [e.model_dump() for e in errors]},
            )

        if not parsed:
            raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "WMS 文件未包含任何有效对账行")

        return parsed
