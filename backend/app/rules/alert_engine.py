"""30-rule AlertEngine: anti-storm atomic UPSERT, RULE-002 SLA calculator & JOB-010 escalator."""

from __future__ import annotations

import json
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import case, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.wecom_notifier import WeComNotifier
from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import RedisKeys, get_redis
from app.models.governance import GovAlertTicket
from app.rules.rule_loader import RuleConfig, RuleLoader

ACTIVE_TERMINAL_STATUSES: tuple[str, str] = ("CLOSED", "FALSE_POSITIVE_ARCHIVED")
SEVERITY_RANK: dict[str, int] = {"HIGH": 1, "MEDIUM": 2, "LOW": 3}

DEFAULT_RED_CUTOFF_HOUR = 18
DEFAULT_RED_SAME_DAY_HOUR = 22
DEFAULT_RED_NEXT_DAY_HOUR = 12

# Atomic anti-storm UPSERT anchored on PostgreSQL partial unique index `uk_gov_alert_active_dedup`
UPSERT_ALERT_SQL = text(
    """
    INSERT INTO gov_alert_ticket (
        ticket_no,
        rule_code,
        dept_name,
        severity_level,
        target_entity_type,
        target_entity_key,
        error_summary,
        ai_evidence_snapshot_json,
        assignee_user_id,
        notify_roles_snapshot,
        sla_deadline,
        ticket_status,
        created_by,
        updated_by
    ) VALUES (
        :ticket_no,
        :rule_code,
        :dept_name,
        :severity_level,
        :target_entity_type,
        :target_entity_key,
        :error_summary,
        CAST(:ai_evidence_json AS jsonb),
        :assignee_user_id,
        :notify_roles_snapshot,
        :sla_deadline,
        :ticket_status,
        :created_by,
        :updated_by
    )
    ON CONFLICT (rule_code, target_entity_key)
    WHERE ticket_status NOT IN ('CLOSED', 'FALSE_POSITIVE_ARCHIVED') AND is_deleted = FALSE
    DO UPDATE SET
        hit_count = gov_alert_ticket.hit_count + 1,
        error_summary = EXCLUDED.error_summary,
        ai_evidence_snapshot_json = EXCLUDED.ai_evidence_snapshot_json,
        updated_at = CURRENT_TIMESTAMP
    RETURNING
        id,
        ticket_no,
        rule_code,
        dept_name,
        severity_level,
        hit_count,
        sla_deadline,
        ticket_status,
        version,
        (xmax = 0) AS is_newly_created
    """
)


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def calc_sla_deadline(
    severity: str,
    sla_hours: int,
    now: datetime | None = None,
    *,
    threshold_params: Mapping[str, Any] | None = None,
) -> datetime:
    """Compute SLA deadline strictly per RULE-002 (Spec 01 / Spec 07 Ch3 §3).

    - HIGH (red): before cutoff (default 18:00 Asia/Shanghai) -> same-day 22:00+08:00;
      at/after cutoff -> next-day 12:00+08:00. Hours can be overridden in
      `cfg_check_rule_dict.threshold_params_json` (`red_cutoff_hour`, `same_day_deadline_hour`,
      `next_day_deadline_hour`) so TBD-007 adjustments require zero code edits.
    - MEDIUM / LOW: `now + timedelta(hours=sla_hours)` (defaults 24h / 72h from rule seed).
    """
    local_now = _to_shanghai(now)
    if severity == "HIGH":
        params = threshold_params or {}
        cutoff_hour = int(params.get("red_cutoff_hour", DEFAULT_RED_CUTOFF_HOUR))
        same_day_hour = int(params.get("same_day_deadline_hour", DEFAULT_RED_SAME_DAY_HOUR))
        next_day_hour = int(params.get("next_day_deadline_hour", DEFAULT_RED_NEXT_DAY_HOUR))
        if local_now.time() < time(cutoff_hour, 0):
            return datetime.combine(local_now.date(), time(same_day_hour, 0), tzinfo=SHANGHAI_TZ)
        return datetime.combine(
            local_now.date() + timedelta(days=1),
            time(next_day_hour, 0),
            tzinfo=SHANGHAI_TZ,
        )
    return local_now + timedelta(hours=sla_hours)


def generate_ticket_no(now: datetime | None = None) -> str:
    """Generate collision-safe ticket number `TKT-YYYYMMDD-<8HEX>` (<= 32 chars)."""
    local_now = _to_shanghai(now)
    return f"TKT-{local_now.strftime('%Y%m%d')}-{secrets.token_hex(4).upper()}"


@dataclass(frozen=True, slots=True)
class AlertTriggerResult:
    """Structured outcome returned by `AlertEngine.trigger_alert`."""

    id: int
    ticket_no: str
    rule_code: str
    dept_name: str
    severity_level: str
    hit_count: int
    sla_deadline: datetime
    ticket_status: str
    version: int
    is_newly_created: bool
    notify_roles_snapshot: str


