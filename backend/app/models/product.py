"""Product SPU/SKU master, live schedule, sample garment, and immutable sample loan log models."""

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
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditVersionMixin, Base, version_check_constraint


class ProdSpuMaster(AuditVersionMixin, Base):
    """表 05: prod_spu_master (标准商品主数据SPU表)."""

    __tablename__ = "prod_spu_master"
    __table_args__ = (
        CheckConstraint(
            "skin_contact_type IN ('INFANT','DIRECT_SKIN','NON_DIRECT')",
            name="skin_contact_type",
        ),
        CheckConstraint("origin_type IN ('DOMESTIC','IMPORTED')", name="origin_type"),
        CheckConstraint(
            "craft_complexity_tag IN ('REGULAR','HOLLOW_LACE','SHEER_MESH','SEQUIN_REFLECT','FUR_COMPLEX')",
            name="craft_complexity_tag",
        ),
        CheckConstraint("safety_category IN ('A','B','C')", name="safety_category"),
        CheckConstraint("default_ship_window IN ('24H','48H','3D','7D')", name="default_ship_window"),
        CheckConstraint(
            "erp_sync_status IN ('UNSYNCED','PENDING_CONFIRM','SYNCED','DIFF_ABNORMAL')",
            name="erp_sync_status",
        ),
        CheckConstraint(
            "master_status IN ('DRAFT','VALIDATED_ACTIVE','ARCHIVED')",
            name="master_status",
        ),
        version_check_constraint(),
        Index(
            "idx_prod_spu_erp_promo",
            "master_status",
            "erp_sync_status",
            "promotion_paused",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    spu_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    spu_name: Mapped[str] = mapped_column(String(128), nullable=False)
    standard_title: Mapped[str] = mapped_column(
        String(256), nullable=False, default="", server_default=text("''")
    )
    category_path: Mapped[str] = mapped_column(String(128), nullable=False)
    skin_contact_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="NON_DIRECT", server_default=text("'NON_DIRECT'")
    )
    origin_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="DOMESTIC", server_default=text("'DOMESTIC'")
    )
    craft_complexity_tag: Mapped[str] = mapped_column(
        String(24), nullable=False, default="REGULAR", server_default=text("'REGULAR'")
    )
    exec_standard: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=text("''")
    )
    safety_category: Mapped[str] = mapped_column(
        String(8), nullable=False, default="B", server_default=text("'B'")
    )
    qc_report_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    customs_decl_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    hangtag_img_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    fabric_composition_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    size_table_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    care_and_selling_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    primary_supplier_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "sup_supplier_profile.id",
            name="fk_prod_spu_master_primary_supplier_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    default_ship_window: Mapped[str] = mapped_column(
        String(16), nullable=False, default="48H", server_default=text("'48H'")
    )
    erp_spu_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    erp_sync_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="UNSYNCED", server_default=text("'UNSYNCED'")
    )
    promotion_paused: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    master_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="DRAFT", server_default=text("'DRAFT'")
    )


class ProdSkuMaster(AuditVersionMixin, Base):
    """表 06: prod_sku_master (标准商品SKU规格与四级价格台账表)."""

    __tablename__ = "prod_sku_master"
    __table_args__ = (
        CheckConstraint(
            "stock_stage_type IN ('PURCHASE_UNARRIVED','NEW_INBOUND','OLD_RETURN_STOCK')",
            name="stock_stage_type",
        ),
        CheckConstraint("oversell_factor_k BETWEEN 0.50 AND 10.00", name="oversell_factor_k"),
        CheckConstraint("safety_stock_threshold >= 0", name="safety_stock_threshold"),
        CheckConstraint("tag_orig_price > 0", name="tag_orig_price"),
        CheckConstraint(
            "daily_sell_price > 0 AND daily_sell_price <= tag_orig_price",
            name="daily_sell_price",
        ),
        CheckConstraint("promo_floor_price > 0", name="promo_floor_price"),
        CheckConstraint("unit_cost_price IS NULL OR unit_cost_price >= 0", name="unit_cost_price"),
        version_check_constraint(),
        UniqueConstraint("spu_id", "skc_color_code", "size_code", name="uk_prod_spu_color_size"),
        Index(
            "idx_prod_sku_spu_stage",
            "spu_id",
            "stock_stage_type",
            "price_freeze_flag",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    spu_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_spu_master.id",
            name="fk_prod_sku_master_spu_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    spu_code: Mapped[str] = mapped_column(String(32), nullable=False)
    skc_color_code: Mapped[str] = mapped_column(String(40), nullable=False)
    color_name: Mapped[str] = mapped_column(String(32), nullable=False)
    size_code: Mapped[str] = mapped_column(String(16), nullable=False)
    sku_code: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    stock_stage_type: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="PURCHASE_UNARRIVED",
        server_default=text("'PURCHASE_UNARRIVED'"),
    )
    oversell_factor_k: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), nullable=False, default=Decimal("3.00"), server_default=text("3.00")
    )
    safety_stock_threshold: Mapped[int] = mapped_column(
        Integer, nullable=False, default=15, server_default=text("15")
    )
    is_clearance_no_replenish: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    tag_orig_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    daily_sell_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    promo_floor_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    unit_cost_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    welfare_registered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    welfare_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    welfare_valid_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    price_freeze_flag: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )


