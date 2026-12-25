"""Add nullable password_hash column to sys_user for DEV-003 local Argon2id authentication.

Revision ID: 20261225_0002
Revises: 20261225_0001
Create Date: 2026-12-25 12:08:00
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from dotenv import dotenv_values

# revision identifiers, used by Alembic.
revision: str = "20261225_0002"
down_revision: str | Sequence[str] | None = "20261225_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _resolve_app_env() -> str:
    """Determine current APP_ENV from process environment or repo .env."""
    if "APP_ENV" in os.environ:
        return os.environ["APP_ENV"].strip().lower()
    env_path = _REPO_ROOT / ".env"
    if env_path.is_file():
        return (dotenv_values(env_path).get("APP_ENV") or "").strip().lower()
    return ""


def upgrade() -> None:
    """Add nullable password_hash column to sys_user without modifying 05_schema_ddl_init.sql."""
    op.add_column(
        "sys_user",
        sa.Column("password_hash", sa.String(length=255), nullable=True),
    )


def downgrade() -> None:
    """Drop sys_user.password_hash column (blocked in production)."""
    if _resolve_app_env() == "production":
        raise RuntimeError(
            "Refusing to execute downgrade() for revision 20261225_0002 when APP_ENV=production."
        )

    op.drop_column("sys_user", "password_hash")
