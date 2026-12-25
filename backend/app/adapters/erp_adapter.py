"""Dual-channel ERP adapter: OpenAPI driver + RULE-036-safe openpyxl Excel fallback on MinIO."""

from __future__ import annotations

import asyncio
import io
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from botocore.exceptions import ClientError
from fastapi import status
from openpyxl import Workbook

from app.adapters.base import (
    AdapterTimeoutError,
    AdapterUpstreamError,
    ExternalAdapterMode,
    is_endpoint_configured,
)
from app.core.config import Settings, get_settings
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.storage import StorageManager, get_storage
from app.schemas.common import quantize_money

logger = logging.getLogger(__name__)

ERP_EXPORT_PREFIX = "erp-exports/"
ERP_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ERP_PACKAGE_NAME_RE = re.compile(
    r"^erp-entry-\d{8}-[a-f0-9]{8,16}-(cost|nocost)\.xlsx$"
)
ERP_HTTP_TIMEOUT_SEC = 10.0

_BASE_EXCEL_HEADERS: tuple[str, ...] = (
    "货号(spu_code)",
    "款名(spu_name)",
    "标准标题(standard_title)",
    "类目(category_path)",
    "执行标准(exec_standard)",
    "安全类别(safety_category)",
    "SKC编码(skc_color_code)",
    "颜色(color_name)",
    "尺码(size_code)",
    "SKU编码(sku_code)",
    "吊牌原价(tag_orig_price)",
    "日常售卖价(daily_sell_price)",
    "大促底价(promo_floor_price)",
)
_COST_EXCEL_HEADER = "采购成本价(unit_cost_price)"


@dataclass(frozen=True, slots=True)
class ErpSpuExportRow:
    """Single SPU+SKU row mapped for ERP ingestion (OpenAPI or Excel fallback)."""

    spu_code: str
    spu_name: str
    standard_title: str
    category_path: str
    exec_standard: str
    safety_category: str
    skc_color_code: str
    color_name: str
    size_code: str
    sku_code: str
    tag_orig_price: str
    daily_sell_price: str
    promo_floor_price: str
    unit_cost_price: str | None = None

    def to_payload_dict(self, *, include_cost: bool) -> dict[str, Any]:
        row: dict[str, Any] = {
            "spu_code": self.spu_code,
            "spu_name": self.spu_name,
            "standard_title": self.standard_title,
            "category_path": self.category_path,
            "exec_standard": self.exec_standard,
            "safety_category": self.safety_category,
            "skc_color_code": self.skc_color_code,
            "color_name": self.color_name,
            "size_code": self.size_code,
            "sku_code": self.sku_code,
            "tag_orig_price": self.tag_orig_price,
            "daily_sell_price": self.daily_sell_price,
            "promo_floor_price": self.promo_floor_price,
        }
        if include_cost:
            row["unit_cost_price"] = self.unit_cost_price
        return row


@dataclass(frozen=True, slots=True)
class ErpSnapshotRecord:
    """Normalized ERP archive record used by BATCH_PATROL for consistency comparison."""

    spu_code: str
    erp_spu_code: str | None
    spu_name: str
    sku_prices: dict[str, Decimal] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ErpPushResult:
    """Outcome of pushing one or more SPUs via ErpDualChannelAdapter."""

    mode_used: ExternalAdapterMode
    synced: bool
    degraded_to_excel: bool = False
    fallback_error_code: int | None = None
    fallback_reason: str | None = None
    erp_spu_codes: dict[str, str] = field(default_factory=dict)
    export_package_name: str | None = None
    export_object_key: str | None = None
    export_file_url: str | None = None


def is_cost_package_name(package_name: str) -> bool:
    """Return True if an ERP package filename carries cost-price columns (`-cost.xlsx`)."""
    match = ERP_PACKAGE_NAME_RE.match(package_name)
    return bool(match and match.group(1) == "cost")


def validate_erp_package_name(package_name: str) -> str:
    """Strictly validate ERP package filename against allowlist regex (blocks path traversal)."""
    cleaned = package_name.strip()
    if not ERP_PACKAGE_NAME_RE.match(cleaned):
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"非法的 ERP 导出包文件名: {package_name}",
        )
    return cleaned


