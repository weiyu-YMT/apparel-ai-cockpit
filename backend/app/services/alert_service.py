"""Business services for API-003 (list/detail), API-004 (supervise), and API-008 (rectify/review)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from fastapi import status
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.wecom_notifier import WeComNotifier
from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.data_scope import (
    DEPT_HEAD_NOTIFY_LABEL,
    DEPT_NAME_TO_CODE,
    FIVE_BIZ_DEPT_CODE_TO_NAME,
    apply_alert_ticket_scope,
)
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import (
    RoleCode,
    UserContext,
    assert_not_self_review,
    record_security_audit,
)
from app.models.customer_service import CsScriptAndQcReview
from app.models.governance import GovAlertTicket, SysUser
from app.rules.alert_engine import ACTIVE_TERMINAL_STATUSES, calc_sla_deadline
from app.rules.rule_loader import RuleConfig, RuleLoader
from app.schemas.alert import (
    AlertRectifyOrReviewRequest,
    AlertSuperviseRequest,
    AlertSuperviseResponse,
    AlertTicketItem,
    AlertWorkflowResponse,
)
from app.schemas.common import PaginatedData, to_shanghai_iso

VALID_SEVERITIES: frozenset[str] = frozenset({"HIGH", "MEDIUM", "LOW"})
VALID_TICKET_STATUSES: frozenset[str] = frozenset(
    {
        "DETECTED",
        "DISPATCHED",
        "RECTIFYING",
        "PENDING_REVIEW",
        "REJECTED_REOPEN",
        "CLOSED",
        "FALSE_POSITIVE_ARCHIVED",
    }
)
VALID_SORT_FIELDS: frozenset[str] = frozenset(
    {"created_at", "updated_at", "sla_deadline", "severity_level", "hit_count"}
)
COMPLIANCE_DUAL_SIGN_RULES: frozenset[str] = frozenset({"CHK-021", "CHK-011"})
_SPU_LIKE_ENTITY_TYPES: frozenset[str] = frozenset({"SPU", "SKU", "LISTING", "ASSET_PACKAGE"})
_CHK044_COST_AMOUNT_RE = re.compile(
    r"(?:¥|￥)\s*\d+(?:\.\d{1,4})?|\d+(?:\.\d{1,4})?\s*(?:元|RMB|CNY)"
)
_CHK044_SENSITIVE_EVIDENCE_KEYS: frozenset[str] = frozenset({"reasons", "price_reasons"})


def _sanitize_chk044_for_unauthorized(
    rule_code: str,
    summary: str,
    evidence: dict[str, Any],
    *,
    can_view_cost_flag: bool,
) -> tuple[str, dict[str, Any]]:
    """Defense-in-depth RULE-036 guard redacting any legacy CHK-044 cost figures/reasons."""
    if rule_code != "CHK-044" or can_view_cost_flag:
        return summary, evidence
    safe_summary = _CHK044_COST_AMOUNT_RE.sub("[成本金额已脱敏]", summary)
    safe_evidence = {
        k: v for k, v in evidence.items() if k not in _CHK044_SENSITIVE_EVIDENCE_KEYS
    }
    return safe_summary, safe_evidence


def _normalize_shanghai(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _resolve_dept_name_filter(raw_dept: str) -> str:
    cleaned = raw_dept.strip()
    upper = cleaned.upper()
    if upper in FIVE_BIZ_DEPT_CODE_TO_NAME:
        return FIVE_BIZ_DEPT_CODE_TO_NAME[upper]
    if cleaned in FIVE_BIZ_DEPT_CODE_TO_NAME.values():
        return cleaned
    raise BizError(
        ErrorCode.INVALID_PARAM_OR_ENUM,
        f"非法部门筛选枚举值: {raw_dept}",
    )


def _required_red_attachment_count(ticket: GovAlertTicket) -> int:
    if ticket.rule_code == "CHK-021":
        return 2
    if ticket.severity_level == "HIGH":
        return 1
    return 0


def _build_ticket_item(
    ticket: GovAlertTicket,
    rule_map: dict[str, RuleConfig],
    user_name_map: dict[int, str],
    *,
    can_view_cost_flag: bool = True,
) -> AlertTicketItem:
    rule = rule_map.get(ticket.rule_code)
    dept_code = DEPT_NAME_TO_CODE.get(ticket.dept_name, ticket.dept_name)
    attachments = [str(x) for x in (ticket.rectify_attachments_json or [])]
    target_spu = (
        ticket.target_entity_key
        if ticket.target_entity_type.upper() in _SPU_LIKE_ENTITY_TYPES
        else None
    )
    safe_summary, safe_evidence = _sanitize_chk044_for_unauthorized(
        ticket.rule_code,
        ticket.error_summary,
        dict(ticket.ai_evidence_snapshot_json or {}),
        can_view_cost_flag=can_view_cost_flag,
    )
    return AlertTicketItem(
        id=ticket.id,
        ticket_no=ticket.ticket_no,
        rule_code=ticket.rule_code,
        orig_no=rule.orig_seq_label if rule else "",
        dept_name=ticket.dept_name,
        dept_code=dept_code,
        check_title=rule.item_title if rule else "",
        severity_level=ticket.severity_level,
        target_entity_type=ticket.target_entity_type,
        target_entity_key=ticket.target_entity_key,
        target_spu=target_spu,
        error_summary=safe_summary,
        error_detail=safe_summary,
        ai_evidence_snapshot_json=safe_evidence,
        hit_count=ticket.hit_count,
        resp_role=rule.resp_role_label if rule else "",
        assignee_user_id=ticket.assignee_user_id,
        resp_user_name=user_name_map.get(ticket.assignee_user_id, ""),
        notify_targets=ticket.notify_roles_snapshot,
        notify_roles_snapshot=ticket.notify_roles_snapshot,
        gm_supervised_flag=ticket.gm_supervised_flag,
        supervise_instruction=ticket.supervise_instruction,
        status=ticket.ticket_status,
        ticket_status=ticket.ticket_status,
        sla_deadline=to_shanghai_iso(ticket.sla_deadline),
        is_overdue=ticket.is_overdue,
        rectify_summary=ticket.rectify_summary,
        rectify_attachments_json=attachments,
        reviewer_user_id=ticket.reviewer_user_id,
        compliance_reviewer_id=ticket.compliance_reviewer_id,
        requires_compliance_dual_sign=ticket.rule_code in COMPLIANCE_DUAL_SIGN_RULES,
        reject_count=ticket.reject_count,
        closed_at=to_shanghai_iso(ticket.closed_at) if ticket.closed_at else None,
        version=ticket.version,
        created_at=to_shanghai_iso(ticket.created_at),
        updated_at=to_shanghai_iso(ticket.updated_at),
    )


async def _fetch_user_name_map(session: AsyncSession, user_ids: set[int]) -> dict[int, str]:
    valid_ids = [uid for uid in user_ids if uid > 0]
    if not valid_ids:
        return {}
    rows = (
        await session.execute(select(SysUser.id, SysUser.real_name).where(SysUser.id.in_(valid_ids)))
    ).all()
    return {int(row[0]): str(row[1]) for row in rows}


async def _load_ticket_or_404(session: AsyncSession, ticket_no: str) -> GovAlertTicket:
    ticket = (
        await session.execute(
            select(GovAlertTicket).where(
                GovAlertTicket.ticket_no == ticket_no,
                GovAlertTicket.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if ticket is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"异常工单不存在: {ticket_no}",
            http_status=status.HTTP_404_NOT_FOUND,
        )
    return ticket


def _can_review_ticket(ticket: GovAlertTicket, user_ctx: UserContext) -> bool:
    roles = set(user_ctx.roles)
    if RoleCode.ROLE_GM.value in roles or RoleCode.ROLE_COMPLIANCE.value in roles:
        return True
    if RoleCode.ROLE_DEPT_HEAD.value in roles:
        own_dept_cn = FIVE_BIZ_DEPT_CODE_TO_NAME.get(user_ctx.dept_code)
        if own_dept_cn and ticket.dept_name == own_dept_cn:
            return True
        head_label = DEPT_HEAD_NOTIFY_LABEL.get(user_ctx.dept_code)
        if head_label and head_label in (ticket.notify_roles_snapshot or ""):
            return True
    return False


async def _find_chk036_qc_review(
    session: AsyncSession,
    target_entity_key: str,
) -> CsScriptAndQcReview | None:
    by_code = (
        await session.execute(
            select(CsScriptAndQcReview).where(
                CsScriptAndQcReview.entry_type == "QC_DEFECT_REVIEW",
                CsScriptAndQcReview.entry_code == target_entity_key,
                CsScriptAndQcReview.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if by_code is not None:
        return by_code

    return (
        await session.execute(
            select(CsScriptAndQcReview)
            .where(
                CsScriptAndQcReview.entry_type == "QC_DEFECT_REVIEW",
                CsScriptAndQcReview.spu_code == target_entity_key,
                CsScriptAndQcReview.is_deleted.is_(False),
            )
            .order_by(CsScriptAndQcReview.updated_at.desc(), CsScriptAndQcReview.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _validate_approved_cs_script(
    session: AsyncSession,
    script_id: int,
) -> CsScriptAndQcReview | None:
    return (
        await session.execute(
            select(CsScriptAndQcReview).where(
                CsScriptAndQcReview.id == script_id,
                CsScriptAndQcReview.entry_type.in_(("PRODUCT_QA", "CS_SCRIPT")),
                CsScriptAndQcReview.approval_status == "APPROVED",
                CsScriptAndQcReview.approved_standard_text.is_not(None),
                func.btrim(CsScriptAndQcReview.approved_standard_text) != "",
                CsScriptAndQcReview.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()


async def list_alerts(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    severity: str | None = None,
    dept_code: str | None = None,
    rule_code: str | None = None,
    ticket_status: str | None = None,
    overdue_only: bool = False,
    active_only: bool = False,
    target_entity_key: str | None = None,
    page: int = 1,
    page_size: int = 20,
    sort_by: str | None = None,
    sort_order: str = "desc",
) -> PaginatedData[AlertTicketItem]:
    """API-003 paginated alert board query with row-level DataScope and Red->Yellow->Blue sort."""
    stmt = select(GovAlertTicket).where(GovAlertTicket.is_deleted.is_(False))
    stmt = apply_alert_ticket_scope(stmt, user_ctx)

    if severity is not None:
        sev_upper = severity.strip().upper()
        if sev_upper not in VALID_SEVERITIES:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法异常等级筛选值: {severity}")
        stmt = stmt.where(GovAlertTicket.severity_level == sev_upper)

    if dept_code is not None:
        dept_cn = _resolve_dept_name_filter(dept_code)
        stmt = stmt.where(GovAlertTicket.dept_name == dept_cn)

    if rule_code is not None:
        cleaned_rule = rule_code.strip().upper()
        if not cleaned_rule:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "rule_code 不可为空白字符串")
        stmt = stmt.where(GovAlertTicket.rule_code == cleaned_rule)

    if ticket_status is not None:
        status_upper = ticket_status.strip().upper()
        if status_upper not in VALID_TICKET_STATUSES:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法工单状态筛选值: {ticket_status}")
        stmt = stmt.where(GovAlertTicket.ticket_status == status_upper)

    if active_only:
        stmt = stmt.where(GovAlertTicket.ticket_status.notin_(ACTIVE_TERMINAL_STATUSES))

    if overdue_only:
        stmt = stmt.where(GovAlertTicket.is_overdue.is_(True))

    if target_entity_key is not None and target_entity_key.strip():
        stmt = stmt.where(GovAlertTicket.target_entity_key.ilike(f"%{target_entity_key.strip()}%"))

    sort_dir = sort_order.strip().lower()
    if sort_dir not in ("asc", "desc"):
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法排序方向: {sort_order}")

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = int((await session.execute(count_stmt)).scalar_one())

    severity_rank = case(
        (GovAlertTicket.severity_level == "HIGH", 1),
        (GovAlertTicket.severity_level == "MEDIUM", 2),
        else_=3,
    )
    if sort_by is None:
        stmt = stmt.order_by(
            severity_rank.asc(),
            GovAlertTicket.is_overdue.desc(),
            GovAlertTicket.created_at.desc(),
            GovAlertTicket.id.desc(),
        )
    else:
        if sort_by not in VALID_SORT_FIELDS:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"不支持的排序字段: {sort_by}")
        col_expr: Any = (
            severity_rank if sort_by == "severity_level" else getattr(GovAlertTicket, sort_by)
        )
        ordered = col_expr.asc() if sort_dir == "asc" else col_expr.desc()
        stmt = stmt.order_by(ordered, GovAlertTicket.id.desc())

    offset = (page - 1) * page_size
    tickets = (await session.execute(stmt.offset(offset).limit(page_size))).scalars().all()

    rule_map = await RuleLoader.load_all_active(session)
    user_ids = {t.assignee_user_id for t in tickets}
    user_name_map = await _fetch_user_name_map(session, user_ids)

    records = [
        _build_ticket_item(
            t,
            rule_map,
            user_name_map,
            can_view_cost_flag=user_ctx.can_view_cost,
        )
        for t in tickets
    ]
    return PaginatedData[AlertTicketItem](
        total=total,
        page=page,
        page_size=page_size,
        records=records,
    )


async def get_alert_detail(
    session: AsyncSession,
    user_ctx: UserContext,
    ticket_no: str,
    *,
    client_ip: str = "",
) -> AlertTicketItem:
    """Fetch a single alert ticket by `ticket_no` enforcing row-level DataScope."""
    ticket = await _load_ticket_or_404(session, ticket_no)
    scoped_stmt = apply_alert_ticket_scope(
        select(GovAlertTicket.id).where(GovAlertTicket.id == ticket.id),
        user_ctx,
    )
    visible_id = (await session.execute(scoped_stmt)).scalar_one_or_none()
    if visible_id is None:
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="gov_alert_ticket",
            entity_id=ticket_no,
            user_ctx=user_ctx,
            detail={"reason": "alert_data_scope_denied", "ticket_dept": ticket.dept_name},
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "当前账号无权查看该异常工单")

    rule_map = await RuleLoader.load_all_active(session)
    user_name_map = await _fetch_user_name_map(session, {ticket.assignee_user_id})
    return _build_ticket_item(
        ticket,
        rule_map,
        user_name_map,
        can_view_cost_flag=user_ctx.can_view_cost,
    )


async def supervise_alert(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    ticket_no: str,
    req: AlertSuperviseRequest,
    client_ip: str = "",
    notifier: WeComNotifier | None = None,
    now: datetime | None = None,
) -> AlertSuperviseResponse:
    """API-004: GM (all depts) or Dept Head (own dept only) supervises/reassigns an active alert."""
    ticket = await _load_ticket_or_404(session, ticket_no)
    roles = set(user_ctx.roles)

    if RoleCode.ROLE_GM.value not in roles:
        own_dept_cn = FIVE_BIZ_DEPT_CODE_TO_NAME.get(user_ctx.dept_code)
        if not (RoleCode.ROLE_DEPT_HEAD.value in roles and own_dept_cn and ticket.dept_name == own_dept_cn):
            await record_security_audit(
                session,
                action_code="RBAC_FORBIDDEN",
                entity_type="gov_alert_ticket",
                entity_id=ticket.ticket_no,
                user_ctx=user_ctx,
                detail={
                    "reason": "supervise_cross_dept_or_role_denied",
                    "ticket_dept": ticket.dept_name,
                    "user_dept": user_ctx.dept_code,
                },
                client_ip=client_ip,
            )
            raise BizError(ErrorCode.RBAC_FORBIDDEN, "仅总经理或本部门主管可对该异常工单下发督办指令")

    if ticket.ticket_status in ACTIVE_TERMINAL_STATUSES:
        raise BizError(
            ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
            "该异常已闭环或已归档，禁止再次督办",
            http_status=status.HTTP_409_CONFLICT,
            data={"ticket_no": ticket.ticket_no, "current_status": ticket.ticket_status},
        )

    assert_version_match(
        ticket,
        req.version,
        entity_type="gov_alert_ticket",
        entity_id=ticket.ticket_no,
    )

    target_assignee_id = (
        req.assignee_user_id if req.assignee_user_id is not None else ticket.assignee_user_id
    )
    assignee_user = (
        await session.execute(
            select(SysUser).where(
                SysUser.id == target_assignee_id,
                SysUser.account_status == "ACTIVE",
                SysUser.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if assignee_user is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"目标责任人不存在或已停用: user_id={target_assignee_id}",
        )

    local_now = _normalize_shanghai(now or datetime.now(SHANGHAI_TZ))
    new_sla_deadline = ticket.sla_deadline
    if req.sla_deadline is not None:
        candidate_sla = _normalize_shanghai(req.sla_deadline)
        if ticket.severity_level == "HIGH":
            rule = await RuleLoader.get_rule(session, ticket.rule_code)
            allowed_max = calc_sla_deadline(
                "HIGH",
                rule.sla_hours,
                now=ticket.created_at,
                threshold_params=rule.threshold_params,
            )
            if candidate_sla <= local_now or candidate_sla > allowed_max:
                raise BizError(
                    ErrorCode.RED_SLA_OUT_OF_WINDOW,
                    "红色项SLA截止时间不得跨出当日规定窗口",
                    data={
                        "requested_sla": to_shanghai_iso(candidate_sla),
                        "max_allowed_sla": to_shanghai_iso(allowed_max),
                    },
                )
        elif candidate_sla <= local_now:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "SLA截止时间必须晚于当前时间")
        new_sla_deadline = candidate_sla

    before_snapshot = serialize_audit_snapshot(ticket)
    next_status = "DISPATCHED" if ticket.ticket_status == "DETECTED" else ticket.ticket_status
    next_gm_flag = ticket.gm_supervised_flag or (RoleCode.ROLE_GM.value in roles)
    comment_clean = req.supervise_comment.strip()

    updated = await update_with_version(
        session,
        GovAlertTicket,
        entity_id=ticket.id,
        expected_version=req.version,
        values={
            "ticket_status": next_status,
            "assignee_user_id": target_assignee_id,
            "gm_supervised_flag": next_gm_flag,
            "supervise_instruction": comment_clean[:512],
            "sla_deadline": new_sla_deadline,
        },
        updated_by=user_ctx.user_id,
    )
    assert updated is not None

    audit_row = await write_audit_log(
        session,
        module_code="M01_ALERT_SUPERVISE",
        action_code="ALERT_SUPERVISED",
        entity_type="gov_alert_ticket",
        entity_id=updated.ticket_no,
        before_snapshot=before_snapshot,
        after_snapshot=updated,
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    wecom = notifier if notifier is not None else WeComNotifier()
    mentioned = [assignee_user.im_webhook_userid] if assignee_user.im_webhook_userid else None
    dispatch_res = await wecom.send_supervise_card(
        ticket_no=updated.ticket_no,
        rule_code=updated.rule_code,
        severity_level=updated.severity_level,
        dept_name=updated.dept_name,
        target_entity_key=updated.target_entity_key,
        error_summary=updated.error_summary,
        sla_deadline=updated.sla_deadline,
        supervisor_label=f"{user_ctx.real_name}({','.join(user_ctx.roles)})",
        supervise_comment=comment_clean,
        assignee_name=assignee_user.real_name,
        mentioned_userid_list=mentioned,
    )

    return AlertSuperviseResponse(
        ticket_no=updated.ticket_no,
        status=updated.ticket_status,
        ticket_status=updated.ticket_status,
        assignee_user_id=updated.assignee_user_id,
        assignee_name=assignee_user.real_name,
        gm_supervised_flag=updated.gm_supervised_flag,
        supervised_by=user_ctx.real_name,
        supervised_at=to_shanghai_iso(local_now),
        supervise_instruction=comment_clean,
        sla_deadline=to_shanghai_iso(updated.sla_deadline),
        im_push_status=dispatch_res.status,
        audit_log_id=audit_row.id,
        new_version=updated.version,
        version=updated.version,
    )


async def rectify_or_review_alert(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    ticket_no: str,
    req: AlertRectifyOrReviewRequest,
    client_ip: str = "",
    notifier: WeComNotifier | None = None,
    now: datetime | None = None,
) -> AlertWorkflowResponse:
    """API-008: Full alert rectification & dual-sign/dual-loop review closure state machine."""
    ticket = await _load_ticket_or_404(session, ticket_no)
    local_now = _normalize_shanghai(now or datetime.now(SHANGHAI_TZ))
    before_snapshot = serialize_audit_snapshot(ticket)
    prev_status = ticket.ticket_status
    comment_clean = req.comment.strip()
    attachments = [u.strip() for u in req.attachment_urls if u and u.strip()]

    # ------------------------------------------------------------------
    # Action 1: SUBMIT_RECTIFY (assignee submits remediation & evidence)
    # ------------------------------------------------------------------
    if req.action == "SUBMIT_RECTIFY":
        if ticket.assignee_user_id != user_ctx.user_id:
            await record_security_audit(
                session,
                action_code="RBAC_FORBIDDEN",
                entity_type="gov_alert_ticket",
                entity_id=ticket.ticket_no,
                user_ctx=user_ctx,
                detail={"reason": "only_assignee_can_submit_rectify"},
                client_ip=client_ip,
            )
            raise BizError(ErrorCode.RBAC_FORBIDDEN, "仅工单当前责任人可提交整改复核")

        if ticket.ticket_status not in ("DETECTED", "DISPATCHED", "RECTIFYING", "REJECTED_REOPEN"):
            raise BizError(
                ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                f"当前工单状态({ticket.ticket_status})不可提交整改",
                http_status=status.HTTP_409_CONFLICT,
                data={"ticket_no": ticket.ticket_no, "current_status": ticket.ticket_status},
            )

        assert_version_match(
            ticket,
            req.version,
            entity_type="gov_alert_ticket",
            entity_id=ticket.ticket_no,
        )

        if len(comment_clean) < 10:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                "整改结果说明不得少于10个字，请详细说明处理动作",
            )

        req_img_cnt = _required_red_attachment_count(ticket)
        if len(attachments) < req_img_cnt:
            msg = (
                "CHK-021 防打假高风险项须上传改前+改后至少2张截图凭证，禁止提交"
                if ticket.rule_code == "CHK-021"
                else "红色高风险项缺少整改留痕截图凭证，禁止提交"
            )
            raise BizError(
                ErrorCode.RED_ALERT_MISSING_EVIDENCE,
                msg,
                data={"required_attachments": req_img_cnt, "actual_attachments": len(attachments)},
            )

        if ticket.rule_code == "CHK-036" and req.linked_script_id is not None:
            script_row = await _validate_approved_cs_script(session, req.linked_script_id)
            if script_row is None:
                raise BizError(
                    ErrorCode.CHK036_DUAL_LOOP_INCOMPLETE,
                    f"关联的标准话术 ID={req.linked_script_id} 不存在或尚未审核生效(APPROVED)",
                )
            qc_rec = await _find_chk036_qc_review(session, ticket.target_entity_key)
            if qc_rec is not None:
                qc_rec.linked_standard_script_id = script_row.id
                qc_rec.updated_by = user_ctx.user_id

        updated = await update_with_version(
            session,
            GovAlertTicket,
            entity_id=ticket.id,
            expected_version=req.version,
            values={
                "ticket_status": "PENDING_REVIEW",
                "rectify_summary": comment_clean,
                "rectify_attachments_json": attachments,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None

        audit_row = await write_audit_log(
            session,
            module_code="M01_ALERT_WORKFLOW",
            action_code="ALERT_RECTIFY_SUBMITTED",
            entity_type="gov_alert_ticket",
            entity_id=updated.ticket_no,
            before_snapshot=before_snapshot,
            after_snapshot=updated,
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return AlertWorkflowResponse(
            ticket_no=updated.ticket_no,
            prev_status=prev_status,
            current_status=updated.ticket_status,
            closed_at=None,
            reviewer_name=None,
            reviewer_user_id=updated.reviewer_user_id,
            compliance_reviewer_id=updated.compliance_reviewer_id,
            dual_sign_pending=False,
            note="已提交整改凭证，等待主管/合规复核",
            reject_count=updated.reject_count,
            audit_log_id=audit_row.id,
            new_version=updated.version,
            version=updated.version,
        )

    # ------------------------------------------------------------------
    # Review / Archive Actions: SoD anti-self-review FIRST (TC-004 -> 40303)
    # ------------------------------------------------------------------
    if ticket.assignee_user_id == user_ctx.user_id:
        await record_security_audit(
            session,
            action_code="SOD_SELF_REVIEW_BLOCKED",
            entity_type="gov_alert_ticket",
            entity_id=ticket.ticket_no,
            user_ctx=user_ctx,
            detail={"action": req.action, "error_code": int(ErrorCode.SOD_SELF_REVIEW_FORBIDDEN)},
            client_ip=client_ip,
        )
        assert_not_self_review(
            ticket.assignee_user_id,
            user_ctx,
            message="职责分离限制：整改提交人本人不可自审自关工单",
        )

    if not _can_review_ticket(ticket, user_ctx):
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="gov_alert_ticket",
            entity_id=ticket.ticket_no,
            user_ctx=user_ctx,
            detail={
                "action": req.action,
                "ticket_dept": ticket.dept_name,
                "user_roles": list(user_ctx.roles),
            },
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "当前账号非授权复核人，无权执行复核或归档操作")

    assert_version_match(
        ticket,
        req.version,
        entity_type="gov_alert_ticket",
        entity_id=ticket.ticket_no,
    )

    roles = set(user_ctx.roles)

    # ------------------------------------------------------------------
    # Action 2: REJECT_REOPEN (reject back to assignee, keep original SLA)
    # ------------------------------------------------------------------
    if req.action == "REJECT_REOPEN":
        if ticket.ticket_status != "PENDING_REVIEW":
            raise BizError(
                ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                f"仅待复核(PENDING_REVIEW)工单可执行驳回，当前状态为 {ticket.ticket_status}",
                http_status=status.HTTP_409_CONFLICT,
            )
        if len(comment_clean) < 2:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "驳回重改时必须填写明确的驳回整改意见")

        updated = await update_with_version(
            session,
            GovAlertTicket,
            entity_id=ticket.id,
            expected_version=req.version,
            values={
                "ticket_status": "REJECTED_REOPEN",
                "reject_count": ticket.reject_count + 1,
                "reviewer_user_id": None,
                "compliance_reviewer_id": None,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None

        audit_row = await write_audit_log(
            session,
            module_code="M01_ALERT_WORKFLOW",
            action_code="ALERT_REVIEW_REJECTED",
            entity_type="gov_alert_ticket",
            entity_id=updated.ticket_no,
            before_snapshot=before_snapshot,
            after_snapshot={
                **serialize_audit_snapshot(updated),
                "reject_comment": comment_clean,
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return AlertWorkflowResponse(
            ticket_no=updated.ticket_no,
            prev_status=prev_status,
            current_status=updated.ticket_status,
            closed_at=None,
            reviewer_name=user_ctx.real_name,
            reviewer_user_id=None,
            compliance_reviewer_id=None,
            dual_sign_pending=False,
            note=f"已驳回重改（累计驳回 {updated.reject_count} 次，原SLA截止时间不变）",
            reject_count=updated.reject_count,
            audit_log_id=audit_row.id,
            new_version=updated.version,
            version=updated.version,
        )

    # ------------------------------------------------------------------
    # Action 3: ARCHIVE_FALSE_POSITIVE
    # ------------------------------------------------------------------
    if req.action == "ARCHIVE_FALSE_POSITIVE":
        if ticket.ticket_status in ACTIVE_TERMINAL_STATUSES:
            raise BizError(
                ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                f"工单已处于终态({ticket.ticket_status})，不可重复归档",
                http_status=status.HTTP_409_CONFLICT,
            )
        if len(comment_clean) < 10:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "误报归档原因说明不得少于10个字")

        if ticket.severity_level == "HIGH" and not (
            RoleCode.ROLE_GM.value in roles or RoleCode.ROLE_COMPLIANCE.value in roles
        ):
            raise BizError(
                ErrorCode.MISSING_DUAL_SIGN_APPROVAL,
                "红色高风险工单误报归档须由总经理或合规专员终审确认",
            )

        archive_values: dict[str, Any] = {
            "ticket_status": "FALSE_POSITIVE_ARCHIVED",
            "closed_at": local_now,
            "reviewer_user_id": ticket.reviewer_user_id or user_ctx.user_id,
        }
        if RoleCode.ROLE_COMPLIANCE.value in roles:
            archive_values["compliance_reviewer_id"] = user_ctx.user_id

        updated = await update_with_version(
            session,
            GovAlertTicket,
            entity_id=ticket.id,
            expected_version=req.version,
            values=archive_values,
            updated_by=user_ctx.user_id,
        )
        assert updated is not None

        audit_row = await write_audit_log(
            session,
            module_code="M01_ALERT_WORKFLOW",
            action_code="ALERT_FALSE_POSITIVE_ARCHIVED",
            entity_type="gov_alert_ticket",
            entity_id=updated.ticket_no,
            before_snapshot=before_snapshot,
            after_snapshot={
                **serialize_audit_snapshot(updated),
                "false_positive_reason": comment_clean,
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return AlertWorkflowResponse(
            ticket_no=updated.ticket_no,
            prev_status=prev_status,
            current_status=updated.ticket_status,
            closed_at=to_shanghai_iso(updated.closed_at) if updated.closed_at else None,
            reviewer_name=user_ctx.real_name,
            reviewer_user_id=updated.reviewer_user_id,
            compliance_reviewer_id=updated.compliance_reviewer_id,
            dual_sign_pending=False,
            note="已确认误报归档",
            reject_count=updated.reject_count,
            audit_log_id=audit_row.id,
            new_version=updated.version,
            version=updated.version,
        )

    # ------------------------------------------------------------------
    # Action 4: APPROVE_CLOSE (Red 42206, CHK-021/011 40304, CHK-036 42207)
    # ------------------------------------------------------------------
    if ticket.ticket_status != "PENDING_REVIEW":
        raise BizError(
            ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
            f"仅待复核(PENDING_REVIEW)工单可执行复核闭环，当前状态为 {ticket.ticket_status}",
            http_status=status.HTTP_409_CONFLICT,
        )

    # Gate 1: Defensive red-ticket evidence check (42206)
    req_img_cnt = _required_red_attachment_count(ticket)
    stored_imgs = [u for u in (ticket.rectify_attachments_json or []) if isinstance(u, str) and u.strip()]
    if len(stored_imgs) < req_img_cnt:
        raise BizError(
            ErrorCode.RED_ALERT_MISSING_EVIDENCE,
            "红色高风险项缺少整改留痕截图凭证，禁止关单",
            data={"required_attachments": req_img_cnt, "actual_attachments": len(stored_imgs)},
        )

    # Gate 2: CHK-021 / CHK-011 DeptHead + Compliance dual-sign (40304)
    final_reviewer_id = ticket.reviewer_user_id or user_ctx.user_id
    final_compliance_id = ticket.compliance_reviewer_id

    if ticket.rule_code in COMPLIANCE_DUAL_SIGN_RULES:
        is_compliance = RoleCode.ROLE_COMPLIANCE.value in roles
        is_head_or_gm = bool({RoleCode.ROLE_DEPT_HEAD.value, RoleCode.ROLE_GM.value} & roles)

        if ticket.reviewer_user_id is None:
            if not is_head_or_gm:
                raise BizError(
                    ErrorCode.MISSING_DUAL_SIGN_APPROVAL,
                    f"{ticket.rule_code} 合规高风险工单须先由部门主管完成初审，再由合规专员双签终审",
                )
            first_leg = await update_with_version(
                session,
                GovAlertTicket,
                entity_id=ticket.id,
                expected_version=req.version,
                values={"reviewer_user_id": user_ctx.user_id},
                updated_by=user_ctx.user_id,
            )
            assert first_leg is not None
            audit_row = await write_audit_log(
                session,
                module_code="M01_ALERT_WORKFLOW",
                action_code="ALERT_FIRST_REVIEW_APPROVED",
                entity_type="gov_alert_ticket",
                entity_id=first_leg.ticket_no,
                before_snapshot=before_snapshot,
                after_snapshot={
                    **serialize_audit_snapshot(first_leg),
                    "review_comment": comment_clean,
                },
                user_ctx=user_ctx,
                client_ip=client_ip,
                flush=True,
            )
            await session.commit()

            wecom = notifier if notifier is not None else WeComNotifier()
            await wecom.send_alert_card(
                ticket_no=first_leg.ticket_no,
                rule_code=first_leg.rule_code,
                severity_level=first_leg.severity_level,
                dept_name=first_leg.dept_name,
                target_entity_key=first_leg.target_entity_key,
                error_summary=f"主管已初审通过，待合规专员双签终审：{first_leg.error_summary}",
                sla_deadline=first_leg.sla_deadline,
                notify_roles="合规专员",
                hit_count=first_leg.hit_count,
            )

            return AlertWorkflowResponse(
                ticket_no=first_leg.ticket_no,
                prev_status=prev_status,
                current_status=first_leg.ticket_status,
                closed_at=None,
                reviewer_name=user_ctx.real_name,
                reviewer_user_id=first_leg.reviewer_user_id,
                compliance_reviewer_id=None,
                dual_sign_pending=True,
                pending_role=RoleCode.ROLE_COMPLIANCE.value,
                note="主管已复核，待合规专员双签终审",
                reject_count=first_leg.reject_count,
                audit_log_id=audit_row.id,
                new_version=first_leg.version,
                version=first_leg.version,
            )

        # Second leg: Compliance co-sign required and distinct from first reviewer
        if ticket.compliance_reviewer_id is None:
            if not is_compliance:
                raise BizError(
                    ErrorCode.MISSING_DUAL_SIGN_APPROVAL,
                    f"{ticket.rule_code} 合规高风险工单须合规专员完成第二棒双签终审方可闭环",
                )
            if ticket.reviewer_user_id == user_ctx.user_id:
                raise BizError(
                    ErrorCode.MISSING_DUAL_SIGN_APPROVAL,
                    "职责分离限制：双签终审合规专员不可与初审主管为同一人",
                )
            final_compliance_id = user_ctx.user_id

    # Gate 3: CHK-036 standard CS script + warehouse QC sign dual-loop (42207)
    qc_rec_to_close: CsScriptAndQcReview | None = None
    if ticket.rule_code == "CHK-036":
        qc_rec = await _find_chk036_qc_review(session, ticket.target_entity_key)
        if qc_rec is None:
            raise BizError(
                ErrorCode.CHK036_DUAL_LOOP_INCOMPLETE,
                "未找到对应的月度品控复盘记录，无法验证话术与后道仓管双闭环条件",
            )

        if req.linked_script_id is not None:
            candidate_script = await _validate_approved_cs_script(session, req.linked_script_id)
            if candidate_script is None:
                raise BizError(
                    ErrorCode.CHK036_DUAL_LOOP_INCOMPLETE,
                    f"关联标准话术 ID={req.linked_script_id} 不存在或未审核生效(APPROVED)",
                )
            qc_rec.linked_standard_script_id = candidate_script.id

        missing_conditions: list[str] = []
        if qc_rec.linked_standard_script_id is None:
            missing_conditions.append("缺少已审核生效(APPROVED)的标准应答话术")
        else:
            linked_script = await _validate_approved_cs_script(
                session,
                qc_rec.linked_standard_script_id,
            )
            if linked_script is None:
                missing_conditions.append("关联的标准应答话术尚未审核生效(APPROVED)")

        if qc_rec.warehouse_sign_status != "SIGNED_EXECUTING":
            missing_conditions.append("后道仓管尚未签收执行品控预警单(SIGNED_EXECUTING)")

        if missing_conditions:
            raise BizError(
                ErrorCode.CHK036_DUAL_LOOP_INCOMPLETE,
                "品控复盘必须同时完成①补齐审核标准话术 与 ②后道仓管签收预警单 方可闭环",
                data={
                    "missing_conditions": missing_conditions,
                    "linked_standard_script_id": qc_rec.linked_standard_script_id,
                    "warehouse_sign_status": qc_rec.warehouse_sign_status,
                },
            )
        qc_rec_to_close = qc_rec

    # Final atomic close inside same transaction
    if qc_rec_to_close is not None:
        qc_rec_to_close.approval_status = "DUAL_LOOP_CLOSED"
        qc_rec_to_close.updated_by = user_ctx.user_id

    updated = await update_with_version(
        session,
        GovAlertTicket,
        entity_id=ticket.id,
        expected_version=req.version,
        values={
            "ticket_status": "CLOSED",
            "closed_at": local_now,
            "reviewer_user_id": final_reviewer_id,
            "compliance_reviewer_id": final_compliance_id,
        },
        updated_by=user_ctx.user_id,
    )
    assert updated is not None

    audit_row = await write_audit_log(
        session,
        module_code="M01_ALERT_WORKFLOW",
        action_code="ALERT_CLOSED",
        entity_type="gov_alert_ticket",
        entity_id=updated.ticket_no,
        before_snapshot=before_snapshot,
        after_snapshot={
            **serialize_audit_snapshot(updated),
            "review_comment": comment_clean,
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return AlertWorkflowResponse(
        ticket_no=updated.ticket_no,
        prev_status=prev_status,
        current_status=updated.ticket_status,
        closed_at=to_shanghai_iso(updated.closed_at) if updated.closed_at else None,
        reviewer_name=user_ctx.real_name,
        reviewer_user_id=updated.reviewer_user_id,
        compliance_reviewer_id=updated.compliance_reviewer_id,
        dual_sign_pending=False,
        note="复核通过，工单已闭环消警",
        reject_count=updated.reject_count,
        audit_log_id=audit_row.id,
        new_version=updated.version,
        version=updated.version,
    )
