"""Procurement purchase order and warehouse inbound tolerance reconciliation ORM models."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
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
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditVersionMixin, Base, version_check_constraint


class ProcPurchaseOrder(AuditVersionMixin, Base):
    """表 15: proc_purchase_order (采购三要素测算与采购单风控主表)."""

    __tablename__ = "proc_purchase_order"
    __table_args__ = (
        CheckConstraint("order_type IN ('FIRST_ORDER','REORDER_CHASE')", name="order_type"),
        CheckConstraint("ai_total_suggest_qty >= 0", name="ai_total_suggest_qty"),
        CheckConstraint("manual_total_order_qty > 0", name="manual_total_order_qty"),
        CheckConstraint("unit_cost_price > 0", name="unit_cost_price"),
        CheckConstraint("total_order_amount >= 0", name="total_order_amount"),
        CheckConstraint(
            "po_status IN ('CALC_DRAFT','PENDING_REVIEW','RISK_INTERCEPTED','APPROVED',"
            "'ORDERED','PARTIAL_INBOUND','COMPLETED','DIFF_LOCKED','CANCELLED')",
            name="po_status",
        ),
        version_check_constraint(),
        Index(
            "idx_po_supplier_status_eta",
            "supplier_id",
            "po_status",
            "promised_delivery_date",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    po_no: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    order_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="REORDER_CHASE",
        server_default=text("'REORDER_CHASE'"),
    )
    spu_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_spu_master.id",
            name="fk_proc_purchase_order_spu_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    spu_code: Mapped[str] = mapped_column(String(32), nullable=False)
    supplier_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "sup_supplier_profile.id",
            name="fk_proc_purchase_order_supplier_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    forecast_three_factors_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    sku_order_lines_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    ai_total_suggest_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    manual_total_order_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    over_order_rate: Mapped[Decimal] = mapped_column(
        Numeric(8, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    is_ratio_abnormal: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    unit_cost_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    total_order_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    hist_price_diff_rate: Mapped[Decimal] = mapped_column(
        Numeric(7, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    coop_mode_snapshot: Mapped[str] = mapped_column(
        String(256), nullable=False, default="", server_default=text("''")
    )
    capacity_verified_flag: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    capacity_verify_note: Mapped[str] = mapped_column(
        String(256), nullable=False, default="", server_default=text("''")
    )
    promised_delivery_date: Mapped[date] = mapped_column(Date, nullable=False)
    latest_eta_date: Mapped[date] = mapped_column(Date, nullable=False)
    po_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="CALC_DRAFT", server_default=text("'CALC_DRAFT'")
    )


class ProcPurchaseInboundDiff(AuditVersionMixin, Base):
    """表 16: proc_purchase_inbound_diff (采购交期跟进与仓库出入库容差核对明细表)."""

    __tablename__ = "proc_purchase_inbound_diff"
    __table_args__ = (
        CheckConstraint("ordered_qty > 0", name="ordered_qty"),
        CheckConstraint("supplier_shipped_qty >= 0", name="supplier_shipped_qty"),
        CheckConstraint("warehouse_inbound_good_qty >= 0", name="warehouse_inbound_good_qty"),
        CheckConstraint("purchase_return_out_qty >= 0", name="purchase_return_out_qty"),
        CheckConstraint("applied_tolerance_limit_pct >= 0", name="applied_tolerance_limit_pct"),
        CheckConstraint(
            "reconcile_status IN ('PENDING','MATCHED','SHIP_RECV_DIFF','OVER_TOLERANCE','RESOLVED')",
            name="reconcile_status",
        ),
        version_check_constraint(),
        UniqueConstraint("po_id", "sku_code", name="uk_po_inbound_sku"),
        Index(
            "idx_po_inbound_reconcile",
            "reconcile_status",
            "is_inbound_timeout",
            "po_id",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    po_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "proc_purchase_order.id",
            name="fk_proc_purchase_inbound_diff_po_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    po_no: Mapped[str] = mapped_column(String(32), nullable=False)
    sku_code: Mapped[str] = mapped_column(String(48), nullable=False)
    ordered_qty: Mapped[int] = mapped_column(Integer, nullable=False)
    supplier_shipped_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    logistics_signed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    first_inbound_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_inbound_timeout: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    warehouse_inbound_good_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    purchase_return_out_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    net_inbound_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    tolerance_diff_rate: Mapped[Decimal] = mapped_column(
        Numeric(7, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    applied_tolerance_limit_pct: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("3.00"), server_default=text("3.00")
    )
    reconcile_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", server_default=text("'PENDING'")
    )
    follow_and_diff_remark: Mapped[str] = mapped_column(
        String(512), nullable=False, default="", server_default=text("''")
    )
