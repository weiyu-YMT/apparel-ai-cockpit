"""Add vis_image_vector_index pgvector(512) HNSW table for DEV-031 CS image search (REQ-054).

Revision ID: 20261226_0003
Revises: 20261225_0002
Create Date: 2026-12-26 00:50:00
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

from alembic import op
from dotenv import dotenv_values

# revision identifiers, used by Alembic.
revision: str = "20261226_0003"
down_revision: str | Sequence[str] | None = "20261225_0002"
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
    """Create pgvector(512) HNSW table vis_image_vector_index with app_rw_user least privilege."""
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS vis_image_vector_index (
            id BIGSERIAL PRIMARY KEY,
            package_id BIGINT NOT NULL,
            spu_id BIGINT NOT NULL,
            spu_code VARCHAR(32) NOT NULL,
            slice_key VARCHAR(64) NOT NULL,
            slice_type VARCHAR(32) NOT NULL CHECK (
                slice_type IN (
                    'FULL_GARMENT',
                    'WHITE_BG',
                    'DETAIL_SLICE',
                    'CROP_UPPER_COLLAR',
                    'CROP_CENTER_FABRIC',
                    'CROP_LOWER_CUFF',
                    'CROP_LEFT_SLEEVE',
                    'CROP_RIGHT_SLEEVE'
                )
            ),
            slice_label VARCHAR(64) NOT NULL DEFAULT '',
            source_url VARCHAR(512) NOT NULL DEFAULT '',
            source_sha256 VARCHAR(64) NOT NULL DEFAULT '',
            embedding_model VARCHAR(48) NOT NULL DEFAULT 'apparel-multiscale-512-v1',
            embedding vector(512) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_by BIGINT NOT NULL DEFAULT 0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_by BIGINT NOT NULL DEFAULT 0,
            version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
            is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
            CONSTRAINT uk_vis_vec_pkg_slice UNIQUE (package_id, slice_key),
            CONSTRAINT fk_vis_vec_package_id FOREIGN KEY (package_id)
                REFERENCES vis_asset_package(id) ON UPDATE RESTRICT ON DELETE RESTRICT,
            CONSTRAINT fk_vis_vec_spu_id FOREIGN KEY (spu_id)
                REFERENCES prod_spu_master(id) ON UPDATE RESTRICT ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_vis_vec_spu_active
            ON vis_image_vector_index (spu_id, is_deleted)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_vis_vec_embedding_hnsw
            ON vis_image_vector_index USING hnsw (embedding vector_cosine_ops)
            WITH (m = 16, ef_construction = 64)
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON TABLE vis_image_vector_index TO app_rw_user")
    op.execute("GRANT USAGE, SELECT ON SEQUENCE vis_image_vector_index_id_seq TO app_rw_user")
    op.execute("REVOKE DELETE ON TABLE vis_image_vector_index FROM app_rw_user")


def downgrade() -> None:
    """Drop vis_image_vector_index table (strictly blocked in production)."""
    if _resolve_app_env() == "production":
        raise RuntimeError(
            "Refusing to execute downgrade() for revision 20261226_0003 when APP_ENV=production."
        )

    op.execute("DROP TABLE IF EXISTS vis_image_vector_index RESTRICT")
