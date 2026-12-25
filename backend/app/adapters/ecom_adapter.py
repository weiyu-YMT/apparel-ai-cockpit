"""Dual-channel e-commerce publish adapter: Excel pit-mapping pack on MinIO + OpenAPI stub (SW-002/006).

Security Guarantee (RULE-036):
E-commerce platform export packages NEVER include `unit_cost_price`, `promo_floor_price`,
or supplier settlement terms — only public listing attributes, pit-mapped image URLs, and public prices.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from botocore.exceptions import ClientError
from fastapi import status
from openpyxl import Workbook

from app.adapters.base import (
    AdapterTimeoutError,
    AdapterUpstreamError,
    ExternalAdapterMode,
)
from app.core.config import Settings, get_settings
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.storage import StorageManager, get_storage

logger = logging.getLogger(__name__)

LISTING_EXPORT_PREFIX = "listing-exports/"
LISTING_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
LISTING_PACKAGE_NAME_RE = re.compile(r"^listing-pack-\d{8}-[a-f0-9]{8,16}\.xlsx$")

_ECOM_EXCEL_HEADERS: tuple[str, ...] = (
    "渠道(channel_code)",
    "店铺(shop_code)",
    "货号(spu_code)",
    "渠道商品标题(channel_title)",
    "平台类目(category_path)",
    "平台商品ID(platform_item_id)",
    "第1张1:1主图",
    "第2张3:4主图",
    "第5张纯白底图",
    "SKU颜色图映射(JSON)",
    "详情切片数",
    "吊牌成分摘要",
    "发货时效(default_ship_window)",
    "发货模板(ship_template_id)",
    "公开售卖价区间(元)",
)


def validate_listing_package_name(package_name: str) -> str:
    """Strictly validate e-commerce listing package filename (blocks path traversal)."""
    cleaned = package_name.strip()
    if not LISTING_PACKAGE_NAME_RE.match(cleaned):
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"非法的平台坑位导出包文件名: {package_name}",
        )
    return cleaned


@dataclass(frozen=True, slots=True)
class EcomPublishRow:
    """Zero-cost pit-mapped row exported for multi-channel publishing."""

    listing_id: int
    channel_code: str
    shop_code: str
    spu_code: str
    channel_title: str
    category_path: str
    platform_item_id: str
    platform_item_url: str
    slot_1_main_1x1: str
    slot_2_main_3x4: str
    slot_5_white_bg: str
    skc_color_imgs_json: dict[str, Any]
    detail_slices_cnt: int
    composition_summary: str
    default_ship_window: str
    ship_template_id: str
    public_price_range: str


@dataclass(frozen=True, slots=True)
class EcomPublishResult:
    """Outcome of pushing/exporting ready listings via EcomDualChannelAdapter."""

    mode_used: ExternalAdapterMode
    published_ids: dict[int, tuple[str, str]] = field(default_factory=dict)
    export_package_name: str | None = None
    export_object_key: str | None = None
    export_file_url: str | None = None
    degraded_to_excel: bool = False
    fallback_error_code: int | None = None
    fallback_reason: str | None = None


class ExcelEcomDriver:
    """Zero-cost openpyxl multi-channel pit-mapping workbook writer on MinIO `biz-assets`."""

    def __init__(self, storage: StorageManager | None = None) -> None:
        self._storage = storage if storage is not None else get_storage()

    def build_workbook_bytes(self, rows: list[EcomPublishRow]) -> bytes:
        wb = Workbook()
        ws = wb.active
        assert ws is not None
        ws.title = "多渠道坑位回填上架包"
        ws.append(list(_ECOM_EXCEL_HEADERS))
        for r in rows:
            ws.append(
                [
                    r.channel_code,
                    r.shop_code,
                    r.spu_code,
                    r.channel_title,
                    r.category_path,
                    r.platform_item_id,
                    r.slot_1_main_1x1,
                    r.slot_2_main_3x4,
                    r.slot_5_white_bg,
                    json.dumps(r.skc_color_imgs_json, ensure_ascii=False),
                    r.detail_slices_cnt,
                    r.composition_summary,
                    r.default_ship_window,
                    r.ship_template_id,
                    r.public_price_range,
                ]
            )
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    async def export_pit_package(self, rows: list[EcomPublishRow]) -> tuple[str, str, str]:
        date_str = datetime.now(SHANGHAI_TZ).strftime("%Y%m%d")
        package_name = f"listing-pack-{date_str}-{uuid.uuid4().hex[:12]}.xlsx"
        object_key = f"{LISTING_EXPORT_PREFIX}{package_name}"
        xlsx_bytes = self.build_workbook_bytes(rows)
        await self._storage.put_biz_asset(
            object_key,
            xlsx_bytes,
            content_type=LISTING_XLSX_MIME,
        )
        download_url = f"/api/v1/listings/export-packages/{package_name}"
        return package_name, object_key, download_url

    async def download_export_package(self, package_name: str) -> bytes:
        valid_name = validate_listing_package_name(package_name)
        object_key = f"{LISTING_EXPORT_PREFIX}{valid_name}"
        try:
            return await self._storage.get_biz_asset(object_key)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in ("NoSuchKey", "404", "NotFound"):
                raise BizError(
                    ErrorCode.INVALID_PARAM_OR_ENUM,
                    f"平台坑位导出包不存在: {valid_name}",
                    http_status=status.HTTP_404_NOT_FOUND,
                ) from exc
            raise


class OpenApiEcomDriver:
    """OpenAPI e-commerce publish driver gated by ALLOW_PLATFORM_WRITE_API (Spec 07 SW-002)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    async def push_listings(self, rows: list[EcomPublishRow]) -> dict[int, tuple[str, str]]:
        if not self._settings.ALLOW_PLATFORM_WRITE_API:
            raise AdapterUpstreamError(
                "ALLOW_PLATFORM_WRITE_API=false（SW-002），外部平台写接口已安全关闭，自动降级为坑位 Excel 导出包"
            )
        # Future V1.1+ platform OpenAPI integration hook wrapped in strict timeout
        raise AdapterUpstreamError("尚未配置真实电商开放平台店铺授权密钥，自动降级为 Excel 导出包")


