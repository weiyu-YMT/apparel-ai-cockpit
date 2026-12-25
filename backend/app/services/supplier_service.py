"""Business services for API-013 supplier onboarding completeness & CHK-NEW1 patrol (REQ-016)."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fastapi import status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.desensitize import can_view_cost
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import UserContext
from app.models.supplier import SupSupplierProfile
from app.rules.alert_engine import AlertEngine
from app.schemas.common import PaginatedData, to_shanghai_iso
from app.schemas.supplier import (
    SupplierPatrolAlertItem,
    SupplierProfileItem,
    SupplierSaveAndPatrolRequest,
    SupplierSaveAndPatrolResponse,
)

# 18-char PRC Unified Social Credit Code
CREDIT_CODE_RE = re.compile(r"^[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}$")
SUPPLIER_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{3,31}$")
VALID_PROFILE_STATUSES: frozenset[str] = frozenset(
    {"DRAFT", "INCOMPLETE_WARNING", "ACTIVE", "PAUSED", "ELIMINATED"}
)

_TOTAL_MANDATORY_ITEMS = Decimal("7")
_ONE_HUNDRED = Decimal("100")
_ONE_INT = Decimal("1")


def _today_shanghai(today: date | None = None) -> date:
    if today is not None:
        return today
    return datetime.now(SHANGHAI_TZ).date()


def evaluate_supplier_completeness(
    *,
    credit_code: str | None,
    license_url: list[Any] | None,
    license_expire_date: date | None,
    main_category: str | None,
    weekly_capacity_qty: int,
    standard_lead_days: int,
    settlement_terms_json: dict[str, Any] | None,
    qc_contact_info: str | None,
    today: date | None = None,
) -> tuple[int, list[str], bool]:
    """Evaluate all 7 mandatory supplier onboarding items (RULE-015) using pure Decimal.

    Returns:
        `(completeness_rate: int 0..100, missing_fields: list[str], license_expired: bool)`
    """
    ref_today = _today_shanghai(today)
    missing: list[str] = []
    passed = 0
    license_expired = False

    # 1. Unified Social Credit Code (18-char)
    clean_cc = (credit_code or "").strip().upper()
    if clean_cc and CREDIT_CODE_RE.match(clean_cc):
        passed += 1
    else:
        missing.append("统一社会信用代码(credit_code)")

    # 2. Business license attachment & valid non-expired date
    valid_urls = [u for u in (license_url or []) if isinstance(u, str) and u.strip()]
    if not valid_urls:
        missing.append("营业执照附件(license_url)")
    elif license_expire_date is None:
        missing.append("营业执照有效期(license_expire_date)")
    elif license_expire_date < ref_today:
        license_expired = True
        missing.append(f"营业执照已过期({license_expire_date.isoformat()})")
    else:
        passed += 1

    # 3. Main apparel category
    if main_category and main_category.strip():
        passed += 1
    else:
        missing.append("主营品类(main_category)")

    # 4. Positive weekly capacity
    if weekly_capacity_qty > 0:
        passed += 1
    else:
        missing.append("周标准产能(weekly_capacity_qty)")

    # 5. Standard lead days >= 1
    if standard_lead_days >= 1:
        passed += 1
    else:
        missing.append("标准交期天数(standard_lead_days)")

    # 6. Settlement terms non-empty dict
    if isinstance(settlement_terms_json, dict) and len(settlement_terms_json) > 0:
        passed += 1
    else:
        missing.append("结算方式与条款(settlement_terms_json)")

    # 7. QC contact info
    if qc_contact_info and qc_contact_info.strip():
        passed += 1
    else:
        missing.append("质检联系人与方式(qc_contact_info)")

    rate_dec = (Decimal(passed) / _TOTAL_MANDATORY_ITEMS * _ONE_HUNDRED).quantize(
        _ONE_INT,
        rounding=ROUND_HALF_UP,
    )
    return int(rate_dec), missing, license_expired


def _supplier_to_dto(
    sup: SupSupplierProfile,
    *,
    today: date | None = None,
) -> SupplierProfileItem:
    rate, missing, expired = evaluate_supplier_completeness(
        credit_code=sup.credit_code,
        license_url=sup.license_url,
        license_expire_date=sup.license_expire_date,
        main_category=sup.main_category,
        weekly_capacity_qty=sup.weekly_capacity_qty,
        standard_lead_days=sup.standard_lead_days,
        settlement_terms_json=sup.settlement_terms_json,
        qc_contact_info=sup.qc_contact_info,
        today=today,
    )
    return SupplierProfileItem(
        id=sup.id,
        supplier_code=sup.supplier_code,
        supplier_name=sup.supplier_name,
        supplier_type=sup.supplier_type,
        credit_code=sup.credit_code,
        license_url=[str(u) for u in (sup.license_url or [])],
        license_expire_date=sup.license_expire_date.isoformat() if sup.license_expire_date else None,
        license_expired=expired,
        main_category=sup.main_category,
        weekly_capacity_qty=sup.weekly_capacity_qty,
        standard_lead_days=sup.standard_lead_days,
        settlement_terms_json=dict(sup.settlement_terms_json or {}),
        qc_contact_info=sup.qc_contact_info,
        completeness_rate=rate,
        missing_fields=missing,
        status=sup.profile_status,
        profile_status=sup.profile_status,
        version=sup.version,
        created_at=to_shanghai_iso(sup.created_at),
        updated_at=to_shanghai_iso(sup.updated_at),
    )


async def list_suppliers(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    profile_status: str | None = None,
    supplier_type: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedData[SupplierProfileItem]:
    """Paginated supplier ledger for PAGE-006."""
    stmt = select(SupSupplierProfile).where(SupSupplierProfile.is_deleted.is_(False))
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                SupSupplierProfile.supplier_code.ilike(kw),
                SupSupplierProfile.supplier_name.ilike(kw),
                SupSupplierProfile.credit_code.ilike(kw),
            )
        )
    if profile_status is not None:
        st = profile_status.strip().upper()
        if st not in VALID_PROFILE_STATUSES:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法供应商状态枚举: {profile_status}")
        stmt = stmt.where(SupSupplierProfile.profile_status == st)
    if supplier_type is not None:
        tp = supplier_type.strip().upper()
        if tp not in ("NEW", "EXISTING"):
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法供应商类型枚举: {supplier_type}")
        stmt = stmt.where(SupSupplierProfile.supplier_type == tp)

    total = int((await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        await session.execute(
            stmt.order_by(SupSupplierProfile.updated_at.desc(), SupSupplierProfile.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return PaginatedData[SupplierProfileItem](
        total=total,
        page=page,
        page_size=page_size,
        records=[_supplier_to_dto(r) for r in rows],
    )


async def get_supplier_detail(
    session: AsyncSession,
    supplier_code: str,
) -> SupplierProfileItem:
    """Fetch single supplier detail (RULE-036 strips settlement_terms_json on serialization)."""
    sup = (
        await session.execute(
            select(SupSupplierProfile).where(
                SupSupplierProfile.supplier_code == supplier_code.strip().upper(),
                SupSupplierProfile.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if sup is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"供应商档案不存在: {supplier_code}",
            http_status=status.HTTP_404_NOT_FOUND,
        )
    return _supplier_to_dto(sup)


async def save_or_patrol_suppliers(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: SupplierSaveAndPatrolRequest,
    *,
    client_ip: str = "",
    today: date | None = None,
) -> SupplierSaveAndPatrolResponse:
    """API-013: Save/validate single supplier or run weekly CHK-NEW1 completeness patrol."""
    actor_id = user_ctx.user_id if user_ctx is not None else 0
    ref_today = _today_shanghai(today)

    # ------------------------------------------------------------------
    # Mode 1: SAVE_ONE (create or update supplier with 7-item check)
    # ------------------------------------------------------------------
    if req.mode == "SAVE_ONE":
        sup_code = (req.supplier_code or "").strip().upper()
        sup_name = (req.supplier_name or "").strip()
        if not sup_code or not SUPPLIER_CODE_RE.match(sup_code):
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                "供应商编码(supplier_code)须为4~32位大写字母/数字/连字符",
            )
        if not sup_name:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "供应商全称(supplier_name)不能为空")

        clean_credit_code: str | None = (
            req.credit_code.strip().upper() if req.credit_code and req.credit_code.strip() else None
        )
        if clean_credit_code is not None and not CREDIT_CODE_RE.match(clean_credit_code):
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"统一社会信用代码格式非法({clean_credit_code})，须为18位标准编码",
            )

        existing: SupSupplierProfile | None = None
        if req.supplier_id is not None:
            existing = (
                await session.execute(
                    select(SupSupplierProfile).where(
                        SupSupplierProfile.id == req.supplier_id,
                        SupSupplierProfile.is_deleted.is_(False),
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                raise BizError(
                    ErrorCode.INVALID_PARAM_OR_ENUM,
                    f"待更新的供应商档案不存在: supplier_id={req.supplier_id}",
                    http_status=status.HTTP_404_NOT_FOUND,
                )
        else:
            by_code = (
                await session.execute(
                    select(SupSupplierProfile).where(SupSupplierProfile.supplier_code == sup_code)
                )
            ).scalar_one_or_none()
            if by_code is not None:
                if req.version is None:
                    raise BizError(
                        ErrorCode.DUPLICATE_CREDIT_CODE,
                        f"供应商编码已存在: {sup_code}",
                        data={"duplicate_supplier_code": sup_code},
                    )
                existing = by_code

        # Check unique unified social credit code (409 / 40903)
        if clean_credit_code is not None:
            cc_stmt = select(SupSupplierProfile).where(
                SupSupplierProfile.credit_code == clean_credit_code
            )
            if existing is not None:
                cc_stmt = cc_stmt.where(SupSupplierProfile.id != existing.id)
            dup_cc = (await session.execute(cc_stmt)).scalar_one_or_none()
            if dup_cc is not None:
                raise BizError(
                    ErrorCode.DUPLICATE_CREDIT_CODE,
                    f"统一社会信用代码已存在: {clean_credit_code}",
                    data={"duplicate_credit_code": clean_credit_code},
                )

        allow_cost_edit = can_view_cost(user_ctx) if user_ctx is not None else True
        clean_licenses = [u.strip() for u in req.license_url if u and u.strip()]

        try:
            if existing is None:
                effective_terms = dict(req.settlement_terms_json or {})
                rate, missing, _ = evaluate_supplier_completeness(
                    credit_code=clean_credit_code,
                    license_url=clean_licenses,
                    license_expire_date=req.license_expire_date,
                    main_category=req.main_category,
                    weekly_capacity_qty=req.weekly_capacity_qty,
                    standard_lead_days=req.standard_lead_days,
                    settlement_terms_json=effective_terms,
                    qc_contact_info=req.qc_contact_info,
                    today=ref_today,
                )
                next_status = "ACTIVE" if not missing else "INCOMPLETE_WARNING"

                new_sup = SupSupplierProfile(
                    supplier_code=sup_code,
                    supplier_name=sup_name,
                    supplier_type=req.supplier_type,
                    credit_code=clean_credit_code,
                    license_url=clean_licenses,
                    license_expire_date=req.license_expire_date,
                    main_category=req.main_category.strip(),
                    weekly_capacity_qty=req.weekly_capacity_qty,
                    standard_lead_days=req.standard_lead_days,
                    settlement_terms_json=effective_terms,
                    qc_contact_info=req.qc_contact_info.strip(),
                    completeness_rate=rate,
                    profile_status=next_status,
                    created_by=actor_id,
                    updated_by=actor_id,
                )
                session.add(new_sup)
                await session.flush()

                alert_ticket_no: str | None = None
                if next_status == "INCOMPLETE_WARNING":
                    alert_res = await AlertEngine.trigger_alert(
                        session,
                        rule_code="CHK-NEW1",
                        target_entity_type="SUPPLIER",
                        target_entity_key=new_sup.supplier_code,
                        error_summary=(
                            f"供应商 {new_sup.supplier_name}({new_sup.supplier_code}) 档案资料缺失"
                            f"(完整率{rate}%)：{'、'.join(missing)}"
                        ),
                        assignee_user_id=actor_id,
                        ai_evidence_snapshot={
                            "supplier_code": new_sup.supplier_code,
                            "completeness_rate": rate,
                            "missing_fields": missing,
                        },
                        actor_user_id=actor_id,
                    )
                    alert_ticket_no = alert_res.ticket_no

                audit_row = await write_audit_log(
                    session,
                    module_code="M02_SUPPLIER",
                    action_code="SUPPLIER_CREATED",
                    entity_type="sup_supplier_profile",
                    entity_id=new_sup.supplier_code,
                    before_snapshot={},
                    after_snapshot=serialize_audit_snapshot(new_sup),
                    user_ctx=user_ctx,
                    operator_id=actor_id,
                    client_ip=client_ip,
                    flush=True,
                )
                await session.commit()
                dto = _supplier_to_dto(new_sup, today=ref_today)
                return SupplierSaveAndPatrolResponse(
                    mode="SAVE_ONE",
                    supplier_id=new_sup.id,
                    supplier_code=new_sup.supplier_code,
                    completeness_rate=rate,
                    missing_fields=missing,
                    status=new_sup.profile_status,
                    alert_ticket_no=alert_ticket_no,
                    version=new_sup.version,
                    profile=dto,
                    audit_log_id=audit_row.id,
                )

            # --- UPDATE PATH ---
            if req.version is None:
                raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "编辑供应商档案须传入乐观锁 version")
            assert_version_match(
                existing,
                req.version,
                entity_type="sup_supplier_profile",
                entity_id=existing.supplier_code,
            )

            before_snapshot = serialize_audit_snapshot(existing)
            # RULE-036 write protection: non-cost roles or omitted payload preserve existing commercial terms
            if req.settlement_terms_json is not None and (
                allow_cost_edit or not existing.settlement_terms_json
            ):
                effective_terms = dict(req.settlement_terms_json)
            else:
                effective_terms = dict(existing.settlement_terms_json or {})

            effective_licenses = clean_licenses if clean_licenses else list(existing.license_url or [])
            effective_expire = (
                req.license_expire_date
                if req.license_expire_date is not None
                else existing.license_expire_date
            )
            effective_credit = (
                clean_credit_code if clean_credit_code is not None else existing.credit_code
            )

            rate, missing, _ = evaluate_supplier_completeness(
                credit_code=effective_credit,
                license_url=effective_licenses,
                license_expire_date=effective_expire,
                main_category=req.main_category or existing.main_category,
                weekly_capacity_qty=req.weekly_capacity_qty or existing.weekly_capacity_qty,
                standard_lead_days=req.standard_lead_days,
                settlement_terms_json=effective_terms,
                qc_contact_info=req.qc_contact_info or existing.qc_contact_info,
                today=ref_today,
            )
            if existing.profile_status in ("PAUSED", "ELIMINATED"):
                next_status = existing.profile_status
            else:
                next_status = "ACTIVE" if not missing else "INCOMPLETE_WARNING"

            updated = await update_with_version(
                session,
                SupSupplierProfile,
                entity_id=existing.id,
                expected_version=req.version,
                values={
                    "supplier_name": sup_name,
                    "supplier_type": req.supplier_type,
                    "credit_code": effective_credit,
                    "license_url": effective_licenses,
                    "license_expire_date": effective_expire,
                    "main_category": (req.main_category.strip() or existing.main_category),
                    "weekly_capacity_qty": (
                        req.weekly_capacity_qty
                        if req.weekly_capacity_qty > 0
                        else existing.weekly_capacity_qty
                    ),
                    "standard_lead_days": req.standard_lead_days,
                    "settlement_terms_json": effective_terms,
                    "qc_contact_info": (req.qc_contact_info.strip() or existing.qc_contact_info),
                    "completeness_rate": rate,
                    "profile_status": next_status,
                },
                updated_by=actor_id,
            )
            assert updated is not None

            audit_row = await write_audit_log(
                session,
                module_code="M02_SUPPLIER",
                action_code="SUPPLIER_UPDATED",
                entity_type="sup_supplier_profile",
                entity_id=updated.supplier_code,
                before_snapshot=before_snapshot,
                after_snapshot=serialize_audit_snapshot(updated),
                user_ctx=user_ctx,
                operator_id=actor_id,
                client_ip=client_ip,
                flush=True,
            )
            await session.commit()
            dto = _supplier_to_dto(updated, today=ref_today)
            return SupplierSaveAndPatrolResponse(
                mode="SAVE_ONE",
                supplier_id=updated.id,
                supplier_code=updated.supplier_code,
                completeness_rate=rate,
                missing_fields=missing,
                status=updated.profile_status,
                version=updated.version,
                profile=dto,
                audit_log_id=audit_row.id,
            )
        except IntegrityError as exc:
            await session.rollback()
            raise BizError(
                ErrorCode.DUPLICATE_CREDIT_CODE,
                "供应商编码或统一社会信用代码唯一约束冲突",
            ) from exc

    # ------------------------------------------------------------------
    # Mode 2: WEEKLY_PATROL (TC-015 Monday completeness & expiry patrol)
    # ------------------------------------------------------------------
    patrol_stmt = select(SupSupplierProfile).where(
        SupSupplierProfile.is_deleted.is_(False),
        SupSupplierProfile.profile_status.notin_(("PAUSED", "ELIMINATED")),
    )
    if req.supplier_codes:
        norm_codes = [c.strip().upper() for c in req.supplier_codes if c and c.strip()]
        patrol_stmt = patrol_stmt.where(SupSupplierProfile.supplier_code.in_(norm_codes))

    suppliers = (await session.execute(patrol_stmt.order_by(SupSupplierProfile.id.asc()))).scalars().all()
    warning_items: list[SupplierPatrolAlertItem] = []
    active_cnt = 0

    for sup in suppliers:
        prev_owner = int(sup.updated_by or sup.created_by or 0)
        rate, missing, _ = evaluate_supplier_completeness(
            credit_code=sup.credit_code,
            license_url=sup.license_url,
            license_expire_date=sup.license_expire_date,
            main_category=sup.main_category,
            weekly_capacity_qty=sup.weekly_capacity_qty,
            standard_lead_days=sup.standard_lead_days,
            settlement_terms_json=sup.settlement_terms_json,
            qc_contact_info=sup.qc_contact_info,
            today=ref_today,
        )
        sup.completeness_rate = rate
        if missing:
            sup.profile_status = "INCOMPLETE_WARNING"
            sup.updated_by = actor_id
            assignee_id = actor_id if actor_id > 0 else prev_owner
            alert_res = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-NEW1",
                target_entity_type="SUPPLIER",
                target_entity_key=sup.supplier_code,
                error_summary=(
                    f"周一巡检发现供应商 {sup.supplier_name}({sup.supplier_code}) 资质缺失或过期"
                    f"(完整率{rate}%)：{'、'.join(missing)}"
                ),
                assignee_user_id=assignee_id,
                ai_evidence_snapshot={
                    "supplier_code": sup.supplier_code,
                    "completeness_rate": rate,
                    "missing_fields": missing,
                },
                actor_user_id=actor_id,
            )
            warning_items.append(
                SupplierPatrolAlertItem(
                    supplier_id=sup.id,
                    supplier_code=sup.supplier_code,
                    supplier_name=sup.supplier_name,
                    completeness_rate=rate,
                    missing_fields=missing,
                    status=sup.profile_status,
                    alert_ticket_no=alert_res.ticket_no,
                )
            )
        else:
            sup.profile_status = "ACTIVE"
            active_cnt += 1

    await session.flush()
    audit_row = await write_audit_log(
        session,
        module_code="M02_SUPPLIER",
        action_code="SUPPLIER_WEEKLY_PATROL_EXECUTED",
        entity_type="sup_supplier_profile",
        entity_id="WEEKLY_PATROL",
        before_snapshot={},
        after_snapshot={
            "checked_count": len(suppliers),
            "active_count": active_cnt,
            "warning_count": len(warning_items),
            "warning_supplier_codes": [w.supplier_code for w in warning_items],
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        operator_name_role="JOB-WEEKLY-SUPPLIER(SYSTEM)" if user_ctx is None else None,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return SupplierSaveAndPatrolResponse(
        mode="WEEKLY_PATROL",
        checked_count=len(suppliers),
        active_count=active_cnt,
        warning_items=warning_items,
        audit_log_id=audit_row.id,
    )
