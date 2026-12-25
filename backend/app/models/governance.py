"""Governance, RBAC user, 60-item rule dictionary, alert ticket, and immutable audit log models."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    desc,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import AuditVersionMixin, Base, version_check_constraint


class SysUser(AuditVersionMixin, Base):
    """表 01: sys_user (系统用户与跨部门岗位授权表)."""

    __tablename__ = "sys_user"
    __table_args__ = (
        CheckConstraint(
            "dept_code IN ('PROD','VISUAL','OPS','PROC','CS','WAREHOUSE','COMPLIANCE','GM_OFFICE','IT')",
            name="dept_code",
        ),
        CheckConstraint(
            "tier_level IN ('EMPLOYEE','MANAGEMENT','GM','ADMIN')",
            name="tier_level",
        ),
        CheckConstraint(
            "account_status IN ('ACTIVE','DISABLED')",
            name="account_status",
        ),
        version_check_constraint(),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    real_name: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mobile_cipher: Mapped[str | None] = mapped_column(String(128), nullable=True)
    dept_code: Mapped[str] = mapped_column(String(32), nullable=False)
    tier_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="EMPLOYEE", server_default=text("'EMPLOYEE'")
    )
    role_codes_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    managed_channels_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    im_webhook_userid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    account_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ACTIVE", server_default=text("'ACTIVE'")
    )


class CfgCheckRuleDict(AuditVersionMixin, Base):
    """表 02: cfg_check_rule_dict (事项盘点与30项检查预警阈值规则配置表)."""

    __tablename__ = "cfg_check_rule_dict"
    __table_args__ = (
        CheckConstraint(
            "item_tier IN ('EMP_EXEC','MGMT_CHECK','GM_SUMMARY')",
            name="item_tier",
        ),
        CheckConstraint(
            "dept_name IN ('商品组','视觉组','运营组','采购组','客服组')",
            name="dept_name",
        ),
        CheckConstraint(
            "severity_level IN ('HIGH','MEDIUM','LOW','NONE')",
            name="severity_level",
        ),
        CheckConstraint("sla_hours > 0", name="sla_hours"),
        version_check_constraint(),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    rule_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    orig_seq_label: Mapped[str] = mapped_column(String(16), nullable=False)
    item_tier: Mapped[str] = mapped_column(String(16), nullable=False)
    dept_name: Mapped[str] = mapped_column(String(32), nullable=False)
    group_name: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=text("''")
    )
    item_title: Mapped[str] = mapped_column(String(256), nullable=False)
    pass_standard: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    error_condition: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    severity_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="NONE", server_default=text("'NONE'")
    )
    resp_role_label: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=text("''")
    )
    notify_target_label: Mapped[str] = mapped_column(
        String(128), nullable=False, default="", server_default=text("''")
    )
    default_action_desc: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=text("''")
    )
    threshold_params_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    sla_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, default=24, server_default=text("24")
    )
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )


class GovAlertTicket(AuditVersionMixin, Base):
    """表 18: gov_alert_ticket (全链路异常触发、总经理错误提示看板与督办闭环工单表)."""

    __tablename__ = "gov_alert_ticket"
    __table_args__ = (
        CheckConstraint(
            "severity_level IN ('HIGH','MEDIUM','LOW')",
            name="severity_level",
        ),
        CheckConstraint("hit_count >= 1", name="hit_count"),
        CheckConstraint("reject_count >= 0", name="reject_count"),
        CheckConstraint(
            "ticket_status IN ('DETECTED','DISPATCHED','RECTIFYING','PENDING_REVIEW',"
            "'REJECTED_REOPEN','CLOSED','FALSE_POSITIVE_ARCHIVED')",
            name="ticket_status",
        ),
        version_check_constraint(),
        Index(
            "uk_gov_alert_active_dedup",
            "rule_code",
            "target_entity_key",
            unique=True,
            postgresql_where=text(
                "ticket_status NOT IN ('CLOSED','FALSE_POSITIVE_ARCHIVED') AND is_deleted = FALSE"
            ),
        ),
        Index(
            "idx_gov_alert_cockpit_board",
            "ticket_status",
            "severity_level",
            "dept_name",
            "sla_deadline",
        ),
        Index(
            "idx_gov_alert_assignee_status",
            "assignee_user_id",
            "ticket_status",
            desc("updated_at"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_no: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    rule_code: Mapped[str] = mapped_column(
        String(32),
        ForeignKey(
            "cfg_check_rule_dict.rule_code",
            name="fk_gov_alert_ticket_rule_code",
            onupdate="RESTRICT",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    dept_name: Mapped[str] = mapped_column(String(32), nullable=False)
    severity_level: Mapped[str] = mapped_column(String(16), nullable=False)
    target_entity_type: Mapped[str] = mapped_column(String(24), nullable=False)
    target_entity_key: Mapped[str] = mapped_column(String(64), nullable=False)
    error_summary: Mapped[str] = mapped_column(String(512), nullable=False)
    ai_evidence_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    hit_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    assignee_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    notify_roles_snapshot: Mapped[str] = mapped_column(
        String(128), nullable=False, default="", server_default=text("''")
    )
    gm_supervised_flag: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    supervise_instruction: Mapped[str | None] = mapped_column(String(512), nullable=True)
    sla_deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_overdue: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    rectify_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    rectify_attachments_json: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    reviewer_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    compliance_reviewer_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reject_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ticket_status: Mapped[str] = mapped_column(
        String(28), nullable=False, default="DETECTED", server_default=text("'DETECTED'")
    )


class GovAuditLog(Base):
    """表 19: gov_audit_log (全局合规防打假与关键操作不可篡改审计日志表).

    Append-only immutable audit trail: intentionally omits AuditVersionMixin and version_id_col.
    app_rw_user has UPDATE and DELETE physically revoked at PostgreSQL level.
    """

    __tablename__ = "gov_audit_log"
    __table_args__ = (
        UniqueConstraint("trace_id", "id", name="uk_audit_trace_no"),
        Index(
            "idx_audit_entity_time",
            "entity_type",
            "entity_id",
            desc("operated_at"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    module_code: Mapped[str] = mapped_column(String(32), nullable=False)
    action_code: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    before_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    after_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    operator_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    operator_name_role: Mapped[str] = mapped_column(String(128), nullable=False)
    client_ip: Mapped[str] = mapped_column(
        String(48), nullable=False, default="", server_default=text("''")
    )
    operated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
