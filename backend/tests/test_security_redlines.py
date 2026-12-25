"""Live security redline tests: PostgreSQL app_rw_user privilege denial & MinIO raw-vault immutability."""

from __future__ import annotations

import hashlib
import uuid

import pytest
from botocore.exceptions import ClientError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.core.database import create_app_engine
from app.core.storage import RawVaultImmutableError, StorageManager


@pytest.mark.integration
async def test_pg_app_rw_user_denies_update_and_delete_on_audit_and_loan_logs() -> None:
    """REQ-005/018/030: app_rw_user can INSERT gov_audit_log, but UPDATE/DELETE are physically denied."""
    engine = create_app_engine(get_settings())
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                user = (await conn.execute(text("SELECT current_user"))).scalar_one()
                assert user == "app_rw_user"

                # 1. INSERT into gov_audit_log MUST succeed (rolled back at end so DB stays clean)
                trace_id = f"req-test{uuid.uuid4().hex[:8]}"
                inserted_id = (
                    await conn.execute(
                        text(
                            "INSERT INTO gov_audit_log "
                            "(trace_id, module_code, action_code, entity_type, entity_id, "
                            "operator_id, operator_name_role, client_ip) "
                            "VALUES (:trace_id, 'M00_INFRA', 'DEV001_PRIV_TEST', 'health', '1', "
                            "0, 'system_test', '127.0.0.1') RETURNING id"
                        ),
                        {"trace_id": trace_id},
                    )
                ).scalar_one()
                assert inserted_id > 0

                # 2. UPDATE gov_audit_log MUST be denied by PostgreSQL
                with pytest.raises(DBAPIError) as update_exc:
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "UPDATE gov_audit_log SET action_code = 'TAMPERED' WHERE id = :id"
                            ),
                            {"id": inserted_id},
                        )
                assert "permission denied" in str(update_exc.value).lower()

                # 3. DELETE FROM gov_audit_log MUST be denied by PostgreSQL
                with pytest.raises(DBAPIError) as delete_exc:
                    async with conn.begin_nested():
                        await conn.execute(
                            text("DELETE FROM gov_audit_log WHERE id = :id"),
                            {"id": inserted_id},
                        )
                assert "permission denied" in str(delete_exc.value).lower()

                # 4. UPDATE & DELETE on prod_sample_loan_log MUST be denied
                with pytest.raises(DBAPIError) as loan_upd_exc:
                    async with conn.begin_nested():
                        await conn.execute(
                            text(
                                "UPDATE prod_sample_loan_log SET condition_remark = 'tamper' "
                                "WHERE id = -1"
                            )
                        )
                assert "permission denied" in str(loan_upd_exc.value).lower()

                with pytest.raises(DBAPIError) as loan_del_exc:
                    async with conn.begin_nested():
                        await conn.execute(
                            text("DELETE FROM prod_sample_loan_log WHERE id = -1")
                        )
                assert "permission denied" in str(loan_del_exc.value).lower()

                # 5. Physical DELETE on regular business/config tables MUST be denied
                with pytest.raises(DBAPIError) as biz_del_exc:
                    async with conn.begin_nested():
                        await conn.execute(
                            text("DELETE FROM cfg_check_rule_dict WHERE id = -1")
                        )
                assert "permission denied" in str(biz_del_exc.value).lower()
            finally:
                await tx.rollback()
    finally:
        await engine.dispose()