class ExcelErpDriver:
    """Generates RULE-036-compliant `.xlsx` ERP import workbooks backed by MinIO `biz-assets`."""

    def __init__(self, *, storage: StorageManager | None = None) -> None:
        self._storage = storage

    def _get_storage(self) -> StorageManager:
        return self._storage if self._storage is not None else get_storage()

    @staticmethod
    def build_workbook_bytes(
        rows: list[ErpSpuExportRow],
        *,
        include_cost: bool,
    ) -> bytes:
        """Build standard `.xlsx` ERP import workbook; physically omits cost column if unauthorized."""
        wb = Workbook()
        ws = wb.active
        assert ws is not None
        ws.title = "ERP商品录入单"

        headers = list(_BASE_EXCEL_HEADERS)
        if include_cost:
            headers.append(_COST_EXCEL_HEADER)
        ws.append(headers)

        for r in rows:
            line: list[Any] = [
                r.spu_code,
                r.spu_name,
                r.standard_title,
                r.category_path,
                r.exec_standard,
                r.safety_category,
                r.skc_color_code,
                r.color_name,
                r.size_code,
                r.sku_code,
                r.tag_orig_price,
                r.daily_sell_price,
                r.promo_floor_price,
            ]
            if include_cost:
                line.append(r.unit_cost_price or "")
            ws.append(line)

        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    async def upload_export_package(
        self,
        rows: list[ErpSpuExportRow],
        *,
        include_cost: bool,
    ) -> tuple[str, str, str]:
        """Generate `.xlsx` and upload into MinIO `biz-assets` under `erp-exports/`."""
        xlsx_bytes = self.build_workbook_bytes(rows, include_cost=include_cost)
        date_part = datetime.now(SHANGHAI_TZ).strftime("%Y%m%d")
        suffix = "cost" if include_cost else "nocost"
        package_name = f"erp-entry-{date_part}-{uuid.uuid4().hex[:12]}-{suffix}.xlsx"
        object_key = f"{ERP_EXPORT_PREFIX}{package_name}"
        await self._get_storage().put_biz_asset(
            object_key,
            xlsx_bytes,
            content_type=ERP_XLSX_MIME,
        )
        download_url = f"/api/v1/products/erp-packages/{package_name}"
        return package_name, object_key, download_url

    async def download_export_package(self, package_name: str) -> bytes:
        """Read an existing `.xlsx` ERP package from MinIO `biz-assets`."""
        valid_name = validate_erp_package_name(package_name)
        object_key = f"{ERP_EXPORT_PREFIX}{valid_name}"
        try:
            return await self._get_storage().get_biz_asset(object_key)
        except ClientError as exc:
            http_status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            s3_code = exc.response.get("Error", {}).get("Code")
            if http_status == 404 or s3_code in ("NoSuchKey", "404"):
                raise BizError(
                    ErrorCode.INVALID_PARAM_OR_ENUM,
                    f"ERP 导出包不存在或已清理: {valid_name}",
                    http_status=status.HTTP_404_NOT_FOUND,
                ) from exc
            raise