@dataclass(frozen=True, slots=True)
class EntityAlertAggregation:
    """RULE-003 multi-alert highest-severity aggregation for one target business object."""

    target_entity_type: str
    target_entity_key: str
    highest_severity: str  # HIGH | MEDIUM | LOW | NONE
    active_count: int
    has_high_risk: bool
    can_release: bool
    tickets: tuple[GovAlertTicket, ...]


@dataclass(frozen=True, slots=True)
class OverdueEscalationReport:
    """Summary returned by `JOB-010` SLA scan and red 2h cooldown escalation."""

    scanned_at: datetime
    newly_marked_overdue: int
    total_overdue_high: int
    escalated_tickets: tuple[str, ...]
    cooldown_skipped_tickets: tuple[str, ...]
    failed_tickets: tuple[str, ...]


class AlertEngine:
    """Core rule-driven alert dispatcher, anti-storm deduplicator, and SLA escalator."""

    @classmethod
    async def trigger_alert(
        cls,
        session: AsyncSession,
        *,
        rule_code: str,
        target_entity_type: str,
        target_entity_key: str,
        error_summary: str,
        assignee_user_id: int,
        ai_evidence_snapshot: dict[str, Any] | None = None,
        notify_roles_override: str | None = None,
        initial_status: str = "DETECTED",
        actor_user_id: int = 0,
        now: datetime | None = None,
        redis_client: Redis | None = None,
        write_audit: bool = True,
    ) -> AlertTriggerResult:
        """Atomically create an alert ticket or increment `hit_count` on active collision.

        Uses PostgreSQL `ON CONFLICT (rule_code, target_entity_key) WHERE ...` against
        `uk_gov_alert_active_dedup` so concurrent triggers never create duplicate open tickets.
        """
        rule: RuleConfig = await RuleLoader.get_rule(
            session,
            rule_code,
            redis_client=redis_client,
            require_mgmt_check=True,
        )
        local_now = _to_shanghai(now)
        sla_deadline = calc_sla_deadline(
            rule.severity_level,
            rule.sla_hours,
            now=local_now,
            threshold_params=rule.threshold_params,
        )
        sanitized_evidence = serialize_audit_snapshot(ai_evidence_snapshot or {})
        notify_roles = (
            notify_roles_override if notify_roles_override is not None else rule.notify_target_label
        )[:128]
        ticket_no = generate_ticket_no(local_now)

        row = (
            await session.execute(
                UPSERT_ALERT_SQL,
                {
                    "ticket_no": ticket_no,
                    "rule_code": rule.rule_code,
                    "dept_name": rule.dept_name,
                    "severity_level": rule.severity_level,
                    "target_entity_type": target_entity_type[:24],
                    "target_entity_key": target_entity_key[:64],
                    "error_summary": error_summary[:512],
                    "ai_evidence_json": json.dumps(
                        sanitized_evidence,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    "assignee_user_id": assignee_user_id,
                    "notify_roles_snapshot": notify_roles,
                    "sla_deadline": sla_deadline,
                    "ticket_status": initial_status,
                    "created_by": actor_user_id,
                    "updated_by": actor_user_id,
                },
            )
        ).mappings().one()

        result = AlertTriggerResult(
            id=int(row["id"]),
            ticket_no=str(row["ticket_no"]),
            rule_code=str(row["rule_code"]),
            dept_name=str(row["dept_name"]),
            severity_level=str(row["severity_level"]),
            hit_count=int(row["hit_count"]),
            sla_deadline=_to_shanghai(row["sla_deadline"]),
            ticket_status=str(row["ticket_status"]),
            version=int(row["version"]),
            is_newly_created=bool(row["is_newly_created"]),
            notify_roles_snapshot=notify_roles,
        )

        if write_audit:
            await write_audit_log(
                session,
                module_code="M01_ALERT_ENGINE",
                action_code="ALERT_TRIGGERED" if result.is_newly_created else "ALERT_DEDUP_HIT",
                entity_type="gov_alert_ticket",
                entity_id=result.ticket_no,
                before_snapshot={},
                after_snapshot={
                    "ticket_no": result.ticket_no,
                    "rule_code": result.rule_code,
                    "severity_level": result.severity_level,
                    "target_entity_type": target_entity_type,
                    "target_entity_key": target_entity_key,
                    "hit_count": result.hit_count,
                    "sla_deadline": result.sla_deadline,
                    "is_newly_created": result.is_newly_created,
                },
                operator_id=actor_user_id,
                operator_name_role="AlertEngine(SYSTEM)" if actor_user_id == 0 else None,
                flush=True,
            )

        return result

    @classmethod
    async def aggregate_entity_alerts(
        cls,
        session: AsyncSession,
        *,
        target_entity_type: str,
        target_entity_key: str,
    ) -> EntityAlertAggregation:
        """Aggregate all active sub-alerts for one entity by highest severity (RULE-003)."""
        severity_order = case(
            (GovAlertTicket.severity_level == "HIGH", 1),
            (GovAlertTicket.severity_level == "MEDIUM", 2),
            else_=3,
        )
        stmt = (
            select(GovAlertTicket)
            .where(
                GovAlertTicket.target_entity_type == target_entity_type,
                GovAlertTicket.target_entity_key == target_entity_key,
                GovAlertTicket.ticket_status.notin_(ACTIVE_TERMINAL_STATUSES),
                GovAlertTicket.is_deleted.is_(False),
            )
            .order_by(severity_order.asc(), GovAlertTicket.created_at.desc())
        )
        tickets = tuple((await session.execute(stmt)).scalars().all())
        if not tickets:
            return EntityAlertAggregation(
                target_entity_type=target_entity_type,
                target_entity_key=target_entity_key,
                highest_severity="NONE",
                active_count=0,
                has_high_risk=False,
                can_release=True,
                tickets=(),
            )
        highest = min(
            (t.severity_level for t in tickets),
            key=lambda sev: SEVERITY_RANK.get(sev, 99),
        )
        return EntityAlertAggregation(
            target_entity_type=target_entity_type,
            target_entity_key=target_entity_key,
            highest_severity=highest,
            active_count=len(tickets),
            has_high_risk=(highest == "HIGH"),
            can_release=False,
            tickets=tickets,
        )

    @classmethod
    async def scan_and_escalate_overdue_alerts(
        cls,
        session: AsyncSession,
        *,
        redis_client: Redis | None = None,
        notifier: WeComNotifier | None = None,
        now: datetime | None = None,
    ) -> OverdueEscalationReport:
        """Mark past-SLA active alerts overdue and re-push HIGH alerts with 2h cooldown (JOB-010)."""
        local_now = _to_shanghai(now)
        mark_stmt = (
            update(GovAlertTicket)
            .where(
                GovAlertTicket.ticket_status.notin_(ACTIVE_TERMINAL_STATUSES),
                GovAlertTicket.is_deleted.is_(False),
                GovAlertTicket.is_overdue.is_(False),
                GovAlertTicket.sla_deadline < local_now,
            )
            .values(is_overdue=True, updated_at=local_now)
            .returning(GovAlertTicket.id)
        )
        marked_ids = (await session.execute(mark_stmt)).scalars().all()

        overdue_high_stmt = (
            select(GovAlertTicket)
            .where(
                GovAlertTicket.ticket_status.notin_(ACTIVE_TERMINAL_STATUSES),
                GovAlertTicket.is_deleted.is_(False),
                GovAlertTicket.severity_level == "HIGH",
                GovAlertTicket.sla_deadline < local_now,
            )
            .order_by(GovAlertTicket.sla_deadline.asc(), GovAlertTicket.id.asc())
        )
        overdue_high_tickets = (await session.execute(overdue_high_stmt)).scalars().all()

        client = redis_client if redis_client is not None else get_redis()
        wecom = notifier if notifier is not None else WeComNotifier()

        escalated: list[str] = []
        cooldown_skipped: list[str] = []
        failed: list[str] = []

        for ticket in overdue_high_tickets:
            cd_key = RedisKeys.alert_escalate_cd_key(ticket.ticket_no)
            acquired = await client.set(
                cd_key,
                local_now.isoformat(timespec="seconds"),
                nx=True,
                ex=RedisKeys.ALERT_ESCALATE_CD_TTL_SEC,
            )
            if not acquired:
                cooldown_skipped.append(ticket.ticket_no)
                continue

            dispatch_res = await wecom.send_escalation_card(
                ticket_no=ticket.ticket_no,
                rule_code=ticket.rule_code,
                severity_level=ticket.severity_level,
                dept_name=ticket.dept_name,
                target_entity_key=ticket.target_entity_key,
                error_summary=ticket.error_summary,
                sla_deadline=ticket.sla_deadline,
                notify_roles=ticket.notify_roles_snapshot,
            )
            if dispatch_res.status == "FAILED":
                # Release cooldown on transport error so next 15m tick can retry promptly
                await client.delete(cd_key)
                failed.append(ticket.ticket_no)
                continue

            escalated.append(ticket.ticket_no)
            await write_audit_log(
                session,
                module_code="M01_ALERT_ENGINE",
                action_code="ALERT_SLA_ESCALATED",
                entity_type="gov_alert_ticket",
                entity_id=ticket.ticket_no,
                before_snapshot={"is_overdue": True, "ticket_status": ticket.ticket_status},
                after_snapshot={
                    "escalated_at": local_now,
                    "wecom_status": dispatch_res.status,
                    "cooldown_ttl_sec": RedisKeys.ALERT_ESCALATE_CD_TTL_SEC,
                },
                operator_id=0,
                operator_name_role="JOB-010(SYSTEM)",
                flush=True,
            )

        return OverdueEscalationReport(
            scanned_at=local_now,
            newly_marked_overdue=len(marked_ids),
            total_overdue_high=len(overdue_high_tickets),
            escalated_tickets=tuple(escalated),
            cooldown_skipped_tickets=tuple(cooldown_skipped),
            failed_tickets=tuple(failed),
        )
