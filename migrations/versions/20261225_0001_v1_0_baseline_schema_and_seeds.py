"""V1.0 baseline schema (22 tables, 12 indexes), 60 rule seeds, pgvector and app_rw_user privileges.

Revision ID: 20261225_0001
Revises:
Create Date: 2026-12-25 11:45:00
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from pathlib import Path

from alembic import context, op
from dotenv import dotenv_values
from sqlalchemy.util.concurrency import await_only

# revision identifiers, used by Alembic.
revision: str = "20261225_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MIGRATIONS_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _MIGRATIONS_DIR.parent
_SQL_DIR = _MIGRATIONS_DIR / "sql"

_HARDCODED_GRANT_CONNECT = "GRANT CONNECT ON DATABASE apparel_cockpit TO app_rw_user;"
_DYNAMIC_GRANT_CONNECT = """DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO app_rw_user', current_database());
END
$$;"""

_POST_PRIVILEGES_SQL = """
-- Ensure future tables and sequences created by postgres via Alembic inherit least-privilege app_rw_user access.
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE ON TABLES TO app_rw_user;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO app_rw_user;

-- Lock down Alembic migration metadata table so app_rw_user can only read (never mutate) schema version state.
REVOKE ALL ON TABLE alembic_version FROM app_rw_user;
GRANT SELECT ON TABLE alembic_version TO app_rw_user;
"""

# Reverse topological FK dependency order matching migrations/sql/05_schema_ddl_init.sql.
_TABLES_REVERSE_FK_ORDER: tuple[str, ...] = (
    "ops_channel_metric_daily",
    "ops_pending_order_aging",
    "vis_shop_banner_patrol",
    "gov_audit_log",
    "gov_alert_ticket",
    "cs_script_and_qc_review",
    "proc_purchase_inbound_diff",
    "proc_purchase_order",
    "ops_report_and_knowledge",
    "ops_review_competitor_insight",
    "ops_channel_inventory_snap",
    "ops_channel_listing",
    "vis_asset_package",
    "prod_sample_loan_log",
    "prod_sample_garment",
    "prod_live_schedule_item",
    "prod_sku_master",
    "prod_spu_master",
    "sup_fulfillment_incident",
    "sup_supplier_profile",
    "cfg_check_rule_dict",
    "sys_user",
)


def _strip_outer_transaction(sql: str) -> str:
    """Strip exact top-level BEGIN; and COMMIT; wrapper lines so Alembic owns the transaction."""
    cleaned = re.sub(r"(?im)^\s*BEGIN;\s*$", "", sql)
    cleaned = re.sub(r"(?im)^\s*COMMIT;\s*$", "", cleaned)
    return cleaned.strip()


def _adapt_privileges_sql(sql: str) -> str:
    """Adapt hardcoded database name in 02_app_role_privileges.sql to current_database() in memory."""
    if _HARDCODED_GRANT_CONNECT in sql:
        return sql.replace(_HARDCODED_GRANT_CONNECT, _DYNAMIC_GRANT_CONNECT, 1)
    return sql


def _exec_sql_script(sql: str) -> None:
    """Execute a multi-statement PostgreSQL script cleanly via asyncpg simple query protocol."""
    script = sql.strip()
    if not script:
        return
    if context.is_offline_mode():
        op.execute(script)
        return

    sync_conn = op.get_bind()
    raw_driver_conn = getattr(sync_conn.connection, "driver_connection", None)
    if raw_driver_conn is not None and hasattr(raw_driver_conn, "execute"):
        await_only(raw_driver_conn.execute(script))
    else:
        sync_conn.exec_driver_sql(script)


def _resolve_app_env() -> str:
    """Determine current APP_ENV from process environment or repo .env."""
    if "APP_ENV" in os.environ:
        return os.environ["APP_ENV"].strip().lower()
    env_path = _REPO_ROOT / ".env"
    if env_path.is_file():
        return (dotenv_values(env_path).get("APP_ENV") or "").strip().lower()
    return ""


def upgrade() -> None:
    """Apply baseline extensions, 22-table DDL + 60 rule seeds, and least-privilege role hardening."""
    extensions_sql = (_SQL_DIR / "00_extensions.sql").read_text(encoding="utf-8")
    schema_and_seeds_sql = _strip_outer_transaction(
        (_SQL_DIR / "05_schema_ddl_init.sql").read_text(encoding="utf-8")
    )
    privileges_sql = _adapt_privileges_sql(
        (_SQL_DIR / "02_app_role_privileges.sql").read_text(encoding="utf-8")
    )

    _exec_sql_script(extensions_sql)
    _exec_sql_script(schema_and_seeds_sql)
    _exec_sql_script(privileges_sql)
    _exec_sql_script(_POST_PRIVILEGES_SQL)


def downgrade() -> None:
    """Drop all 22 baseline tables in reverse FK dependency order (blocked in production)."""
    if _resolve_app_env() == "production":
        raise RuntimeError(
            "Refusing to execute V1.0 baseline downgrade() when APP_ENV=production."
        )

    drop_sql = "\n".join(
        f"DROP TABLE IF EXISTS {table_name} RESTRICT;"
        for table_name in _TABLES_REVERSE_FK_ORDER
    )
    _exec_sql_script(drop_sql)
