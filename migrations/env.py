"""Alembic async migration environment for Apparel AI Cockpit (PostgreSQL 16 + asyncpg).

Security redline (GEMINI.md #2 / DEV-002):
- Migrations MUST execute exclusively via DATABASE_ADMIN_URL (admin/owner role).
- Never fall back to DATABASE_APP_URL, and fail fast if DATABASE_ADMIN_URL is empty
  or references least-privilege runtime role ``app_rw_user``.
"""

from __future__ import annotations

import asyncio
import os
import sys
from logging.config import fileConfig
from pathlib import Path
from typing import Any

from alembic import context
from alembic.operations import ops as alembic_ops
from dotenv import dotenv_values
from sqlalchemy import MetaData, pool
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import async_engine_from_config

_MIGRATIONS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _MIGRATIONS_DIR.parent
_BACKEND_DIR = _REPO_ROOT / "backend"


def _load_target_metadata() -> MetaData:
    """Import SQLAlchemy Base.metadata with all 22 models registered."""
    backend_str = str(_BACKEND_DIR)
    if backend_str not in sys.path:
        sys.path.insert(0, backend_str)
    from app.models import Base  # noqa: PLC0415

    return Base.metadata


def resolve_admin_database_url(config_url: str | None = None) -> str:
    """Resolve and validate DATABASE_ADMIN_URL for Alembic migrations.

    Priority:
    1. Explicit non-empty ``sqlalchemy.url`` injected programmatically on Alembic Config.
    2. ``DATABASE_ADMIN_URL`` environment variable (respected even when explicitly empty
       so fail-fast checks cannot silently bypass an empty env override).
    3. ``DATABASE_ADMIN_URL`` from repo-root ``.env`` file.

    Raises RuntimeError if missing/empty or pointing to ``app_rw_user``.
    """
    if config_url and config_url.strip():
        raw_url = config_url.strip()
    elif "DATABASE_ADMIN_URL" in os.environ:
        raw_url = os.environ["DATABASE_ADMIN_URL"].strip()
    else:
        env_path = _REPO_ROOT / ".env"
        env_values = dotenv_values(env_path) if env_path.is_file() else {}
        raw_url = (env_values.get("DATABASE_ADMIN_URL") or "").strip()

    if not raw_url:
        raise RuntimeError(
            "DATABASE_ADMIN_URL is required for Alembic migrations and cannot be empty. "
            "Never fall back to DATABASE_APP_URL."
        )

    parsed = make_url(raw_url)
    username = (parsed.username or "").strip().lower()
    if username == "app_rw_user" or "app_rw_user" in raw_url.lower():
        raise RuntimeError(
            "Alembic migrations MUST NOT run with least-privilege runtime role 'app_rw_user'. "
            "Configure DATABASE_ADMIN_URL with a privileged admin database role."
        )

    return raw_url


def include_object(
    obj: Any,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: Any,
) -> bool:
    """Exclude Alembic internal version table from schema diff checks."""
    return not (type_ == "table" and name == "alembic_version")


def _filter_non_comment_ops(operations: list[Any]) -> list[Any]:
    """Strip SQL SSOT comment-only ops while keeping 100% of structural diffs strict."""
    filtered: list[Any] = []
    for op_item in operations:
        if isinstance(op_item, (alembic_ops.CreateTableCommentOp, alembic_ops.DropTableCommentOp)):
            continue
        if isinstance(op_item, alembic_ops.AlterColumnOp):
            op_item.modify_comment = False
            if op_item.has_changes() or op_item.modify_name is not None:
                filtered.append(op_item)
            continue
        if isinstance(op_item, alembic_ops.ModifyTableOps):
            op_item.ops = _filter_non_comment_ops(list(op_item.ops))
            if op_item.ops:
                filtered.append(op_item)
            continue
        filtered.append(op_item)
    return filtered


def process_revision_directives(
    migration_context: Any,
    revision: Any,
    directives: list[Any],
) -> None:
    """Ignore PostgreSQL COMMENT diffs (SSOT lives in 05_schema_ddl_init.sql)."""
    for directive in directives:
        upgrade_ops_list = getattr(directive, "upgrade_ops_list", None)
        if not upgrade_ops_list:
            continue
        for upgrade_ops in upgrade_ops_list:
            upgrade_ops.ops = _filter_non_comment_ops(list(upgrade_ops.ops))


def run_migrations_offline(admin_url: str, target_metadata: MetaData) -> None:
    """Run migrations in 'offline' mode emitting SQL statements."""
    context.configure(
        url=admin_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=False,
        include_object=include_object,
        process_revision_directives=process_revision_directives,
    )

    with context.begin_transaction():
        context.run_migrations()


def _do_run_migrations(connection: Connection, target_metadata: MetaData) -> None:
    """Configure synchronous migration context inside AsyncConnection.run_sync."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=False,
        include_object=include_object,
        process_revision_directives=process_revision_directives,
    )

    with context.begin_transaction():
        context.run_migrations()


async def _run_async_migrations(admin_url: str, target_metadata: MetaData) -> None:
    """Create disposable async engine and run migrations online."""
    section = context.config.get_section(context.config.config_ini_section, {})
    section["sqlalchemy.url"] = admin_url

    connectable = async_engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    try:
        async with connectable.connect() as connection:
            await connection.run_sync(_do_run_migrations, target_metadata)
    finally:
        await connectable.dispose()


def run_migrations_online(admin_url: str, target_metadata: MetaData) -> None:
    """Run migrations in 'online' mode via asyncpg."""
    asyncio.run(_run_async_migrations(admin_url, target_metadata))


def _execute_from_alembic_context() -> None:
    """Entrypoint executed when Alembic invokes migrations/env.py."""
    config = context.config
    if config.config_file_name is not None:
        fileConfig(config.config_file_name, disable_existing_loggers=False)

    admin_url = resolve_admin_database_url(config.get_main_option("sqlalchemy.url"))
    config.set_main_option("sqlalchemy.url", admin_url.replace("%", "%%"))
    target_metadata = _load_target_metadata()

    if context.is_offline_mode():
        run_migrations_offline(admin_url, target_metadata)
    else:
        run_migrations_online(admin_url, target_metadata)


if hasattr(context, "config"):
    try:
        _execute_from_alembic_context()
    except AttributeError as exc:
        # Allow importing resolve_admin_database_url directly in unit tests outside Alembic context.
        if "EnvironmentContext" not in str(exc) and "_proxy" not in str(exc):
            raise