class ProdLiveScheduleItem(AuditVersionMixin, Base):
    """表 07: prod_live_schedule_item (直播排期商品资料审核表)."""

    __tablename__ = "prod_live_schedule_item"
    __table_args__ = (
        CheckConstraint(
            "supplier_weekly_capacity IS NULL OR supplier_weekly_capacity >= 0",
            name="supplier_weekly_capacity",
        ),
        CheckConstraint("field_completion_rate BETWEEN 0 AND 100", name="field_completion_rate"),
        CheckConstraint(
            "audit_status IN ('FILLING','RETURNED_FIX','APPROVED_FOR_LIVE')",
            name="audit_status",
        ),
        CheckConstraint(
            "sales_tier_label IS NULL OR sales_tier_label IN "
            "('HOT_EXPLOSIVE','FAST_MOVING','NORMAL','SLOW_MOVING')",
            name="sales_tier_label",
        ),
        version_check_constraint(),
        UniqueConstraint("schedule_code", "spu_id", name="uk_live_sched_spu"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    schedule_code: Mapped[str] = mapped_column(String(32), nullable=False)
    channel_code: Mapped[str] = mapped_column(
        String(20), nullable=False, default="DOUYIN", server_default=text("'DOUYIN'")
    )
    live_start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    submit_deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    spu_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_spu_master.id",
            name="fk_prod_live_schedule_item_spu_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    live_planned_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    planned_stock_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    handcard_selling_points: Mapped[str | None] = mapped_column(Text, nullable=True)
    supplier_weekly_capacity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    field_completion_rate: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    consistency_check_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    audit_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="FILLING", server_default=text("'FILLING'")
    )
    post_live_net_sold_qty: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sales_tier_label: Mapped[str | None] = mapped_column(String(24), nullable=True)
    ops_tier_confirmed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )


class ProdSampleGarment(AuditVersionMixin, Base):
    """表 08: prod_sample_garment (样衣数字化台账主表)."""

    __tablename__ = "prod_sample_garment"
    __table_args__ = (
        CheckConstraint(
            "sample_status IN ('IN_LIBRARY','PENDING_CONFIRM','PENDING_SHOOTING','BORROWED_LIVE',"
            "'PENDING_RETURN','RETURNED_SUPPLIER','MISSING_NOT_FOUND','DAMAGED','LOST')",
            name="sample_status",
        ),
        version_check_constraint(),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    sample_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    spu_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_spu_master.id",
            name="fk_prod_sample_garment_spu_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    temp_style_name: Mapped[str] = mapped_column(String(128), nullable=False)
    supplier_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "sup_supplier_profile.id",
            name="fk_prod_sample_garment_supplier_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    storage_zone: Mapped[str] = mapped_column(
        String(32), nullable=False, default="默认样衣区", server_default=text("'默认样衣区'")
    )
    sample_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="IN_LIBRARY", server_default=text("'IN_LIBRARY'")
    )
    current_holder_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expected_return_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    abnormal_detected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    abnormal_follow_note: Mapped[str | None] = mapped_column(String(512), nullable=True)
    escalated_to_head: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )


class ProdSampleLoanLog(AuditVersionMixin, Base):
    """表 09: prod_sample_loan_log (样衣借出归还与状态流转流水表).

    app_rw_user has UPDATE and DELETE physically revoked at PostgreSQL level.
    """

    __tablename__ = "prod_sample_loan_log"
    __table_args__ = (
        CheckConstraint(
            "action_type IN ('INBOUND','BORROW','REMIND','RETURN','REPORT_DAMAGE','FOLLOW','RETURN_SUPPLIER')",
            name="action_type",
        ),
        version_check_constraint(),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    sample_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_sample_garment.id",
            name="fk_prod_sample_loan_log_sample_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    action_type: Mapped[str] = mapped_column(String(24), nullable=False)
    borrower_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    loan_purpose: Mapped[str | None] = mapped_column(String(24), nullable=True)
    from_status: Mapped[str] = mapped_column(String(24), nullable=False)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    condition_remark: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=text("''")
    )