@pytest.mark.integration
def test_minio_app_s3_user_cannot_put_or_delete_raw_vault() -> None:
    """Default app_s3_user has STRICT READ-ONLY access to raw-vault (PUT and DELETE -> 403)."""
    settings = get_settings()
    storage = StorageManager(settings)
    try:
        bucket = settings.S3_BUCKET_RAW_VAULT
        probe_key = f"_pytest/denied-{uuid.uuid4().hex[:8]}.txt"

        with pytest.raises(ClientError) as put_exc:
            storage.default_client.put_object(
                Bucket=bucket,
                Key=probe_key,
                Body=b"unauthorized-write",
            )
        assert put_exc.value.response["ResponseMetadata"]["HTTPStatusCode"] == 403
        assert put_exc.value.response["Error"]["Code"] == "AccessDenied"

        with pytest.raises(ClientError) as del_exc:
            storage.default_client.delete_object(Bucket=bucket, Key=probe_key)
        assert del_exc.value.response["ResponseMetadata"]["HTTPStatusCode"] == 403
        assert del_exc.value.response["Error"]["Code"] == "AccessDenied"
    finally:
        storage.close()


@pytest.mark.integration
async def test_minio_raw_vault_writer_write_once_blocks_overwrite_and_delete() -> None:
    """REQ-021: raw_vault_writer archives once (SHA-256), rejects overwrite (412) & DELETE (403)."""
    settings = get_settings()
    storage = StorageManager(settings)
    try:
        key = f"_pytest/dev001-raw-{uuid.uuid4().hex[:10]}.bin"
        original_bytes = b"apparel-raw-photo-immutable-bytes-v1"
        expected_sha256 = hashlib.sha256(original_bytes).hexdigest()

        # 1. Initial write-once archive via raw_vault_writer succeeds
        result = await storage.put_raw_vault_object(
            key,
            original_bytes,
            content_type="application/octet-stream",
            metadata={"spu_code": "SPU-2026AW-088"},
        )
        assert result.bucket == settings.S3_BUCKET_RAW_VAULT
        assert result.key == key
        assert result.sha256 == expected_sha256
        assert result.version_id is not None
        assert result.size_bytes == len(original_bytes)

        # 2. Read back via default read-only app_s3_user succeeds and matches byte-for-byte
        fetched = await storage.get_raw_vault_object(key)
        assert fetched == original_bytes

        # 3. Attempting PUT overwrite on the same key MUST fail with 412 PreconditionFailed
        with pytest.raises(RawVaultImmutableError) as overwrite_exc:
            await storage.put_raw_vault_object(key, b"tampered-overwrite-attempt")
        assert overwrite_exc.value.s3_status_code == 412
        assert overwrite_exc.value.s3_error_code == "PreconditionFailed"

        # Original object remains 100% untouched
        assert await storage.get_raw_vault_object(key) == original_bytes

        # 4. Attempting DELETE (unversioned & versioned) via raw_vault_writer MUST fail with 403
        with pytest.raises(ClientError) as del_exc:
            storage.raw_writer_client.delete_object(
                Bucket=settings.S3_BUCKET_RAW_VAULT,
                Key=key,
            )
        assert del_exc.value.response["ResponseMetadata"]["HTTPStatusCode"] == 403
        assert del_exc.value.response["Error"]["Code"] == "AccessDenied"

        with pytest.raises(ClientError) as del_ver_exc:
            storage.raw_writer_client.delete_object(
                Bucket=settings.S3_BUCKET_RAW_VAULT,
                Key=key,
                VersionId=result.version_id,
            )
        assert del_ver_exc.value.response["ResponseMetadata"]["HTTPStatusCode"] == 403
        assert del_ver_exc.value.response["Error"]["Code"] == "AccessDenied"
    finally:
        storage.close()


@pytest.mark.integration
async def test_minio_biz_assets_supports_rw_and_delete() -> None:
    """Working bucket biz-assets permits normal PUT/GET/DELETE for app_s3_user."""
    storage = StorageManager(get_settings())
    key = f"_pytest/dev001-biz-{uuid.uuid4().hex[:10]}.txt"
    payload = b"working-asset-preview"
    try:
        meta = await storage.put_biz_asset(key, payload, content_type="text/plain")
        assert meta["bucket"] == "biz-assets"
        assert meta["size_bytes"] == len(payload)

        downloaded = await storage.get_biz_asset(key)
        assert downloaded == payload

        await storage.delete_biz_asset(key)
    finally:
        storage.close()