class EcomDualChannelAdapter:
    """Dual-channel e-commerce publish facade: OpenAPI when enabled + Excel pit-pack fallback."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        excel_driver: ExcelEcomDriver | None = None,
        open_api_driver: OpenApiEcomDriver | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self.excel_driver = excel_driver if excel_driver is not None else ExcelEcomDriver()
        self.open_api_driver = (
            open_api_driver if open_api_driver is not None else OpenApiEcomDriver(self._settings)
        )

    @property
    def mode(self) -> ExternalAdapterMode:
        return self._settings.ADAPTER_MODE_ECOM

    async def publish_ready_listings(self, rows: list[EcomPublishRow]) -> EcomPublishResult:
        """Publish ready listings via OpenAPI (if configured & allowed) or Excel pit-mapping pack."""
        default_map = {r.listing_id: (r.platform_item_id, r.platform_item_url) for r in rows}

        if self.mode == "EXCEL_FALLBACK":
            pkg_name, obj_key, dl_url = await self.excel_driver.export_pit_package(rows)
            return EcomPublishResult(
                mode_used="EXCEL_FALLBACK",
                published_ids=default_map,
                export_package_name=pkg_name,
                export_object_key=obj_key,
                export_file_url=dl_url,
            )

        try:
            pushed_map = await asyncio.wait_for(
                self.open_api_driver.push_listings(rows),
                timeout=self._settings.AI_ENGINE_TIMEOUT_SEC,
            )
            pkg_name, obj_key, dl_url = await self.excel_driver.export_pit_package(rows)
            return EcomPublishResult(
                mode_used="OPEN_API",
                published_ids=pushed_map,
                export_package_name=pkg_name,
                export_object_key=obj_key,
                export_file_url=dl_url,
            )
        except (TimeoutError, AdapterTimeoutError, AdapterUpstreamError) as exc:
            logger.warning("Ecom OpenAPI fallback to Excel pit-pack: %s", exc)
            pkg_name, obj_key, dl_url = await self.excel_driver.export_pit_package(rows)
            return EcomPublishResult(
                mode_used="EXCEL_FALLBACK",
                published_ids=default_map,
                export_package_name=pkg_name,
                export_object_key=obj_key,
                export_file_url=dl_url,
                degraded_to_excel=True,
                fallback_error_code=int(ErrorCode.EXTERNAL_ERP_TIMEOUT),
                fallback_reason=str(exc),
            )
