"""Customer service product Q&A, standard scripts, and monthly QC defect dual-loop model."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditVersionMixin, Base, version_check_constraint


class CsScriptAndQcReview(AuditVersionMixin, Base):
    """表 17: cs_script_and_qc_review (客服产品知识话术库与次品高频款月度品控复盘表)."""

    __tablename__ = "cs_script_and_qc_review"
    __table_args__ = (
        CheckConstraint(
            "entry_type IN ('PRODUCT_QA','CS_SCRIPT','QC_DEFECT_REVIEW')",
            name="entry_type",
        ),
        CheckConstraint("defect_qty >= 0", name="defect_qty"),
        CheckConstraint(
            "warehouse_sign_status IN ('NOT_REQUIRED','UNSIGNED','SIGNED_EXECUTING')",
            name="warehouse_sign_status",
        ),
        CheckConstraint(
            "approval_status IN ('DRAFT','APPROVED','REJECTED','DUAL_LOOP_OPEN','DUAL_LOOP_CLOSED')",
            name="approval_status",
        ),
        version_check_constraint(),
        Index(
            "idx_cs_script_spu_type_stat",
            "spu_code",
            "entry_type",
            "approval_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entry_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    entry_type: Mapped[str] = mapped_column(String(24), nullable=False)
    spu_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "prod_spu_master.id",
            name="fk_cs_script_and_qc_review_spu_id",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=True,
    )
    spu_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    issue_theme_tag: Mapped[str] = mapped_column(String(64), nullable=False)
    ai_draft_text: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    approved_standard_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_month: Mapped[str | None] = mapped_column(String(10), nullable=True)
    defect_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    curr_defect_rate_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    prev_defect_rate_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    linked_standard_script_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    warehouse_warn_no: Mapped[str | None] = mapped_column(String(32), nullable=True)
    warehouse_sign_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="NOT_REQUIRED",
        server_default=text("'NOT_REQUIRED'"),
    )
    approval_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="DRAFT", server_default=text("'DRAFT'")
    )
