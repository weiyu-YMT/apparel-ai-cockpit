"""S3 / MinIO dual-bucket storage client (REQ-021 raw-vault immutability + biz-assets)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import time
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError
from fastapi import status

from app.core.config import Settings, get_settings
from app.core.exceptions import BizError, ErrorCode
from app.schemas.health import (
    MinioBizAssetsStatus,
    MinioProbeStatus,
    MinioRawVaultStatus,
)


class RawVaultImmutableError(BizError):
    """Raised when an overwrite (412) or unauthorized delete/write (403) hits raw-vault."""

    def __init__(
        self,
        message: str,
        *,
        s3_status_code: int | None = None,
        s3_error_code: str | None = None,
    ) -> None:
        http_status = (
            status.HTTP_403_FORBIDDEN
            if s3_status_code == status.HTTP_403_FORBIDDEN
            else status.HTTP_409_CONFLICT
        )
        biz_code = (
            ErrorCode.RBAC_FORBIDDEN
            if http_status == status.HTTP_403_FORBIDDEN
            else ErrorCode.OPTIMISTIC_LOCK_CONFLICT
        )
        super().__init__(
            code=biz_code,
            message=message,
            http_status=http_status,
            data={
                "s3_status_code": s3_status_code,
                "s3_error_code": s3_error_code,
            },
        )
        self.s3_status_code = s3_status_code
        self.s3_error_code = s3_error_code


@dataclass(frozen=True, slots=True)
class RawVaultUploadResult:
    """Result metadata returned after write-once archival into raw-vault."""

    bucket: str
    key: str
    sha256: str
    etag: str
    version_id: str | None
    size_bytes: int


def _build_boto_config(timeout_sec: float) -> BotoConfig:
    return BotoConfig(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        request_checksum_calculation="when_required",
        response_checksum_validation="when_required",
        connect_timeout=timeout_sec,
        read_timeout=timeout_sec,
        retries={"max_attempts": 1},
    )


def _create_s3_client(
    endpoint_url: str,
    access_key: str,
    secret_key: str,
    region: str,
    timeout_sec: float,
) -> Any:
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name=region,
        config=_build_boto_config(timeout_sec),
    )


class StorageManager:
    """Dual-credential MinIO/S3 storage manager enforcing raw-vault immutability.

    - `default_client` (`app_s3_user`): full RW/Delete on `biz-assets`, STRICT READ-ONLY
      on `raw-vault` (any PUT or DELETE on `raw-vault` rejected with HTTP 403 by MinIO).
    - `raw_writer_client` (`raw_vault_writer`): write-once `PutObject` with `IfNoneMatch="*"`
      + `ContentMD5` for Object Lock COMPLIANCE retention; `DeleteObject` denied (403).
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._default_client: Any = None
        self._raw_writer_client: Any = None

    @property
    def default_client(self) -> Any:
        if self._default_client is None:
            self._default_client = _create_s3_client(
                endpoint_url=self._settings.S3_ENDPOINT_URL,
                access_key=self._settings.S3_ACCESS_KEY,
                secret_key=self._settings.S3_SECRET_KEY,
                region=self._settings.S3_REGION,
                timeout_sec=self._settings.HEALTH_PROBE_TIMEOUT_SEC,
            )
        return self._default_client

    @property
    def raw_writer_client(self) -> Any:
        if self._raw_writer_client is None:
            self._raw_writer_client = _create_s3_client(
                endpoint_url=self._settings.S3_ENDPOINT_URL,
                access_key=self._settings.S3_RAW_WRITER_ACCESS_KEY,
                secret_key=self._settings.S3_RAW_WRITER_SECRET_KEY,
                region=self._settings.S3_REGION,
                timeout_sec=max(self._settings.HEALTH_PROBE_TIMEOUT_SEC, 10.0),
            )
        return self._raw_writer_client

    def close(self) -> None:
        """Close underlying boto3 HTTP pools."""
        if self._default_client is not None:
            self._default_client.close()
            self._default_client = None
        if self._raw_writer_client is not None:
            self._raw_writer_client.close()
            self._raw_writer_client = None

    def put_raw_vault_object_sync(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
    ) -> RawVaultUploadResult:
        """Write-once archive into raw-vault with SHA-256, ContentMD5, and IfNoneMatch='*'."""
        sha256_hex = hashlib.sha256(data).hexdigest()
        content_md5 = base64.b64encode(
            hashlib.md5(data, usedforsecurity=False).digest()
        ).decode("ascii")
        merged_metadata = {"sha256": sha256_hex}
        if metadata:
            merged_metadata.update(metadata)

        bucket = self._settings.S3_BUCKET_RAW_VAULT
        try:
            resp = self.raw_writer_client.put_object(
                Bucket=bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
                ContentMD5=content_md5,
                IfNoneMatch="*",
                Metadata=merged_metadata,
            )
        except ClientError as exc:
            http_status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            s3_code = exc.response.get("Error", {}).get("Code")
            if http_status in (412, 403) or s3_code in ("PreconditionFailed", "AccessDenied"):
                raise RawVaultImmutableError(
                    f"raw-vault 实拍原图只读保险库禁止覆盖或越权写入 (key={key}, s3_code={s3_code})",
                    s3_status_code=http_status,
                    s3_error_code=s3_code,
                ) from exc
            raise

        return RawVaultUploadResult(
            bucket=bucket,
            key=key,
            sha256=sha256_hex,
            etag=str(resp.get("ETag", "")).strip('"'),
            version_id=resp.get("VersionId"),
            size_bytes=len(data),
        )

    async def put_raw_vault_object(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        metadata: dict[str, str] | None = None,
    ) -> RawVaultUploadResult:
        """Async wrapper around write-once raw-vault upload."""
        return await asyncio.to_thread(
            self.put_raw_vault_object_sync,
            key,
            data,
            content_type=content_type,
            metadata=metadata,
        )

    def get_raw_vault_object_sync(self, key: str) -> bytes:
        """Read immutable original object from raw-vault via read-only app_s3_user."""
        resp = self.default_client.get_object(
            Bucket=self._settings.S3_BUCKET_RAW_VAULT,
            Key=key,
        )
        body = resp["Body"]
        try:
            return bytes(body.read())
        finally:
            body.close()

    async def get_raw_vault_object(self, key: str) -> bytes:
        return await asyncio.to_thread(self.get_raw_vault_object_sync, key)

    def put_biz_asset_sync(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> dict[str, Any]:
        """Upload working asset to biz-assets via default app_s3_user."""
        resp = self.default_client.put_object(
            Bucket=self._settings.S3_BUCKET_BIZ_ASSETS,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return {
            "bucket": self._settings.S3_BUCKET_BIZ_ASSETS,
            "key": key,
            "etag": str(resp.get("ETag", "")).strip('"'),
            "size_bytes": len(data),
        }

    async def put_biz_asset(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            self.put_biz_asset_sync, key, data, content_type=content_type
        )

    def get_biz_asset_sync(self, key: str) -> bytes:
        resp = self.default_client.get_object(
            Bucket=self._settings.S3_BUCKET_BIZ_ASSETS,
            Key=key,
        )
        body = resp["Body"]
        try:
            return bytes(body.read())
        finally:
            body.close()

    async def get_biz_asset(self, key: str) -> bytes:
        return await asyncio.to_thread(self.get_biz_asset_sync, key)

    def delete_biz_asset_sync(self, key: str) -> None:
        self.default_client.delete_object(
            Bucket=self._settings.S3_BUCKET_BIZ_ASSETS,
            Key=key,
        )

    async def delete_biz_asset(self, key: str) -> None:
        await asyncio.to_thread(self.delete_biz_asset_sync, key)

    def _probe_sync(self) -> MinioProbeStatus:
        start = time.perf_counter()
        raw_bucket = self._settings.S3_BUCKET_RAW_VAULT
        biz_bucket = self._settings.S3_BUCKET_BIZ_ASSETS
        issues: list[str] = []

        raw_exists = False
        versioning_status: str | None = None
        object_lock_enabled = False
        biz_exists = False

        try:
            self.default_client.head_bucket(Bucket=raw_bucket)
            raw_exists = True
        except Exception as exc:
            issues.append(f"raw-vault unavailable: {type(exc).__name__}: {exc}")

        if raw_exists:
            try:
                ver_resp = self.default_client.get_bucket_versioning(Bucket=raw_bucket)
                versioning_status = ver_resp.get("Status")
                if versioning_status != "Enabled":
                    issues.append(f"raw-vault versioning expected Enabled, got {versioning_status}")
            except Exception as exc:
                issues.append(f"raw-vault versioning check failed: {type(exc).__name__}: {exc}")

            try:
                lock_resp = self.default_client.get_object_lock_configuration(Bucket=raw_bucket)
                lock_cfg = lock_resp.get("ObjectLockConfiguration", {})
                object_lock_enabled = lock_cfg.get("ObjectLockEnabled") == "Enabled"
                if not object_lock_enabled:
                    issues.append("raw-vault Object Lock not Enabled")
            except ClientError as exc:
                s3_code = exc.response.get("Error", {}).get("Code")
                object_lock_enabled = False
                issues.append(f"raw-vault Object Lock check failed ({s3_code})")
            except Exception as exc:
                issues.append(f"raw-vault Object Lock check failed: {type(exc).__name__}: {exc}")

        try:
            self.default_client.head_bucket(Bucket=biz_bucket)
            biz_exists = True
        except Exception as exc:
            issues.append(f"biz-assets unavailable: {type(exc).__name__}: {exc}")

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        ok = (
            raw_exists
            and biz_exists
            and versioning_status == "Enabled"
            and object_lock_enabled
            and len(issues) == 0
        )
        error_msg = self._settings.sanitize_text("; ".join(issues)) if issues else None

        return MinioProbeStatus(
            ok=ok,
            latency_ms=latency_ms,
            endpoint=self._settings.S3_ENDPOINT_URL,
            raw_vault=MinioRawVaultStatus(
                bucket=raw_bucket,
                exists=raw_exists,
                versioning_status=versioning_status,
                object_lock_enabled=object_lock_enabled,
            ),
            biz_assets=MinioBizAssetsStatus(
                bucket=biz_bucket,
                exists=biz_exists,
            ),
            error=error_msg,
        )


_storage_manager: StorageManager | None = None


def init_storage(settings: Settings | None = None) -> StorageManager:
    global _storage_manager
    if _storage_manager is None:
        _storage_manager = StorageManager(settings)
        # Warm botocore S3 service model eagerly so first /healthz probe never pays cold-load latency
        _ = _storage_manager.default_client
    return _storage_manager


def get_storage() -> StorageManager:
    return init_storage()


def close_storage() -> None:
    global _storage_manager
    if _storage_manager is not None:
        _storage_manager.close()
        _storage_manager = None


async def probe_minio(settings: Settings | None = None) -> MinioProbeStatus:
    """Actively probe MinIO dual buckets (raw-vault + biz-assets) via app_s3_user."""
    cfg = settings or get_settings()
    start = time.perf_counter()
    try:
        manager = get_storage()
        return await asyncio.wait_for(
            asyncio.to_thread(manager._probe_sync),
            timeout=cfg.HEALTH_PROBE_TIMEOUT_SEC,
        )
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return MinioProbeStatus(
            ok=False,
            latency_ms=latency_ms,
            endpoint=cfg.S3_ENDPOINT_URL,
            raw_vault=MinioRawVaultStatus(
                bucket=cfg.S3_BUCKET_RAW_VAULT,
                exists=False,
                versioning_status=None,
                object_lock_enabled=False,
            ),
            biz_assets=MinioBizAssetsStatus(
                bucket=cfg.S3_BUCKET_BIZ_ASSETS,
                exists=False,
            ),
            error=cfg.sanitize_text(f"{type(exc).__name__}: {exc}"),
        )
