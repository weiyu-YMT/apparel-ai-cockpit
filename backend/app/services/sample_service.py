"""Business services for API-015/016 sample garment ledger, race-free borrow & CHK-NEW2 patrol."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta

from fastapi import status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import UserContext, record_security_audit
from app.models.governance import SysUser
from app.models.product import ProdSampleGarment, ProdSampleLoanLog, ProdSpuMaster
from app.rules.alert_engine import AlertEngine
from app.rules.rule_loader import RuleLoader
from app.schemas.common import to_shanghai_iso
from app.schemas.sample import (
    SampleCreateRequest,
    SampleCreateResponse,
    SampleGarmentDetail,
    SampleGarmentItem,
    SampleLedgerPage,
    SampleLedgerStats,
    SampleLoanAndPatrolRequest,
    SampleLoanAndPatrolResponse,
    SampleLoanLogItem,
)

VALID_SAMPLE_STATUSES: frozenset[str] = frozenset(
    {
        "IN_LIBRARY",
        "PENDING_CONFIRM",
        "PENDING_SHOOTING",
        "BORROWED_LIVE",
        "PENDING_RETURN",
        "RETURNED_SUPPLIER",
        "MISSING_NOT_FOUND",
        "DAMAGED",
        "LOST",
    }
)
BORROWED_ACTIVE_STATUSES: tuple[str, ...] = (
    "PENDING_CONFIRM",
    "PENDING_SHOOTING",
    "BORROWED_LIVE",
    "PENDING_RETURN",
)
ABNORMAL_SAMPLE_STATUSES: tuple[str, ...] = ("MISSING_NOT_FOUND", "DAMAGED", "LOST")
STAGNANT_CHECK_STATUSES: tuple[str, ...] = (
    "PENDING_CONFIRM",
    "PENDING_SHOOTING",
    "PENDING_RETURN",
)

_PURPOSE_TO_STATUS: dict[str, str] = {
    "SHOOTING": "PENDING_SHOOTING",
    "LIVE": "BORROWED_LIVE",
    "CONFIRM": "PENDING_CONFIRM",
    "RETURN_PENDING": "PENDING_RETURN",
}


def _now_shanghai(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(SHANGHAI_TZ)
    if now.tzinfo is None:
        return now.replace(tzinfo=SHANGHAI_TZ)
    return now.astimezone(SHANGHAI_TZ)


def _generate_sample_code(now: datetime) -> str:
    return f"SMP-{now.strftime('%Y%m')}-{secrets.token_hex(4).upper()}"


def _build_qr_payload(sample_code: str, storage_zone: str) -> str:
    return f"apparel-cockpit://sample/{sample_code}?zone={storage_zone}"


async def _fetch_user_names(session: AsyncSession, user_ids: set[int]) -> dict[int, str]:
    valid_ids = [uid for uid in user_ids if uid > 0]
    if not valid_ids:
        return {}
    rows = (
        await session.execute(select(SysUser.id, SysUser.real_name).where(SysUser.id.in_(valid_ids)))
    ).all()
    return {int(r[0]): str(r[1]) for r in rows}


async def _fetch_spu_codes(session: AsyncSession, spu_ids: set[int]) -> dict[int, str]:
    valid_ids = [sid for sid in spu_ids if sid > 0]
    if not valid_ids:
        return {}
    rows = (
        await session.execute(
            select(ProdSpuMaster.id, ProdSpuMaster.spu_code).where(ProdSpuMaster.id.in_(valid_ids))
        )
    ).all()
    return {int(r[0]): str(r[1]) for r in rows}


def _sample_to_dto(
    sample: ProdSampleGarment,
    *,
    spu_code_map: dict[int, str],
    user_name_map: dict[int, str],
    now: datetime,
) -> SampleGarmentItem:
    is_overdue = bool(
        sample.sample_status in BORROWED_ACTIVE_STATUSES
        and sample.expected_return_at is not None
        and sample.expected_return_at.astimezone(SHANGHAI_TZ) < now
    )
    return SampleGarmentItem(
        id=sample.id,
        sample_code=sample.sample_code,
        spu_id=sample.spu_id,
        spu_code=spu_code_map.get(sample.spu_id) if sample.spu_id else None,
        temp_style_name=sample.temp_style_name,
        supplier_id=sample.supplier_id,
        storage_zone=sample.storage_zone,
        status=sample.sample_status,
        sample_status=sample.sample_status,
        current_holder_id=sample.current_holder_id,
        current_holder_name=(
            user_name_map.get(sample.current_holder_id, "") if sample.current_holder_id else ""
        ),
        expected_return_at=(
            to_shanghai_iso(sample.expected_return_at) if sample.expected_return_at else None
        ),
        is_overdue=is_overdue,
        abnormal_detected_at=(
            to_shanghai_iso(sample.abnormal_detected_at) if sample.abnormal_detected_at else None
        ),
        abnormal_follow_note=sample.abnormal_follow_note,
        escalated_to_head=sample.escalated_to_head,
        qr_label_payload=_build_qr_payload(sample.sample_code, sample.storage_zone),
        version=sample.version,
        created_at=to_shanghai_iso(sample.created_at),
        updated_at=to_shanghai_iso(sample.updated_at),
    )


async def create_sample_garment(
    session: AsyncSession,
    user_ctx: UserContext,
    req: SampleCreateRequest,
    *,
    client_ip: str = "",
) -> SampleCreateResponse:
    """API-015: Register inbound sample garment with unique code, QR label & INBOUND loan log."""
    local_now = _now_shanghai()
    sample_code = (
        req.sample_code.strip().upper()
        if req.sample_code and req.sample_code.strip()
        else _generate_sample_code(local_now)
    )

    # Check duplicate sample_code -> 409 / 40904
    dup = (
        await session.execute(
            select(ProdSampleGarment.id).where(ProdSampleGarment.sample_code == sample_code)
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise BizError(
            ErrorCode.DUPLICATE_SAMPLE_SEQUENCE,
            f"同一批次样衣唯一码重复: {sample_code}",
            data={"duplicate_sample_code": sample_code},
        )

    resolved_spu_id = req.spu_id
    resolved_spu_name = ""
    if resolved_spu_id is None and req.spu_code and req.spu_code.strip():
        spu_row = (
            await session.execute(
                select(ProdSpuMaster).where(
                    ProdSpuMaster.spu_code == req.spu_code.strip().upper(),
                    ProdSpuMaster.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if spu_row is not None:
            resolved_spu_id = spu_row.id
            resolved_spu_name = spu_row.spu_name

    label_parts = [
        req.temp_style_name.strip() if req.temp_style_name and req.temp_style_name.strip() else resolved_spu_name,
        req.color_name.strip(),
        req.size_code.strip().upper(),
    ]
    style_label = " ".join(p for p in label_parts if p).strip() or (req.spu_code or sample_code)

    try:
        garment = ProdSampleGarment(
            sample_code=sample_code,
            spu_id=resolved_spu_id,
            temp_style_name=style_label[:128],
            supplier_id=req.supplier_id,
            storage_zone=req.storage_zone.strip(),
            sample_status="IN_LIBRARY",
            created_by=user_ctx.user_id,
            updated_by=user_ctx.user_id,
        )
        session.add(garment)
        await session.flush()

        # Append-only INSERT into prod_sample_loan_log (never UPDATE/DELETE)
        loan_log = ProdSampleLoanLog(
            sample_id=garment.id,
            action_type="INBOUND",
            borrower_user_id=user_ctx.user_id,
            loan_purpose="INBOUND",
            from_status="IN_LIBRARY",
            to_status="IN_LIBRARY",
            condition_remark=req.condition_remark.strip()[:512],
            created_by=user_ctx.user_id,
            updated_by=user_ctx.user_id,
        )
        session.add(loan_log)
        await session.flush()

        audit_row = await write_audit_log(
            session,
            module_code="M02_SAMPLE",
            action_code="SAMPLE_INBOUND",
            entity_type="prod_sample_garment",
            entity_id=garment.sample_code,
            before_snapshot={},
            after_snapshot=serialize_audit_snapshot(garment),
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise BizError(
            ErrorCode.DUPLICATE_SAMPLE_SEQUENCE,
            f"样衣唯一码重复或关联外键无效: {sample_code}",
        ) from exc

    return SampleCreateResponse(
        sample_id=garment.id,
        sample_code=garment.sample_code,
        status=garment.sample_status,
        sample_status=garment.sample_status,
        temp_style_name=garment.temp_style_name,
        storage_zone=garment.storage_zone,
        qr_label_payload=_build_qr_payload(garment.sample_code, garment.storage_zone),
        loan_log_id=loan_log.id,
        audit_log_id=audit_row.id,
        version=garment.version,
    )


async def list_sample_garments(
    session: AsyncSession,
    *,
    sample_status: str | None = None,
    storage_zone: str | None = None,
    holder_user_id: int | None = None,
    keyword: str | None = None,
    overdue_only: bool = False,
    abnormal_only: bool = False,
    page: int = 1,
    page_size: int = 20,
    now: datetime | None = None,
) -> SampleLedgerPage:
    """API-015 paginated sample garment ledger with PAGE-007 summary counters."""
    local_now = _now_shanghai(now)
    base_rows = (
        await session.execute(
            select(ProdSampleGarment).where(ProdSampleGarment.is_deleted.is_(False))
        )
    ).scalars().all()

    stats = SampleLedgerStats(
        total_count=len(base_rows),
        in_library_count=sum(1 for r in base_rows if r.sample_status == "IN_LIBRARY"),
        borrowed_active_count=sum(1 for r in base_rows if r.sample_status in BORROWED_ACTIVE_STATUSES),
        overdue_count=sum(
            1
            for r in base_rows
            if r.sample_status in BORROWED_ACTIVE_STATUSES
            and r.expected_return_at is not None
            and r.expected_return_at.astimezone(SHANGHAI_TZ) < local_now
        ),
        abnormal_count=sum(1 for r in base_rows if r.sample_status in ABNORMAL_SAMPLE_STATUSES),
    )

    stmt = select(ProdSampleGarment).where(ProdSampleGarment.is_deleted.is_(False))
    if sample_status is not None:
        st = sample_status.strip().upper()
        if st not in VALID_SAMPLE_STATUSES:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法样衣状态枚举: {sample_status}")
        stmt = stmt.where(ProdSampleGarment.sample_status == st)
    if storage_zone and storage_zone.strip():
        stmt = stmt.where(ProdSampleGarment.storage_zone == storage_zone.strip())
    if holder_user_id is not None:
        stmt = stmt.where(ProdSampleGarment.current_holder_id == holder_user_id)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                ProdSampleGarment.sample_code.ilike(kw),
                ProdSampleGarment.temp_style_name.ilike(kw),
            )
        )
    if overdue_only:
        stmt = stmt.where(
            ProdSampleGarment.sample_status.in_(BORROWED_ACTIVE_STATUSES),
            ProdSampleGarment.expected_return_at.is_not(None),
            ProdSampleGarment.expected_return_at < local_now,
        )
    if abnormal_only:
        stmt = stmt.where(ProdSampleGarment.sample_status.in_(ABNORMAL_SAMPLE_STATUSES))

    filtered = (
        await session.execute(
            stmt.order_by(ProdSampleGarment.updated_at.desc(), ProdSampleGarment.id.desc())
        )
    ).scalars().all()
    total = len(filtered)
    page_rows = filtered[(page - 1) * page_size : page * page_size]

    spu_map = await _fetch_spu_codes(
        session, {r.spu_id for r in page_rows if r.spu_id is not None}
    )
    user_map = await _fetch_user_names(
        session, {r.current_holder_id for r in page_rows if r.current_holder_id is not None}
    )
    return SampleLedgerPage(
        total=total,
        page=page,
        page_size=page_size,
        stats=stats,
        records=[
            _sample_to_dto(r, spu_code_map=spu_map, user_name_map=user_map, now=local_now)
            for r in page_rows
        ],
    )


async def get_sample_detail(
    session: AsyncSession,
    sample_code: str,
) -> SampleGarmentDetail:
    """Fetch single sample garment detail along with its append-only loan history."""
    local_now = _now_shanghai()
    sample = (
        await session.execute(
            select(ProdSampleGarment).where(
                ProdSampleGarment.sample_code == sample_code.strip().upper(),
                ProdSampleGarment.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if sample is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"样衣记录不存在: {sample_code}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    logs = (
        await session.execute(
            select(ProdSampleLoanLog)
            .where(
                ProdSampleLoanLog.sample_id == sample.id,
                ProdSampleLoanLog.is_deleted.is_(False),
            )
            .order_by(ProdSampleLoanLog.id.desc())
        )
    ).scalars().all()

    user_ids = {log.borrower_user_id for log in logs}
    if sample.current_holder_id:
        user_ids.add(sample.current_holder_id)
    user_map = await _fetch_user_names(session, user_ids)
    spu_map = await _fetch_spu_codes(session, {sample.spu_id} if sample.spu_id else set())

    base = _sample_to_dto(sample, spu_code_map=spu_map, user_name_map=user_map, now=local_now)
    return SampleGarmentDetail(
        **base.model_dump(),
        loan_logs=[
            SampleLoanLogItem(
                id=log.id,
                sample_id=log.sample_id,
                action_type=log.action_type,
                borrower_user_id=log.borrower_user_id,
                borrower_name=user_map.get(log.borrower_user_id, ""),
                loan_purpose=log.loan_purpose,
                from_status=log.from_status,
                to_status=log.to_status,
                condition_remark=log.condition_remark,
                created_at=to_shanghai_iso(log.created_at),
            )
            for log in logs
        ],
    )


async def _lock_sample_or_404(session: AsyncSession, sample_code: str) -> ProdSampleGarment:
    sample = (
        await session.execute(
            select(ProdSampleGarment)
            .where(
                ProdSampleGarment.sample_code == sample_code.strip().upper(),
                ProdSampleGarment.is_deleted.is_(False),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if sample is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"样衣记录不存在: {sample_code}",
            http_status=status.HTTP_404_NOT_FOUND,
        )
    return sample


async def execute_sample_loan_or_patrol(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: SampleLoanAndPatrolRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
) -> SampleLoanAndPatrolResponse:
    """API-016: Race-free exclusive borrow (FOR UPDATE -> 40905), return, abnormal & CHK-NEW2 patrol."""
    local_now = _now_shanghai(now)
    actor_id = user_ctx.user_id if user_ctx is not None else 0

    # ------------------------------------------------------------------
    # Action 1: DAILY_PATROL (JOB-002 / TC-017 overdue & >24h escalation)
    # ------------------------------------------------------------------
    if req.action == "DAILY_PATROL":
        rule = await RuleLoader.get_rule(session, "CHK-NEW2")
        escalate_after_hours = rule.get_int("escalate_after_hours", 24)
        stagnant_hours = rule.get_int("stagnant_hours", 24)
        escalate_delta = timedelta(hours=escalate_after_hours)
        stagnant_delta = timedelta(hours=stagnant_hours)

        samples = (
            await session.execute(
                select(ProdSampleGarment)
                .where(
                    ProdSampleGarment.is_deleted.is_(False),
                    ProdSampleGarment.sample_status != "RETURNED_SUPPLIER",
                )
                .order_by(ProdSampleGarment.id.asc())
            )
        ).scalars().all()

        reminded_codes: list[str] = []
        escalated_codes: list[str] = []
        escalated_tickets: list[str] = []

        for sample in samples:
            reason: str | None = None
            is_overdue = bool(
                sample.sample_status in BORROWED_ACTIVE_STATUSES
                and sample.expected_return_at is not None
                and sample.expected_return_at.astimezone(SHANGHAI_TZ) < local_now
            )
            is_abnormal = sample.sample_status in ABNORMAL_SAMPLE_STATUSES
            is_stagnant = bool(
                sample.sample_status in STAGNANT_CHECK_STATUSES
                and (local_now - sample.updated_at.astimezone(SHANGHAI_TZ)) >= stagnant_delta
            )

            if is_abnormal:
                reason = f"样衣处于异常状态({sample.sample_status})待跟进处理"
            elif is_overdue:
                reason = f"样衣已超过预计归还时间({to_shanghai_iso(sample.expected_return_at)})长期未归还"  # type: ignore[arg-type]
            elif is_stagnant:
                reason = f"样衣停留在 {sample.sample_status} 状态超过 {stagnant_hours} 小时无人跟进"

            if reason is None:
                continue

            if sample.abnormal_detected_at is None:
                # Stage 1: first reminder
                sample.abnormal_detected_at = local_now
                sample.updated_by = actor_id
                reminded_codes.append(sample.sample_code)
                session.add(
                    ProdSampleLoanLog(
                        sample_id=sample.id,
                        action_type="REMIND",
                        borrower_user_id=sample.current_holder_id or actor_id,
                        loan_purpose="DAILY_PATROL",
                        from_status=sample.sample_status,
                        to_status=sample.sample_status,
                        condition_remark=reason[:512],
                        created_by=actor_id,
                        updated_by=actor_id,
                    )
                )
                continue

            detected_at = sample.abnormal_detected_at.astimezone(SHANGHAI_TZ)
            if (local_now - detected_at) >= escalate_delta and not sample.escalated_to_head:
                # Stage 2: >24h unfollowed -> escalate to Product Dept Head via CHK-NEW2 (idempotent)
                prev_owner = int(sample.current_holder_id or sample.updated_by or sample.created_by or 0)
                sample.escalated_to_head = True
                sample.updated_by = actor_id
                assignee_id = actor_id if actor_id > 0 else prev_owner
                alert_res = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-NEW2",
                    target_entity_type="SAMPLE",
                    target_entity_key=sample.sample_code,
                    error_summary=(
                        f"样衣 {sample.sample_code}({sample.temp_style_name}) "
                        f"超{escalate_after_hours}h未处理闭环自动升级商品主管：{reason}"
                    ),
                    assignee_user_id=assignee_id,
                    ai_evidence_snapshot={
                        "sample_code": sample.sample_code,
                        "sample_status": sample.sample_status,
                        "abnormal_detected_at": detected_at,
                        "reason": reason,
                    },
                    actor_user_id=actor_id,
                    now=local_now,
                )
                escalated_codes.append(sample.sample_code)
                escalated_tickets.append(alert_res.ticket_no)
                session.add(
                    ProdSampleLoanLog(
                        sample_id=sample.id,
                        action_type="REMIND",
                        borrower_user_id=sample.current_holder_id or actor_id,
                        loan_purpose="ESCALATE_CHK_NEW2",
                        from_status=sample.sample_status,
                        to_status=sample.sample_status,
                        condition_remark=f"超{escalate_after_hours}h未跟进升级商品主管({alert_res.ticket_no})",
                        created_by=actor_id,
                        updated_by=actor_id,
                    )
                )

        await session.flush()
        audit_row = await write_audit_log(
            session,
            module_code="M02_SAMPLE",
            action_code="SAMPLE_DAILY_PATROL_EXECUTED",
            entity_type="prod_sample_garment",
            entity_id="DAILY_PATROL",
            before_snapshot={},
            after_snapshot={
                "reminded_count": len(reminded_codes),
                "escalated_count": len(escalated_codes),
                "escalated_sample_codes": escalated_codes,
                "escalated_tickets": escalated_tickets,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            operator_name_role="JOB-002(SYSTEM)" if user_ctx is None else None,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return SampleLoanAndPatrolResponse(
            action="DAILY_PATROL",
            reminded_sample_codes=reminded_codes,
            escalated_sample_codes=escalated_codes,
            escalated_tickets=escalated_tickets,
            audit_log_id=audit_row.id,
        )

    # All other actions target a specific sample_code under row-level FOR UPDATE lock
    if not req.sample_code or not req.sample_code.strip():
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"动作 {req.action} 必须指定 sample_code")

    assert user_ctx is not None
    sample = await _lock_sample_or_404(session, req.sample_code)
    prev_status = sample.sample_status
    before_snapshot = serialize_audit_snapshot(sample)

    # ------------------------------------------------------------------
    # Action 2: BORROW (exclusive IN_LIBRARY check -> 409 / 40905)
    # ------------------------------------------------------------------
    if req.action == "BORROW":
        if sample.sample_status != "IN_LIBRARY":
            holder_map = await _fetch_user_names(
                session, {sample.current_holder_id} if sample.current_holder_id else set()
            )
            holder_name = (
                holder_map.get(sample.current_holder_id, "他人")
                if sample.current_holder_id
                else "非在库态"
            )
            msg = (
                f"该样衣已被 {holder_name} 借出({sample.sample_status})，禁止重复借出"
                if sample.current_holder_id
                else f"该样衣当前状态为 {sample.sample_status}，禁止借出"
            )
            raise BizError(
                ErrorCode.SAMPLE_ALREADY_BORROWED,
                msg,
                data={
                    "sample_code": sample.sample_code,
                    "current_status": sample.sample_status,
                    "current_holder_id": sample.current_holder_id,
                    "current_holder_name": holder_name,
                    "expected_return_at": (
                        to_shanghai_iso(sample.expected_return_at)
                        if sample.expected_return_at
                        else None
                    ),
                },
            )

        if req.version is not None:
            assert_version_match(
                sample,
                req.version,
                entity_type="prod_sample_garment",
                entity_id=sample.sample_code,
            )

        borrower_id = req.borrower_user_id if req.borrower_user_id is not None else user_ctx.user_id
        borrower_row = (
            await session.execute(
                select(SysUser).where(
                    SysUser.id == borrower_id,
                    SysUser.account_status == "ACTIVE",
                    SysUser.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if borrower_row is None:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"借用人不存在或已停用: user_id={borrower_id}",
            )

        if req.expected_return_at is not None:
            exp_return = _now_shanghai(req.expected_return_at)
            if exp_return <= local_now:
                raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "预计归还时间必须晚于当前时间")
        else:
            default_hours = 72 if req.purpose == "SHOOTING" else 48
            exp_return = local_now + timedelta(hours=default_hours)

        target_status = _PURPOSE_TO_STATUS.get(req.purpose, "PENDING_SHOOTING")
        updated = await update_with_version(
            session,
            ProdSampleGarment,
            entity_id=sample.id,
            expected_version=sample.version,
            values={
                "sample_status": target_status,
                "current_holder_id": borrower_id,
                "expected_return_at": exp_return,
                "abnormal_detected_at": None,
                "escalated_to_head": False,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None

        loan_log = ProdSampleLoanLog(
            sample_id=updated.id,
            action_type="BORROW",
            borrower_user_id=borrower_id,
            loan_purpose=req.purpose,
            from_status=prev_status,
            to_status=target_status,
            condition_remark=req.remark.strip()[:512],
            created_by=user_ctx.user_id,
            updated_by=user_ctx.user_id,
        )
        session.add(loan_log)
        await session.flush()

        audit_row = await write_audit_log(
            session,
            module_code="M02_SAMPLE",
            action_code="SAMPLE_BORROWED",
            entity_type="prod_sample_garment",
            entity_id=updated.sample_code,
            before_snapshot=before_snapshot,
            after_snapshot=serialize_audit_snapshot(updated),
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return SampleLoanAndPatrolResponse(
            action="BORROW",
            sample_code=updated.sample_code,
            prev_status=prev_status,
            current_status=updated.sample_status,
            current_holder_id=borrower_id,
            current_holder_name=borrower_row.real_name,
            expected_return_at=to_shanghai_iso(exp_return),
            loan_log_id=loan_log.id,
            new_version=updated.version,
            version=updated.version,
            audit_log_id=audit_row.id,
        )

    # Optimistic lock check for remaining state transitions
    if req.version is not None:
        assert_version_match(
            sample,
            req.version,
            entity_type="prod_sample_garment",
            entity_id=sample.sample_code,
        )

    # ------------------------------------------------------------------
    # Action 3: RETURN_OK (intact return -> IN_LIBRARY)
    # ------------------------------------------------------------------
    if req.action == "RETURN_OK":
        if sample.sample_status in ("IN_LIBRARY", "RETURNED_SUPPLIER"):
            raise BizError(
                ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                f"当前样衣状态为 {sample.sample_status}，无需归还入库",
                http_status=status.HTTP_409_CONFLICT,
            )
        prev_holder = sample.current_holder_id or user_ctx.user_id
        updated = await update_with_version(
            session,
            ProdSampleGarment,
            entity_id=sample.id,
            expected_version=sample.version,
            values={
                "sample_status": "IN_LIBRARY",
                "current_holder_id": None,
                "expected_return_at": None,
                "abnormal_detected_at": None,
                "abnormal_follow_note": None,
                "escalated_to_head": False,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None

        loan_log = ProdSampleLoanLog(
            sample_id=updated.id,
            action_type="RETURN",
            borrower_user_id=prev_holder,
            loan_purpose="RETURN_OK",
            from_status=prev_status,
            to_status="IN_LIBRARY",
            condition_remark=(req.remark.strip() or "归还核验完好入库")[:512],
            created_by=user_ctx.user_id,
            updated_by=user_ctx.user_id,
        )
        session.add(loan_log)
        await session.flush()

        audit_row = await write_audit_log(
            session,
            module_code="M02_SAMPLE",
            action_code="SAMPLE_RETURNED",
            entity_type="prod_sample_garment",
            entity_id=updated.sample_code,
            before_snapshot=before_snapshot,
            after_snapshot=serialize_audit_snapshot(updated),
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return SampleLoanAndPatrolResponse(
            action="RETURN_OK",
            sample_code=updated.sample_code,
            prev_status=prev_status,
            current_status="IN_LIBRARY",
            loan_log_id=loan_log.id,
            new_version=updated.version,
            version=updated.version,
            audit_log_id=audit_row.id,
        )

    # ------------------------------------------------------------------
    # Action 4: REPORT_ABNORMAL (DAMAGED / LOST / MISSING_NOT_FOUND)
    # ------------------------------------------------------------------
    if req.action == "REPORT_ABNORMAL":
        if not req.remark.strip():
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "登记样衣异常时必须填写异常情况说明(remark)")
        target_status = req.abnormal_status
        updated = await update_with_version(
            session,
            ProdSampleGarment,
            entity_id=sample.id,
            expected_version=sample.version,
            values={
                "sample_status": target_status,
                "abnormal_detected_at": local_now,
                "abnormal_follow_note": req.remark.strip()[:512],
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None

        loan_log = ProdSampleLoanLog(
            sample_id=updated.id,
            action_type="REPORT_DAMAGE",
            borrower_user_id=sample.current_holder_id or user_ctx.user_id,
            loan_purpose=target_status,
            from_status=prev_status,
            to_status=target_status,
            condition_remark=req.remark.strip()[:512],
            created_by=user_ctx.user_id,
            updated_by=user_ctx.user_id,
        )
        session.add(loan_log)
        await session.flush()

        audit_row = await write_audit_log(
            session,
            module_code="M02_SAMPLE",
            action_code="SAMPLE_REPORTED_ABNORMAL",
            entity_type="prod_sample_garment",
            entity_id=updated.sample_code,
            before_snapshot=before_snapshot,
            after_snapshot=serialize_audit_snapshot(updated),
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return SampleLoanAndPatrolResponse(
            action="REPORT_ABNORMAL",
            sample_code=updated.sample_code,
            prev_status=prev_status,
            current_status=updated.sample_status,
            loan_log_id=loan_log.id,
            new_version=updated.version,
            version=updated.version,
            audit_log_id=audit_row.id,
        )

    # ------------------------------------------------------------------
    # Action 5: FOLLOW_ABNORMAL (record follow-up progress)
    # ------------------------------------------------------------------
    if req.action == "FOLLOW_ABNORMAL":
        if not req.remark.strip():
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "跟进异常样衣时必须填写跟进说明(remark)")
        updated = await update_with_version(
            session,
            ProdSampleGarment,
            entity_id=sample.id,
            expected_version=sample.version,
            values={
                "abnormal_follow_note": req.remark.strip()[:512],
                "abnormal_detected_at": local_now,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None

        loan_log = ProdSampleLoanLog(
            sample_id=updated.id,
            action_type="FOLLOW",
            borrower_user_id=sample.current_holder_id or user_ctx.user_id,
            loan_purpose="FOLLOW_ABNORMAL",
            from_status=prev_status,
            to_status=updated.sample_status,
            condition_remark=req.remark.strip()[:512],
            created_by=user_ctx.user_id,
            updated_by=user_ctx.user_id,
        )
        session.add(loan_log)
        await session.flush()

        audit_row = await write_audit_log(
            session,
            module_code="M02_SAMPLE",
            action_code="SAMPLE_ABNORMAL_FOLLOWED",
            entity_type="prod_sample_garment",
            entity_id=updated.sample_code,
            before_snapshot=before_snapshot,
            after_snapshot=serialize_audit_snapshot(updated),
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return SampleLoanAndPatrolResponse(
            action="FOLLOW_ABNORMAL",
            sample_code=updated.sample_code,
            prev_status=prev_status,
            current_status=updated.sample_status,
            loan_log_id=loan_log.id,
            new_version=updated.version,
            version=updated.version,
            audit_log_id=audit_row.id,
        )

    # ------------------------------------------------------------------
    # Action 6: RETURN_SUPPLIER (terminal end-of-season supplier return)
    # ------------------------------------------------------------------
    if "product:sample:write" not in user_ctx.perm_codes:
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="prod_sample_garment",
            entity_id=sample.sample_code,
            user_ctx=user_ctx,
            detail={"action": "RETURN_SUPPLIER", "required_perm": "product:sample:write"},
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "仅商品专员/商品主管可执行样衣退厂操作")

    updated = await update_with_version(
        session,
        ProdSampleGarment,
        entity_id=sample.id,
        expected_version=sample.version,
        values={
            "sample_status": "RETURNED_SUPPLIER",
            "current_holder_id": None,
            "expected_return_at": None,
            "abnormal_detected_at": None,
            "escalated_to_head": False,
        },
        updated_by=user_ctx.user_id,
    )
    assert updated is not None

    loan_log = ProdSampleLoanLog(
        sample_id=updated.id,
        action_type="RETURN_SUPPLIER",
        borrower_user_id=user_ctx.user_id,
        loan_purpose="RETURN_SUPPLIER",
        from_status=prev_status,
        to_status="RETURNED_SUPPLIER",
        condition_remark=(req.remark.strip() or "季末退还供应商")[:512],
        created_by=user_ctx.user_id,
        updated_by=user_ctx.user_id,
    )
    session.add(loan_log)
    await session.flush()

    audit_row = await write_audit_log(
        session,
        module_code="M02_SAMPLE",
        action_code="SAMPLE_RETURNED_SUPPLIER",
        entity_type="prod_sample_garment",
        entity_id=updated.sample_code,
        before_snapshot=before_snapshot,
        after_snapshot=serialize_audit_snapshot(updated),
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()
    return SampleLoanAndPatrolResponse(
        action="RETURN_SUPPLIER",
        sample_code=updated.sample_code,
        prev_status=prev_status,
        current_status="RETURNED_SUPPLIER",
        loan_log_id=loan_log.id,
        new_version=updated.version,
        version=updated.version,
        audit_log_id=audit_row.id,
    )