class OpenApiErpDriver:
    """Async HTTP OpenAPI client for ERP push & patrol snapshot pull with strict timeout."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        settings: Settings | None = None,
        timeout_sec: float = ERP_HTTP_TIMEOUT_SEC,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._base_url = (
            base_url if base_url is not None else self._settings.ERP_OPEN_API_BASE_URL
        ).strip().rstrip("/")
        self._api_key = (
            api_key if api_key is not None else self._settings.ERP_OPEN_API_KEY
        ).strip()
        self._timeout_sec = timeout_sec
        self._injected_client = http_client

    @property
    def is_configured(self) -> bool:
        return is_endpoint_configured(self._base_url)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["X-ERP-API-Key"] = self._api_key
        return headers

    def _sanitize(self, msg: str) -> str:
        cleaned = self._settings.sanitize_text(msg)
        if self._api_key and len(self._api_key) >= 4:
            cleaned = cleaned.replace(self._api_key, "***")
        return cleaned

    async def push_spus(
        self,
        rows: list[ErpSpuExportRow],
        *,
        include_cost: bool,
    ) -> dict[str, str]:
        """Push SPU/SKU rows to external ERP OpenAPI; returns `{spu_code: erp_spu_code}`."""
        if not self.is_configured:
            raise AdapterUpstreamError("ERP OpenAPI 未配置(ERP_OPEN_API_BASE_URL为空)")

        url = f"{self._base_url}/spu/sync"
        payload = {"rows": [r.to_payload_dict(include_cost=include_cost) for r in rows]}

        async def _post() -> httpx.Response:
            if self._injected_client is not None:
                return await self._injected_client.post(
                    url,
                    json=payload,
                    headers=self._headers(),
                    timeout=self._timeout_sec,
                )
            async with httpx.AsyncClient(timeout=self._timeout_sec) as client:
                return await client.post(url, json=payload, headers=self._headers())

        try:
            resp = await asyncio.wait_for(_post(), timeout=self._timeout_sec)
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise AdapterTimeoutError(
                self._sanitize(f"ERP接口连接超时(>{self._timeout_sec:.0f}s)")
            ) from exc
        except httpx.HTTPError as exc:
            raise AdapterUpstreamError(
                self._sanitize(f"ERP接口网络异常: {type(exc).__name__}: {exc}")
            ) from exc

        if resp.status_code != 200:
            raise AdapterUpstreamError(
                self._sanitize(f"ERP接口返回异常状态码 HTTP {resp.status_code}")
            )

        try:
            body = resp.json()
        except ValueError as exc:
            raise AdapterUpstreamError("ERP接口返回非合法JSON报文") from exc

        mapping_raw = body.get("erp_spu_codes") or body.get("data", {}).get("erp_spu_codes")
        if isinstance(mapping_raw, dict) and mapping_raw:
            return {str(k).upper(): str(v) for k, v in mapping_raw.items()}

        # Fallback: derive returned erp_spu_code if single-SPU response returned `erp_spu_code`
        single_code = body.get("erp_spu_code")
        unique_spus = sorted({r.spu_code for r in rows})
        if single_code and len(unique_spus) == 1:
            return {unique_spus[0]: str(single_code)}
        return {code: f"ERP-{code}" for code in unique_spus}

    async def fetch_erp_snapshots(
        self,
        spu_codes: list[str],
    ) -> dict[str, ErpSnapshotRecord] | None:
        """Pull current ERP archive snapshots for patrol comparison; returns None if unavailable."""
        if not self.is_configured or not spu_codes:
            return None

        url = f"{self._base_url}/spu/query"
        payload = {"spu_codes": spu_codes}

        async def _post() -> httpx.Response:
            if self._injected_client is not None:
                return await self._injected_client.post(
                    url,
                    json=payload,
                    headers=self._headers(),
                    timeout=self._timeout_sec,
                )
            async with httpx.AsyncClient(timeout=self._timeout_sec) as client:
                return await client.post(url, json=payload, headers=self._headers())

        try:
            resp = await asyncio.wait_for(_post(), timeout=self._timeout_sec)
            if resp.status_code != 200:
                return None
            body = resp.json()
        except Exception as exc:
            logger.warning("ERP OpenAPI snapshot pull failed: %s", self._sanitize(str(exc)))
            return None

        items = body.get("records") or body.get("data", {}).get("records") or []
        result: dict[str, ErpSnapshotRecord] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            code = str(item.get("spu_code", "")).strip().upper()
            if not code:
                continue
            sku_prices: dict[str, Decimal] = {}
            for sk, price_raw in (item.get("sku_prices") or {}).items():
                try:
                    sku_prices[str(sk).strip().upper()] = quantize_money(Decimal(str(price_raw)))
                except (InvalidOperation, ValueError):
                    continue
            result[code] = ErpSnapshotRecord(
                spu_code=code,
                erp_spu_code=(str(item["erp_spu_code"]) if item.get("erp_spu_code") else None),
                spu_name=str(item.get("spu_name", "")),
                sku_prices=sku_prices,
            )
        return result


class ErpDualChannelAdapter:
    """Coordinates OPEN_API push with automatic EXCEL_FALLBACK degradation (Spec 07 SW-006)."""

    def __init__(
        self,
        *,
        mode: ExternalAdapterMode | None = None,
        open_api_driver: OpenApiErpDriver | None = None,
        excel_driver: ExcelErpDriver | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._mode: ExternalAdapterMode = (
            mode if mode is not None else self._settings.ADAPTER_MODE_ERP
        )
        self._open_api = (
            open_api_driver
            if open_api_driver is not None
            else OpenApiErpDriver(settings=self._settings)
        )
        self._excel = excel_driver if excel_driver is not None else ExcelErpDriver()

    @property
    def mode(self) -> ExternalAdapterMode:
        return self._mode

    @property
    def excel_driver(self) -> ExcelErpDriver:
        return self._excel

    @property
    def open_api_driver(self) -> OpenApiErpDriver:
        return self._open_api

    async def push_spus(
        self,
        rows: list[ErpSpuExportRow],
        *,
        include_cost: bool,
    ) -> ErpPushResult:
        """Push SPU/SKU rows according to ADAPTER_MODE_ERP with automatic Excel fallback."""
        if self._mode == "EXCEL_FALLBACK":
            pkg_name, obj_key, dl_url = await self._excel.upload_export_package(
                rows,
                include_cost=include_cost,
            )
            return ErpPushResult(
                mode_used="EXCEL_FALLBACK",
                synced=False,
                degraded_to_excel=False,
                export_package_name=pkg_name,
                export_object_key=obj_key,
                export_file_url=dl_url,
            )

        # OPEN_API or DUAL_CHANNEL: attempt OpenAPI push first, degrade to Excel on timeout/failure
        try:
            erp_codes = await self._open_api.push_spus(rows, include_cost=include_cost)
            return ErpPushResult(
                mode_used="OPEN_API",
                synced=True,
                degraded_to_excel=False,
                erp_spu_codes=erp_codes,
            )
        except (AdapterTimeoutError, AdapterUpstreamError) as exc:
            reason = f"{exc}（已自动生成标准导入Excel包供手动兜底）"
            logger.warning("ERP OpenAPI push failed; generating Excel fallback package: %s", exc)
            try:
                pkg_name, obj_key, dl_url = await self._excel.upload_export_package(
                    rows,
                    include_cost=include_cost,
                )
            except Exception as storage_exc:
                raise BizError(
                    ErrorCode.EXTERNAL_ERP_TIMEOUT,
                    f"ERP接口不可用且兜底Excel上传失败: {self._settings.sanitize_text(str(storage_exc))}",
                ) from storage_exc

            return ErpPushResult(
                mode_used="EXCEL_FALLBACK",
                synced=False,
                degraded_to_excel=True,
                fallback_error_code=int(ErrorCode.EXTERNAL_ERP_TIMEOUT),
                fallback_reason=reason,
                export_package_name=pkg_name,
                export_object_key=obj_key,
                export_file_url=dl_url,
            )
