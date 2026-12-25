"""Tests for GET /api/v1/healthz and GET /healthz (happy path live + 50301 degraded paths)."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.api.v1 import health as health_module
from app.core.config import Settings
from app.schemas.health import (
    MinioBizAssetsStatus,
    MinioProbeStatus,
    MinioRawVaultStatus,
    PostgresProbeStatus,
    RedisProbeStatus,
)


def _ok_pg() -> PostgresProbeStatus:
    return PostgresProbeStatus(
        ok=True,
        latency_ms=2.5,
        current_user="app_rw_user",
        database="apparel_cockpit",
        table_count=22,
        rule_seed_count=60,
        pgvector_available=True,
        pgvector_installed=True,
        error=None,
    )


def _ok_redis() -> RedisProbeStatus:
    return RedisProbeStatus(ok=True, latency_ms=0.8, db_index=0, error=None)


def _ok_minio() -> MinioProbeStatus:
    return MinioProbeStatus(
        ok=True,
        latency_ms=3.1,
        endpoint="http://localhost:9000",
        raw_vault=MinioRawVaultStatus(
            bucket="raw-vault",
            exists=True,
            versioning_status="Enabled",
            object_lock_enabled=True,
        ),
        biz_assets=MinioBizAssetsStatus(bucket="biz-assets", exists=True),
        error=None,
    )


@pytest.mark.integration
async def test_healthz_api_v1_live_healthy(async_client: AsyncClient) -> None:
    """Live probe against PG16 (app_rw_user), Redis 7, and MinIO dual buckets returns HTTP 200."""
    resp = await async_client.get("/api/v1/healthz")
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("Cache-Control") == "no-store"

    body = resp.json()
    assert body["code"] == 0
    assert body["message"] == "OK"
    assert body["trace_id"].startswith("req-")
    assert resp.headers.get("X-Request-Id") == body["trace_id"]

    data = body["data"]
    assert data["status"] == "healthy"
    assert data["service"] == "apparel-ai-cockpit-backend"
    assert data["timezone"] == "Asia/Shanghai"
    assert data["checked_at"].endswith("+08:00")

    pg = data["dependencies"]["postgres"]
    assert pg["ok"] is True
    assert pg["current_user"] == "app_rw_user"
    assert pg["database"] == "apparel_cockpit"
    assert pg["table_count"] >= 22
    assert pg["rule_seed_count"] == 60
    assert pg["pgvector_available"] is True
    assert pg["pgvector_installed"] is True
    assert pg["error"] is None

    rd = data["dependencies"]["redis"]
    assert rd["ok"] is True
    assert rd["db_index"] == 0
    assert rd["error"] is None

    minio = data["dependencies"]["minio"]
    assert minio["ok"] is True
    assert minio["raw_vault"]["bucket"] == "raw-vault"
    assert minio["raw_vault"]["exists"] is True
    assert minio["raw_vault"]["versioning_status"] == "Enabled"
    assert minio["raw_vault"]["object_lock_enabled"] is True
    assert minio["biz_assets"]["bucket"] == "biz-assets"
    assert minio["biz_assets"]["exists"] is True
    assert minio["error"] is None


@pytest.mark.integration
async def test_healthz_root_alias_live_healthy_with_request_id(async_client: AsyncClient) -> None:
    """Root /healthz alias satisfies Spec 07 DoD and propagates X-Request-Id."""
    custom_trace = "req-dev001health"
    resp = await async_client.get("/healthz", headers={"X-Request-Id": custom_trace})
    assert resp.status_code == 200
    assert resp.headers.get("X-Request-Id") == custom_trace

    body = resp.json()
    assert body["code"] == 0
    assert body["trace_id"] == custom_trace
    assert body["data"]["status"] == "healthy"


@pytest.mark.unit
@pytest.mark.parametrize("failing_dep", ["postgres", "redis", "minio"])
async def test_healthz_returns_503_and_50301_when_any_dependency_down(
    async_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    failing_dep: str,
) -> None:
    """Any failed dependency probe returns HTTP 503 with business code 50301 and degraded data."""

    async def fake_pg(_settings: Settings | None = None) -> PostgresProbeStatus:
        if failing_dep == "postgres":
            return PostgresProbeStatus(
                ok=False,
                latency_ms=3000.0,
                error="TimeoutError: postgres unreachable",
            )
        return _ok_pg()

    async def fake_redis(_settings: Settings | None = None) -> RedisProbeStatus:
        if failing_dep == "redis":
            return RedisProbeStatus(
                ok=False,
                latency_ms=3000.0,
                db_index=0,
                error="ConnectionError: redis unreachable",
            )
        return _ok_redis()

    async def fake_minio(_settings: Settings | None = None) -> MinioProbeStatus:
        if failing_dep == "minio":
            return MinioProbeStatus(
                ok=False,
                latency_ms=15.0,
                endpoint="http://localhost:9000",
                raw_vault=MinioRawVaultStatus(
                    bucket="raw-vault",
                    exists=True,
                    versioning_status="Enabled",
                    object_lock_enabled=False,
                ),
                biz_assets=MinioBizAssetsStatus(bucket="biz-assets", exists=True),
                error="raw-vault Object Lock not Enabled",
            )
        return _ok_minio()

    monkeypatch.setattr(health_module, "probe_postgres", fake_pg)
    monkeypatch.setattr(health_module, "probe_redis", fake_redis)
    monkeypatch.setattr(health_module, "probe_minio", fake_minio)

    resp = await async_client.get("/api/v1/healthz")
    assert resp.status_code == 503

    body = resp.json()
    assert body["code"] == 50301
    assert failing_dep in body["message"]
    assert body["trace_id"].startswith("req-")
    assert body["data"]["status"] == "degraded"
    assert body["data"]["dependencies"][failing_dep]["ok"] is False

    # Root alias must behave identically on 503
    alias_resp = await async_client.get("/healthz")
    assert alias_resp.status_code == 503
    assert alias_resp.json()["code"] == 50301


@pytest.mark.unit
def test_settings_sanitize_text_scrubs_secrets() -> None:
    """Diagnostic errors never leak DB passwords or S3 secret keys."""
    cfg = Settings(
        S3_SECRET_KEY="super_secret_s3_key",
        S3_RAW_WRITER_SECRET_KEY="raw_writer_super_secret",
        JWT_SECRET_KEY="jwt_secret_value_123456",
    )
    raw = (
        "Failed connecting postgresql+asyncpg://app_rw_user:app_dev_rw_password@localhost:5432/db "
        "with key super_secret_s3_key and raw_writer_super_secret"
    )
    scrubbed = cfg.sanitize_text(raw)
    assert "app_dev_rw_password" not in scrubbed
    assert "super_secret_s3_key" not in scrubbed
    assert "raw_writer_super_secret" not in scrubbed
    assert "***" in scrubbed
