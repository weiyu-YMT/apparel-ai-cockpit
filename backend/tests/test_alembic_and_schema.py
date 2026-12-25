"""DEV-002 Alembic migration lifecycle, fresh-DB roundtrip, and ORM-to-PG16 schema parity tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import pytest
from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Integer,
    Numeric,
    String,
    Text,
    inspect,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.models import ALL_ORM_MODELS, Base, GovAuditLog
from app.models.visual import PgVector

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEMP_DB_NAME = "apparel_cockpit_alembic_test"
EXPECTED_HEAD_REV = "20261226_0003"


def _replace_db_name(url: str, new_db: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{new_db}", parts.query, parts.fragment))


def _run_alembic(
    *args: str,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _normalize_sql_type(sa_type: Any) -> str:
    """Normalize SQLAlchemy / reflected PG column types for 1:1 structural parity assertions."""
    if isinstance(sa_type, JSONB):
        return "JSONB"
    if isinstance(sa_type, PgVector):
        return f"VECTOR({sa_type.dimensions})"
    if isinstance(sa_type, Numeric):
        return f"NUMERIC({sa_type.precision},{sa_type.scale})"
    if isinstance(sa_type, String):
        return f"VARCHAR({sa_type.length})"
    if isinstance(sa_type, Text):
        return "TEXT"
    if isinstance(sa_type, BigInteger):
        return "BIGINT"
    if isinstance(sa_type, Integer):
        return "INTEGER"
    if isinstance(sa_type, Boolean):
        return "BOOLEAN"
    if isinstance(sa_type, DateTime):
        return f"TIMESTAMPTZ({bool(sa_type.timezone)})"
    if isinstance(sa_type, Date):
        return "DATE"
    return str(sa_type).upper()


@pytest.mark.unit
def test_all_22_models_registered_and_version_id_col_configured() -> None:
    """Verify all 23 domain tables (22 V1.0 baseline + 1 V1.2 pgvector HNSW) are registered."""
    assert len(ALL_ORM_MODELS) == 23
    assert len(Base.metadata.tables) == 23

    for model in ALL_ORM_MODELS:
        mapper = inspect(model)
        if model is GovAuditLog:
            assert mapper.version_id_col is None
            assert "version" not in model.__table__.c
        else:
            assert mapper.version_id_col is model.__table__.c.version


@pytest.mark.unit
def test_alembic_env_fail_fast_rejects_empty_or_app_rw_user_admin_url() -> None:
    """migrations/env.py strictly requires DATABASE_ADMIN_URL and rejects app_rw_user."""
    empty_res = _run_alembic("current", extra_env={"DATABASE_ADMIN_URL": ""})
    assert empty_res.returncode != 0
    combined_empty = f"{empty_res.stdout}\n{empty_res.stderr}"
    assert "DATABASE_ADMIN_URL" in combined_empty

    app_user_url = "postgresql+asyncpg://app_rw_user:app_dev_rw_password@localhost:5432/apparel_cockpit"
    app_user_res = _run_alembic("current", extra_env={"DATABASE_ADMIN_URL": app_user_url})
    assert app_user_res.returncode != 0
    combined_app = f"{app_user_res.stdout}\n{app_user_res.stderr}"
    assert "app_rw_user" in combined_app or "DATABASE_ADMIN_URL" in combined_app


@pytest.mark.integration
def test_live_db_alembic_current_head_and_check_clean() -> None:
    """Live apparel_cockpit is at head revision and alembic check detects zero structural drift."""
    curr = _run_alembic("current")
    assert curr.returncode == 0, f"alembic current failed:\n{curr.stdout}\n{curr.stderr}"
    assert EXPECTED_HEAD_REV in curr.stdout
    assert "(head)" in curr.stdout

    chk = _run_alembic("check")
    assert chk.returncode == 0, f"alembic check failed:\n{chk.stdout}\n{chk.stderr}"


@pytest.mark.integration
async def test_orm_metadata_matches_live_postgresql_schema_1_to_1() -> None:
    """Reflect all 22 tables from live PG16 and assert 1:1 parity with SQLAlchemy Base.metadata."""
    engine = create_async_engine(get_settings().DATABASE_APP_URL)
    try:
        async with engine.connect() as conn:
            def _inspect_live(sync_conn: Any) -> dict[str, Any]:
                insp = inspect(sync_conn)
                tables = set(insp.get_table_names(schema="public"))
                details: dict[str, Any] = {"tables": tables, "per_table": {}}
                for tname in sorted(tables - {"alembic_version"}):
                    details["per_table"][tname] = {
                        "columns": insp.get_columns(tname, schema="public"),
                        "pk": insp.get_pk_constraint(tname, schema="public"),
                        "fks": insp.get_foreign_keys(tname, schema="public"),
                        "indexes": insp.get_indexes(tname, schema="public"),
                        "uniques": insp.get_unique_constraints(tname, schema="public"),
                    }
                return details

            live = await conn.run_sync(_inspect_live)
    finally:
        await engine.dispose()

    expected_tables = set(Base.metadata.tables.keys())
    live_domain_tables = live["tables"] - {"alembic_version"}
    assert live_domain_tables == expected_tables
    assert len(live_domain_tables) == 23

    explicit_index_count = 0
    for tname, orm_table in Base.metadata.tables.items():
        pg_info = live["per_table"][tname]

        # 1. Exact column names, nullability, and SQL types/precision/scale
        pg_cols = {c["name"]: c for c in pg_info["columns"]}
        orm_cols = {c.name: c for c in orm_table.columns}
        assert set(pg_cols.keys()) == set(orm_cols.keys()), f"Column mismatch on {tname}"

        for col_name, orm_col in orm_cols.items():
            pg_col = pg_cols[col_name]
            assert bool(pg_col["nullable"]) == bool(orm_col.nullable), (
                f"Nullability mismatch on {tname}.{col_name}"
            )
            assert _normalize_sql_type(pg_col["type"]) == _normalize_sql_type(orm_col.type), (
                f"Type mismatch on {tname}.{col_name}: PG={pg_col['type']!r} vs ORM={orm_col.type!r}"
            )

        # 2. Primary key parity
        assert pg_info["pk"]["constrained_columns"] == [c.name for c in orm_table.primary_key.columns]

        # 3. Foreign key parity (RESTRICT on update & delete)
        pg_fks = {fk["name"]: fk for fk in pg_info["fks"]}
        orm_fks = {fk.name: fk for fk in orm_table.foreign_key_constraints}
        assert set(pg_fks.keys()) == set(orm_fks.keys()), f"FK mismatch on {tname}"
        for fk_name, orm_fk in orm_fks.items():
            pg_fk = pg_fks[fk_name]
            assert pg_fk["constrained_columns"] == [c.name for c in orm_fk.columns]
            assert pg_fk["referred_table"] == orm_fk.referred_table.name
            assert pg_fk["options"].get("ondelete") == "RESTRICT"
            assert pg_fk["options"].get("onupdate") == "RESTRICT"

        # 4. Explicit indexes parity (all 12 custom indexes)
        pg_indexes = {idx["name"]: idx for idx in pg_info["indexes"]}
        for orm_idx in orm_table.indexes:
            assert orm_idx.name in pg_indexes, f"Missing index {orm_idx.name} on {tname}"
            pg_idx = pg_indexes[orm_idx.name]
            assert bool(pg_idx["unique"]) == bool(orm_idx.unique)
            explicit_index_count += 1

    assert explicit_index_count == 14


@pytest.mark.integration
async def test_fresh_db_alembic_upgrade_downgrade_roundtrip_and_prod_guard() -> None:
    """End-to-end zero-to-head Alembic verification on an isolated temporary database."""
    settings = get_settings()
    maint_url = _replace_db_name(settings.DATABASE_ADMIN_URL, "postgres")
    temp_admin_url = _replace_db_name(settings.DATABASE_ADMIN_URL, TEMP_DB_NAME)
    temp_app_url = _replace_db_name(settings.DATABASE_APP_URL, TEMP_DB_NAME)

    maint_engine = create_async_engine(maint_url, isolation_level="AUTOCOMMIT")
    try:
        async with maint_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": TEMP_DB_NAME},
            )
            await conn.execute(text(f"DROP DATABASE IF EXISTS {TEMP_DB_NAME}"))
            await conn.execute(text(f"CREATE DATABASE {TEMP_DB_NAME}"))

        # 1. Clean zero-to-head upgrade
        up_res = _run_alembic("upgrade", "head", extra_env={"DATABASE_ADMIN_URL": temp_admin_url})
        assert up_res.returncode == 0, f"Fresh upgrade failed:\n{up_res.stdout}\n{up_res.stderr}"

        # 2. Verify pgvector, 22 tables, 12 explicit indexes, and exact 60-rule seed breakdown
        admin_engine = create_async_engine(temp_admin_url)
        try:
            async with admin_engine.connect() as conn:
                vec_installed = (
                    await conn.execute(
                        text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
                    )
                ).scalar_one()
                assert vec_installed is True

                table_count = (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM information_schema.tables "
                            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
                            "AND table_name <> 'alembic_version'"
                        )
                    )
                ).scalar_one()
                assert table_count == 23

                idx_count = (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM pg_indexes "
                            "WHERE schemaname = 'public' "
                            "AND (indexname LIKE 'idx_%' OR indexname = 'uk_gov_alert_active_dedup')"
                        )
                    )
                ).scalar_one()
                assert idx_count == 14

                total_rules = (
                    await conn.execute(text("SELECT COUNT(*) FROM cfg_check_rule_dict"))
                ).scalar_one()
                assert total_rules == 60

                tier_rows = (
                    await conn.execute(
                        text(
                            "SELECT item_tier, COUNT(*) FROM cfg_check_rule_dict "
                            "GROUP BY item_tier"
                        )
                    )
                ).all()
                assert dict(tier_rows) == {"EMP_EXEC": 27, "MGMT_CHECK": 30, "GM_SUMMARY": 3}

                sev_rows = (
                    await conn.execute(
                        text(
                            "SELECT severity_level, COUNT(*) FROM cfg_check_rule_dict "
                            "WHERE item_tier = 'MGMT_CHECK' GROUP BY severity_level"
                        )
                    )
                ).all()
                assert dict(sev_rows) == {"HIGH": 7, "MEDIUM": 17, "LOW": 6}

                dept_rows = (
                    await conn.execute(
                        text(
                            "SELECT dept_name, COUNT(*) FROM cfg_check_rule_dict "
                            "GROUP BY dept_name"
                        )
                    )
                ).all()
                assert dict(dept_rows) == {
                    "商品组": 12,
                    "视觉组": 16,
                    "运营组": 16,
                    "采购组": 12,
                    "客服组": 4,
                }

                # Verify ALTER DEFAULT PRIVILEGES on a newly created postgres table
                await conn.execute(
                    text(
                        "CREATE TABLE _dev002_default_priv_probe "
                        "(id SERIAL PRIMARY KEY, val VARCHAR(32) NOT NULL)"
                    )
                )
                await conn.commit()
        finally:
            await admin_engine.dispose()

        # Verify app_rw_user works on scratch table (SELECT/INSERT/UPDATE ok, DELETE denied)
        # AND alembic_version lockdown (SELECT ok, INSERT/UPDATE/DELETE denied)
        app_engine = create_async_engine(temp_app_url)
        try:
            async with app_engine.connect() as conn:
                tx = await conn.begin()
                try:
                    new_id = (
                        await conn.execute(
                            text(
                                "INSERT INTO _dev002_default_priv_probe (val) "
                                "VALUES ('ok') RETURNING id"
                            )
                        )
                    ).scalar_one()
                    assert new_id == 1

                    await conn.execute(
                        text(
                            "UPDATE _dev002_default_priv_probe SET val = 'updated' WHERE id = :id"
                        ),
                        {"id": new_id},
                    )

                    with pytest.raises(DBAPIError) as del_exc:
                        async with conn.begin_nested():
                            await conn.execute(
                                text("DELETE FROM _dev002_default_priv_probe WHERE id = :id"),
                                {"id": new_id},
                            )
                    assert "permission denied" in str(del_exc.value).lower()

                    ver = (
                        await conn.execute(text("SELECT version_num FROM alembic_version"))
                    ).scalar_one()
                    assert ver == EXPECTED_HEAD_REV

                    for stmt in (
                        "INSERT INTO alembic_version (version_num) VALUES ('fake_rev')",
                        "UPDATE alembic_version SET version_num = 'fake_rev'",
                        "DELETE FROM alembic_version",
                    ):
                        with pytest.raises(DBAPIError) as av_exc:
                            async with conn.begin_nested():
                                await conn.execute(text(stmt))
                        assert "permission denied" in str(av_exc.value).lower()
                finally:
                    await tx.rollback()
        finally:
            await app_engine.dispose()

        # Clean up scratch table before testing downgrade
        admin_engine = create_async_engine(temp_admin_url)
        try:
            async with admin_engine.begin() as conn:
                await conn.execute(text("DROP TABLE IF EXISTS _dev002_default_priv_probe"))
        finally:
            await admin_engine.dispose()

        # 3. Verify downgrade is strictly blocked in production
        prod_down = _run_alembic(
            "downgrade",
            "base",
            extra_env={"DATABASE_ADMIN_URL": temp_admin_url, "APP_ENV": "production"},
        )
        assert prod_down.returncode != 0
        assert "production" in f"{prod_down.stdout}\n{prod_down.stderr}".lower()

        # 4. Verify downgrade base -> re-upgrade head roundtrip in dev/test
        down_res = _run_alembic(
            "downgrade",
            "base",
            extra_env={"DATABASE_ADMIN_URL": temp_admin_url, "APP_ENV": "development"},
        )
        assert down_res.returncode == 0, f"Downgrade failed:\n{down_res.stdout}\n{down_res.stderr}"

        admin_engine = create_async_engine(temp_admin_url)
        try:
            async with admin_engine.connect() as conn:
                rem = (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM information_schema.tables "
                            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
                            "AND table_name <> 'alembic_version'"
                        )
                    )
                ).scalar_one()
                assert rem == 0
        finally:
            await admin_engine.dispose()

        reup_res = _run_alembic("upgrade", "head", extra_env={"DATABASE_ADMIN_URL": temp_admin_url})
        assert reup_res.returncode == 0, f"Re-upgrade failed:\n{reup_res.stdout}\n{reup_res.stderr}"

        admin_engine = create_async_engine(temp_admin_url)
        try:
            async with admin_engine.connect() as conn:
                restored_tables = (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM information_schema.tables "
                            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
                            "AND table_name <> 'alembic_version'"
                        )
                    )
                ).scalar_one()
                restored_rules = (
                    await conn.execute(text("SELECT COUNT(*) FROM cfg_check_rule_dict"))
                ).scalar_one()
                assert restored_tables == 23
                assert restored_rules == 60
        finally:
            await admin_engine.dispose()
    finally:
        async with maint_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": TEMP_DB_NAME},
            )
            await conn.execute(text(f"DROP DATABASE IF EXISTS {TEMP_DB_NAME}"))
        await maint_engine.dispose()
