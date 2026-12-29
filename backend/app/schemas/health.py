"""Health probe response schemas for GET /api/v1/healthz and /healthz."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class PostgresProbeStatus(BaseModel):
    """PostgreSQL 16 (app_rw_user) live probe result."""

    ok: bool
    latency_ms: float
    current_user: str | None = None
    database: str | None = None
    table_count: int | None = None
    expected_table_count: int = 23
    rule_seed_count: int | None = None
    pgvector_available: bool = False
    pgvector_installed: bool = False
    error: str | None = None


class RedisProbeStatus(BaseModel):
    """Redis 7 live PING probe result."""

    ok: bool
    latency_ms: float
    db_index: int | None = None
    error: str | None = None


class MinioRawVaultStatus(BaseModel):
    """MinIO raw-vault immutable original photo bucket status."""

    bucket: str
    exists: bool
    versioning_status: str | None = None
    object_lock_enabled: bool = False


class MinioBizAssetsStatus(BaseModel):
    """MinIO biz-assets working assets bucket status."""

    bucket: str
    exists: bool


class MinioProbeStatus(BaseModel):
    """MinIO / S3 dual-bucket live probe result."""

    ok: bool
    latency_ms: float
    endpoint: str
    raw_vault: MinioRawVaultStatus
    biz_assets: MinioBizAssetsStatus
    error: str | None = None


class HealthDependencies(BaseModel):
    """Aggregated dependency probe breakdown."""

    postgres: PostgresProbeStatus
    redis: RedisProbeStatus
    minio: MinioProbeStatus


class HealthData(BaseModel):
    """Payload returned in ApiResponse.data for GET /api/v1/healthz."""

    status: Literal["healthy", "degraded"]
    service: str = Field(..., description="服务标识")
    version: str = Field(..., description="服务版本号")
    env: str = Field(..., description="运行环境")
    timezone: str = Field(..., description="服务时区")
    checked_at: str = Field(..., description="巡检时间(ISO-8601 +08:00)")
    dependencies: HealthDependencies
