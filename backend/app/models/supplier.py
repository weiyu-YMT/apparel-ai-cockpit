"""Supplier master profile and dual-sign fulfillment incident ORM models."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditVersionMixin, Base, version_check_constraint


class SupSupplierProfile(AuditVersionMixin, Base):
    """表 03: sup_supplier_profile (供应商基础档案与产能资质表)."""

    __tablename__ = "sup_supplier_profile"
    __table_args__ = (
        CheckConstraint("supplier_type IN ('NEW','EXISTING')", name="supplier_type"),
        CheckConstraint("weekly_capacity_qty >= 0", name="weekly_capacity_qty"),
        CheckConstraint("standard_lead_days >= 1", name="standard_lead_days"),
        CheckConstraint("completeness_rate BETWEEN 0 AND 100", name="completeness_rate"),
        CheckConstraint(
            "profile_status IN ('DRAFT','INCOMPLETE_WARNING','ACTIVE','PAUSED','ELIMINATED')",
            name="profile_status",
        ),
        version_check_constraint(),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    supplier_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    supplier_name: Mapped[str] = mapped_column(String(128), nullable=False)
    supplier_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="NEW", server_default=text("'NEW'")
    )
    credit_code: Mapped[str | None] = mapped_column(String(32), nullable=True, unique=True)
    license_url: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    license_expire_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    main_category: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=text("''")
    )
    weekly_capacity_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    standard_lead_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=7, server_default=text("7")
    )
    settlement_terms_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    qc_contact_info: Mapped[str] = mapped_column(
        String(128), nullable=False, default="", server_default=text("''")
    )
    completeness_rate: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    profile_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="DRAFT", server_default=text("'DRAFT'")
    )


class SupFulfillmentIncident(AuditVersionMixin, Base):
    """表 04: sup_fulfillment_incident (供应商履约异常与重大事项双签审批表)."""

    __tablename__ = "sup_fulfillment_incident"
    __table_args__ = (
        CheckConstraint(
            "incident_type IN ('DELIVERY_DELAY','DOC_ERROR','PRICE_MISMATCH','STOCK_MISMATCH',"
            "'SHORT_OR_WRONG_SHIP','QUALITY_DEFECT','AFTERSALE_TIMEOUT')",
            name="incident_type",
        ),
        CheckConstraint(
            "major_change_type IN ('NONE','COOP_STATUS','ELIMINATE','PRICE_CHANGE','DEDUCTION','TERMS_CHANGE')",
            name="major_change_type",
        ),
        CheckConstraint("deduction_amount >= 0", name="deduction_amount"),
        CheckConstraint(
            "incident_status IN ('OPEN','RECTIFYING','PENDING_DEPT_HEAD','PENDING_GM','CLOSED_EXECUTED','REJECTED')",
            name="incident_status",
        ),
        version_check_constraint(),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    incident_no: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    supplier_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "sup_supplier_profile.id",
            name="fk_sup_fulfillment_incident_supplier_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    related_spu_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    related_po_no: Mapped[str | None] = mapped_column(String(32), nullable=True)
    incident_type: Mapped[str] = mapped_column(String(32), nullable=False)
    incident_desc: Mapped[str] = mapped_column(Text, nullable=False)
    rectify_result: Mapped[str | None] = mapped_column(Text, nullable=True)
    major_change_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="NONE", server_default=text("'NONE'")
    )
    deduction_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    change_payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    dept_head_approver_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    dept_head_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    gm_approver_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    gm_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    incident_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="OPEN", server_default=text("'OPEN'")
    )
