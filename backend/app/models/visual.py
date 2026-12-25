"""Visual asset package (white-bg/color fidelity) and shop banner patrol ORM models."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from app.models.base import AuditVersionMixin, Base, version_check_constraint


class PgVector(UserDefinedType[str]):
    """PostgreSQL pgvector `vector(dim)` column type with clean Alembic reflection parity."""

    cache_ok = True

    def __init__(self, dimensions: int = 512) -> None:
        self.dimensions = int(dimensions)

    def get_col_spec(self, **kw: Any) -> str:
        return f"vector({self.dimensions})"

    def __repr__(self) -> str:
        return f"PgVector({self.dimensions})"


# Register `vector` in SQLAlchemy's PostgreSQL reflection registry so `alembic check` has 0 warnings/drift.
ischema_names["vector"] = PgVector


class VisAssetPackage(AuditVersionMixin, Base):
    """表 10: vis_asset_package (商品视觉素材齐套与AI白底图保真记录表)."""

    __tablename__ = "vis_asset_package"
    __table_args__ = (
        CheckConstraint("package_version >= 1", name="package_version"),
        CheckConstraint(
            "white_bg_route_mode IN ('PENDING','AI_BATCH','MANUAL_DESIGNER')",
            name="white_bg_route_mode",
        ),
        CheckConstraint("measured_delta_e IS NULL OR measured_delta_e >= 0", name="measured_delta_e"),
        CheckConstraint(
            "texture_ssim_score IS NULL OR texture_ssim_score BETWEEN 0 AND 1",
            name="texture_ssim_score",
        ),
        CheckConstraint(
            "color_audit_status IN ('UNAUDITED','APPROVED','REJECTED_RED_ALERT')",
            name="color_audit_status",
        ),
        CheckConstraint(
            "package_complete_status IN ('INCOMPLETE','COMPLETE')",
            name="package_complete_status",
        ),
        version_check_constraint(),
        UniqueConstraint("spu_id", "package_version", name="uk_vis_pkg_spu_ver"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    spu_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_spu_master.id",
            name="fk_vis_asset_package_spu_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    spu_code: Mapped[str] = mapped_column(String(32), nullable=False)
    package_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    raw_archive_urls_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    raw_sha256_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    main_1x1_urls_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    main_3x4_urls_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    white_bg_urls_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    skc_color_imgs_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    detail_slices_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    white_bg_route_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", server_default=text("'PENDING'")
    )
    lighting_benchmark_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: {"max_delta_e": 2.5},
        server_default=text("'{\"max_delta_e\":2.5}'::jsonb"),
    )
    measured_delta_e: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    texture_ssim_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    color_audit_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="UNAUDITED", server_default=text("'UNAUDITED'")
    )
    package_complete_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="INCOMPLETE", server_default=text("'INCOMPLETE'")
    )
    image_feature_embedding: Mapped[Any | None] = mapped_column(JSONB, nullable=True)


class VisShopBannerPatrol(AuditVersionMixin, Base):
    """表 20: vis_shop_banner_patrol (店铺首页海报跳转链接登记与巡检表)."""

    __tablename__ = "vis_shop_banner_patrol"
    __table_args__ = (
        CheckConstraint(
            "channel_code IN ('DOUYIN','TMALL','WECHAT_VIDEO','XIAOHONGSHU')",
            name="channel_code",
        ),
        CheckConstraint(
            "patrol_result IN ('OK','DEAD_LINK','TARGET_MISMATCH')",
            name="patrol_result",
        ),
        version_check_constraint(),
        UniqueConstraint("channel_code", "shop_code", "slot_code", name="uk_banner_shop_slot"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    channel_code: Mapped[str] = mapped_column(String(20), nullable=False)
    shop_code: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="MAIN_FLAGSHIP",
        server_default=text("'MAIN_FLAGSHIP'"),
    )
    slot_code: Mapped[str] = mapped_column(String(32), nullable=False)
    banner_img_url: Mapped[str] = mapped_column(String(512), nullable=False)
    target_jump_url: Mapped[str] = mapped_column(String(512), nullable=False)
    expected_spu_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_spu_master.id",
            name="fk_vis_shop_banner_patrol_expected_spu_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    expected_topic_keyword: Mapped[str] = mapped_column(
        String(128), nullable=False, default="", server_default=text("''")
    )
    is_online: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    last_http_status: Mapped[int] = mapped_column(
        Integer, nullable=False, default=200, server_default=text("200")
    )
    patrol_result: Mapped[str] = mapped_column(
        String(24), nullable=False, default="OK", server_default=text("'OK'")
    )
    last_patrol_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VisImageVectorIndex(AuditVersionMixin, Base):
    """表 23 (DEV-031 V1.2 增量): vis_image_vector_index (pgvector 512 维 HNSW 局部细节以图搜款索引表)."""

    __tablename__ = "vis_image_vector_index"
    __table_args__ = (
        CheckConstraint(
            "slice_type IN ('FULL_GARMENT','WHITE_BG','DETAIL_SLICE','CROP_UPPER_COLLAR',"
            "'CROP_CENTER_FABRIC','CROP_LOWER_CUFF','CROP_LEFT_SLEEVE','CROP_RIGHT_SLEEVE')",
            name="slice_type",
        ),
        version_check_constraint(),
        UniqueConstraint("package_id", "slice_key", name="uk_vis_vec_pkg_slice"),
        Index("idx_vis_vec_spu_active", "spu_id", "is_deleted"),
        Index(
            "idx_vis_vec_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    package_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "vis_asset_package.id",
            name="fk_vis_vec_package_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    spu_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_spu_master.id",
            name="fk_vis_vec_spu_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    spu_code: Mapped[str] = mapped_column(String(32), nullable=False)
    slice_key: Mapped[str] = mapped_column(String(64), nullable=False)
    slice_type: Mapped[str] = mapped_column(String(32), nullable=False)
    slice_label: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=text("''")
    )
    source_url: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=text("''")
    )
    source_sha256: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=text("''")
    )
    embedding_model: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
        default="apparel-multiscale-512-v1",
        server_default=text("'apparel-multiscale-512-v1'"),
    )
    embedding: Mapped[str] = mapped_column(PgVector(512), nullable=False)
