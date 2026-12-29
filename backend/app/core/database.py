"""Async SQLAlchemy 2.0 database engine strictly bound to app_rw_user (DATABASE_APP_URL)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings, get_settings
from app.schemas.health import PostgresProbeStatus

EXPECTED_DB_USER = "app_rw_user"
MIN_BASELINE_TABLES = 23
EXPECTED_TABLE_COUNT = 23
MIN_BASELINE_RULES = 60

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def create_app_engine(settings: Settings | None = None) -> AsyncEngine:
    """Create an AsyncEngine using least-privilege DATABASE_APP_URL."""
    cfg = settings or get_settings()
    return create_async_engine(
        cfg.DATABASE_APP_URL,
        echo=cfg.DB_ECHO,
        pool_pre_ping=True,
        pool_size=cfg.DB_POOL_SIZE,
        max_overflow=cfg.DB_MAX_OVERFLOW,
        connect_args={"server_settings": {"timezone": cfg.TZ}},
    )


def init_db_engine(settings: Settings | None = None) -> AsyncEngine:
    """Initialize global runtime AsyncEngine and session factory."""
    global _engine, _session_factory
    if _engine is None:
        _engine = create_app_engine(settings)
        _session_factory = async_sessionmaker(
            bind=_engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
    return _engine


def get_engine() -> AsyncEngine:
    """Return initialized AsyncEngine (lazily created if needed)."""
    return init_db_engine()


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return initialized async_sessionmaker."""
    init_db_engine()
    assert _session_factory is not None
    return _session_factory


async def dispose_db_engine() -> None:
    """Cleanly dispose global AsyncEngine connection pool."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding an async SQLAlchemy session."""
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def probe_postgres(settings: Settings | None = None) -> PostgresProbeStatus:
    """Actively probe PostgreSQL 16 via app_rw_user, verifying tables, rules, and pgvector."""
    cfg = settings or get_settings()
    start = time.perf_counter()

    async def _run_probe() -> PostgresProbeStatus:
        engine = get_engine()
        async with engine.connect() as conn:
            identity_row = (
                await conn.execute(text("SELECT current_user, current_database()"))
            ).one()
            current_user = str(identity_row[0])
            database_name = str(identity_row[1])

            table_count = int(
                (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM information_schema.tables "
                            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' "
                            "AND table_name <> 'alembic_version'"
                        )
                    )
                ).scalar_one()
            )

            rule_seed_count = int(
                (
                    await conn.execute(
                        text(
                            "SELECT COUNT(*) FROM cfg_check_rule_dict "
                            "WHERE is_enabled = TRUE AND is_deleted = FALSE"
                        )
                    )
                ).scalar_one()
            )

            vec_row = (
                await conn.execute(
                    text(
                        "SELECT "
                        "EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector'), "
                        "EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"
                    )
                )
            ).one()
            pgvector_available = bool(vec_row[0])
            pgvector_installed = bool(vec_row[1])

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        issues: list[str] = []
        if current_user != EXPECTED_DB_USER:
            issues.append(f"expected current_user={EXPECTED_DB_USER}, got {current_user}")
        if table_count < MIN_BASELINE_TABLES:
            issues.append(f"expected >={MIN_BASELINE_TABLES} tables, got {table_count}")
        if rule_seed_count < MIN_BASELINE_RULES:
            issues.append(f"expected >={MIN_BASELINE_RULES} seed rules, got {rule_seed_count}")

        return PostgresProbeStatus(
            ok=len(issues) == 0,
            latency_ms=latency_ms,
            current_user=current_user,
            database=database_name,
            table_count=table_count,
            expected_table_count=EXPECTED_TABLE_COUNT,
            rule_seed_count=rule_seed_count,
            pgvector_available=pgvector_available,
            pgvector_installed=pgvector_installed,
            error="; ".join(issues) if issues else None,
        )

    try:
        return await asyncio.wait_for(_run_probe(), timeout=cfg.HEALTH_PROBE_TIMEOUT_SEC)
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return PostgresProbeStatus(
            ok=False,
            latency_ms=latency_ms,
            error=cfg.sanitize_text(f"{type(exc).__name__}: {exc}"),
        )
