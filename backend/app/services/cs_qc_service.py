"""Business service for DEV-029: API-032 Mode B (REQ-014 Q&A, REQ-056 Scripts, REQ-057 CHK-036 Dual-Loop).

Enforces:
- Redline #1 / RULE-036: 100% buyer PII masking (`pii_masking.py`) BEFORE DB storage or AI calls;
  zero procurement cost / settlement / deduction fields in any DTO or Redis payload.
- TC-013 / REQ-014: Product-CS collaborative Q&A with 10s AI draft breaker, hard forbidden-word
  interception (`绝对不缩水` -> `422 / 40001`), and instant `cs:spu_card:{spu_code}` cache eviction.
- TC-029 / REQ-056: Weekly complaint PII masking + 10s AI 3-part polish -> `DRAFT` invisible to
  frontline `GET_SPU_CARD` until CS Head / GM approves (`APPROVED`), anti-self-review `403 / 40303`,
  and cache eviction on approval.
- TC-029 / REQ-057 / CHK-036: 《次品表》 import (JSON & `.xlsx` `42223`/`42202`), dynamic `CHK-036`
  thresholds, Warehouse QC sign-off (`SIGN_WAREHOUSE_WARN`), iron `422 / 42207` dual-loop close gate
  verified against real PG16 state, and pure-Decimal MoM monthly defect-rate comparison.
"""

from __future__ import annotations

import io
import json
import logging
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from openpyxl import Workbook
from redis.asyncio import Redis
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.cs_script_advisor import (
    LlmCsCallable,
    generate_product_qa_draft,
    polish_complaint_three_part_script,
)
from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.pii_masking import mask_pii_text
from app.core.redis_client import get_redis
from app.core.security import UserContext, assert_not_self_review, record_security_audit
from app.models.customer_service import CsScriptAndQcReview
from app.models.governance import GovAlertTicket, SysUser
from app.models.product import ProdSpuMaster
from app.rules.alert_engine import AlertEngine
from app.rules.cs_qc_engine import (
    compute_monthly_comparison_summary,
    evaluate_defect_record,
    parse_chk036_params,
    prev_year_month,
    scan_forbidden_promise_words,
)
from app.rules.rule_loader import RuleLoader
from app.schemas.common import PaginatedData, to_shanghai_iso
from app.schemas.cs import (
    CsAssistantActionRequest,
    CsAssistantResponse,
    CsComplaintExcelImportResponse,
    CsDefectApprovalStatus,
    CsDefectImportResponse,
    CsDefectReviewItem,
    CsDefectReviewListResponse,
    CsDefectReviewSummary,
    CsDefectRowInput,
    CsMonthlyQualityComparisonResponse,
    CsMonthlyQualityItem,
    CsMonthlyQualitySummary,
    CsQaDisplayStage,
    CsQaScriptItem,
    CsWarehouseSignStatus,
)
from app.schemas.ops_insight_progress import PiiRedactionSummary
from app.schemas.product import ExcelRowError
from app.services.cs_service import (
    _extract_wash_and_selling,
    _format_fabric_composition_summary,
    _sanitize_cs_json,
    invalidate_cs_spu_card_cache,
)
from app.services.inventory_service import _read_tabular_rows

logger = logging.getLogger(__name__)

_COMPLAINT_EXCEL_ALIASES: dict[str, str] = {
    "spu_code": "spu_code",
    "货号": "spu_code",
    "spu货号": "spu_code",
    "issue_theme_tag": "issue_theme_tag",
    "客诉主题": "issue_theme_tag",
    "问题标签": "issue_theme_tag",
    "主题": "issue_theme_tag",
    "raw_complaint_text": "raw_complaint_text",
    "客诉原文": "raw_complaint_text",
    "客诉记录": "raw_complaint_text",
    "沟通记录": "raw_complaint_text",
}

_DEFECT_EXCEL_ALIASES: dict[str, str] = {
    "spu_code": "spu_code",
    "货号": "spu_code",
    "spu货号": "spu_code",
    "sku_code": "sku_code",
    "sku编码": "sku_code",
    "issue_theme_tag": "issue_theme_tag",
    "次品缺陷类别": "issue_theme_tag",
    "缺陷类别": "issue_theme_tag",
    "次品原因": "issue_theme_tag",
    "defect_qty": "defect_qty",
    "次品数": "defect_qty",
    "次品件数": "defect_qty",
    "shipped_qty": "shipped_qty",
    "发货数": "shipped_qty",
    "出货总件数": "shipped_qty",
    "prev_month_defect_rate": "prev_month_defect_rate",
    "上月次品率": "prev_month_defect_rate",
    "is_major_defect": "is_major_defect",
    "重大缺陷": "is_major_defect",
    "supplier_batch_hint": "supplier_batch_hint",
    "关联批次": "supplier_batch_hint",
    "采购批次": "supplier_batch_hint",
}


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _current_year_month(dt: datetime) -> str:
    return dt.strftime("%Y-%m")


def _parse_draft_meta(raw: str | None) -> dict[str, Any]:
    if not raw or not raw.strip():
        return {}
    stripped = raw.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {"full_draft": stripped}


def _dump_draft_meta(meta: dict[str, Any]) -> str:
    return json.dumps(meta, ensure_ascii=False, separators=(",", ":"))


async def _invalidate_spu_or_all_cs_cache(
    spu_code: str | None,
    *,
    redis_client: Redis | None = None,
) -> None:
    if spu_code and spu_code.strip():
        await invalidate_cs_spu_card_cache(spu_code, redis_client=redis_client)
        return
    try:
        client = redis_client if redis_client is not None else get_redis()
        keys = [k async for k in client.scan_iter(match="cs:spu_card:*")]
        if keys:
            await client.delete(*keys)
    except Exception as exc:
        logger.warning("Broadcast CS SPU card cache eviction skipped: %s", exc)


async def _load_user_names(session: AsyncSession, user_ids: set[int]) -> dict[int, str]:
    valid_ids = [uid for uid in user_ids if uid > 0]
    if not valid_ids:
        return {}
    rows = (
        await session.execute(select(SysUser.id, SysUser.real_name).where(SysUser.id.in_(valid_ids)))
    ).all()
    return {int(r[0]): str(r[1]) for r in rows}


def _to_qa_script_dto(
    row: CsScriptAndQcReview,
    *,
    spu_name: str | None,
    creator_name: str,
) -> CsQaScriptItem:
    meta = _parse_draft_meta(row.ai_draft_text)
    full_draft = str(meta.get("full_draft") or "")
    entry_t: str = "PRODUCT_QA" if row.entry_type == "PRODUCT_QA" else "CS_SCRIPT"
    app_st: str = (
        row.approval_status
        if row.approval_status in ("DRAFT", "APPROVED", "REJECTED")
        else "DRAFT"
    )
    if app_st == "APPROVED":
        stage: CsQaDisplayStage = "APPROVED"
    elif app_st == "REJECTED":
        stage = "REJECTED"
    elif entry_t == "PRODUCT_QA" and not full_draft:
        stage = "PENDING_ANSWER"
    else:
        stage = "PENDING_APPROVAL"

    pii_raw = meta.get("pii_redaction_summary")
    pii_sum = (
        PiiRedactionSummary.model_validate(pii_raw)
        if isinstance(pii_raw, dict)
        else PiiRedactionSummary()
    )
    text_to_scan = row.approved_standard_text or full_draft
    warnings = list(scan_forbidden_promise_words(text_to_scan))

    return CsQaScriptItem(
        id=row.id,
        entry_code=row.entry_code,
        entry_type=cast(Any, entry_t),
        spu_code=row.spu_code,
        spu_name=spu_name,
        issue_theme_tag=row.issue_theme_tag,
        question_text=str(meta.get("question_text") or ""),
        masked_complaint_excerpt=str(meta.get("masked_complaint_excerpt") or ""),
        ai_draft_text=full_draft,
        empathy_part=str(meta.get("empathy_part") or ""),
        explanation_part=str(meta.get("explanation_part") or ""),
        solution_part=str(meta.get("solution_part") or ""),
        approved_standard_text=row.approved_standard_text,
        compliance_warnings=warnings,
        pii_redaction_summary=pii_sum,
        approval_status=cast(Any, app_st),
        display_stage=stage,
        frontline_visible=(app_st == "APPROVED" and bool((row.approved_standard_text or "").strip())),
        reject_reason=str(meta.get("reject_reason") or ""),
        degraded_to_manual=bool(meta.get("degraded_to_manual", False)),
        created_by=row.created_by,
        created_by_name=creator_name,
        version=row.version,
        updated_at=to_shanghai_iso(row.updated_at),
    )


async def _build_defect_review_dto(
    session: AsyncSession,
    row: CsScriptAndQcReview,
    *,
    spu_name: str,
    script_map: dict[int, tuple[str, bool]] | None = None,
) -> CsDefectReviewItem:
    meta = _parse_draft_meta(row.ai_draft_text)
    linked_id = row.linked_standard_script_id
    linked_code: str | None = None
    linked_approved = False

    if linked_id is not None:
        if script_map is not None and linked_id in script_map:
            linked_code, linked_approved = script_map[linked_id]
        else:
            s_row = (
                await session.execute(
                    select(
                        CsScriptAndQcReview.entry_code,
                        CsScriptAndQcReview.approval_status,
                        CsScriptAndQcReview.approved_standard_text,
                    ).where(
                        CsScriptAndQcReview.id == linked_id,
                        CsScriptAndQcReview.entry_type.in_(("PRODUCT_QA", "CS_SCRIPT")),
                        CsScriptAndQcReview.is_deleted.is_(False),
                    )
                )
            ).one_or_none()
            if s_row is not None:
                linked_code = str(s_row[0])
                linked_approved = (
                    str(s_row[1]) == "APPROVED" and bool(str(s_row[2] or "").strip())
                )

    wh_status: CsWarehouseSignStatus = (
        cast(CsWarehouseSignStatus, row.warehouse_sign_status)
        if row.warehouse_sign_status in ("NOT_REQUIRED", "UNSIGNED", "SIGNED_EXECUTING")
        else "UNSIGNED"
    )
    app_st: CsDefectApprovalStatus = (
        cast(CsDefectApprovalStatus, row.approval_status)
        if row.approval_status in ("DRAFT", "DUAL_LOOP_OPEN", "DUAL_LOOP_CLOSED")
        else "DRAFT"
    )
    missing: list[str] = []
    if not linked_approved:
        missing.append("缺少已审核生效(APPROVED)的标准应答话术")
    if wh_status != "SIGNED_EXECUTING":
        missing.append("后道仓管尚未签收执行品控预警单(SIGNED_EXECUTING)")

    curr_rate = row.curr_defect_rate_pct if row.curr_defect_rate_pct is not None else Decimal("0.00")
    prev_rate = row.prev_defect_rate_pct
    delta_str = str((curr_rate - prev_rate).quantize(Decimal("0.01"))) if prev_rate is not None else None

    return CsDefectReviewItem(
        id=row.id,
        entry_code=row.entry_code,
        spu_code=row.spu_code or "",
        spu_name=spu_name,
        review_month=row.review_month or "",
        issue_theme_tag=row.issue_theme_tag,
        defect_qty=row.defect_qty,
        shipped_qty=int(meta.get("shipped_qty", 0)),
        curr_defect_rate_pct=str(curr_rate.quantize(Decimal("0.01"))),
        prev_defect_rate_pct=str(prev_rate.quantize(Decimal("0.01"))) if prev_rate is not None else None,
        delta_pp=delta_str,
        is_high_freq=bool(meta.get("is_high_freq", app_st != "DRAFT")),
        is_major_defect=bool(meta.get("is_major_defect", False)),
        is_repeated_prev_month=bool(meta.get("is_repeated_prev_month", prev_rate is not None)),
        linked_standard_script_id=linked_id,
        linked_script_code=linked_code,
        linked_script_approved=linked_approved,
        warehouse_warn_no=row.warehouse_warn_no,
        warehouse_sign_status=wh_status,
        warehouse_signed_by_name=(
            str(meta["warehouse_signed_by_name"]) if meta.get("warehouse_signed_by_name") else None
        ),
        warehouse_signed_at=(
            str(meta["warehouse_signed_at"]) if meta.get("warehouse_signed_at") else None
        ),
        rework_plan=str(meta.get("rework_plan") or ""),
        chk036_ticket_no=str(meta["chk036_ticket_no"]) if meta.get("chk036_ticket_no") else None,
        cc_procurement_notified=bool(meta.get("cc_procurement_notified", False)),
        approval_status=app_st,
        dual_loop_ready=(len(missing) == 0),
        missing_conditions=missing,
        version=row.version,
        updated_at=to_shanghai_iso(row.updated_at),
    )


async def _find_matching_approved_script(
    session: AsyncSession,
    *,
    spu_code: str,
    issue_theme_tag: str,
) -> CsScriptAndQcReview | None:
    rows = (
        await session.execute(
            select(CsScriptAndQcReview)
            .where(
                CsScriptAndQcReview.is_deleted.is_(False),
                CsScriptAndQcReview.entry_type.in_(("PRODUCT_QA", "CS_SCRIPT")),
                CsScriptAndQcReview.approval_status == "APPROVED",
                CsScriptAndQcReview.approved_standard_text.is_not(None),
                func.btrim(CsScriptAndQcReview.approved_standard_text) != "",
                CsScriptAndQcReview.spu_code == spu_code,
            )
            .order_by(CsScriptAndQcReview.updated_at.desc())
        )
    ).scalars().all()
    norm_theme = issue_theme_tag.strip()
    for r in rows:
        if norm_theme and (norm_theme in r.issue_theme_tag or r.issue_theme_tag in norm_theme):
            return r
    return None


# =====================================================================
# REQ-014: Product-CS Collaborative Q&A (`QA_ASK` / `QA_DRAFT` / `QA_PUBLISH`)
# =====================================================================


async def execute_cs_mode_b_action(
    session: AsyncSession,
    user_ctx: UserContext,
    req: CsAssistantActionRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
    llm_callable: LlmCsCallable | None = None,
) -> CsAssistantResponse:
    """Dispatcher for all API-032 Mode B actions (REQ-014, REQ-056, REQ-057)."""
    current = _to_shanghai(now)
    actor_id = user_ctx.user_id

    # ------------------------------------------------------------------
    # 1. QA_ASK: Frontline CS / Product opens collaborative Q&A question
    # ------------------------------------------------------------------
    if req.action == "QA_ASK":
        if not req.spu_code or not req.spu_code.strip():
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "QA_ASK 必须指定款号(spu_code)")
        q_raw = (req.question_text or "").strip()
        if len(q_raw) < 2:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "协同提问内容(question_text)不能为空")

        norm_spu = req.spu_code.strip().upper()
        spu = (
            await session.execute(
                select(ProdSpuMaster).where(
                    ProdSpuMaster.spu_code == norm_spu,
                    ProdSpuMaster.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if spu is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"款号不存在: {norm_spu}", http_status=404)

        pii_res = mask_pii_text(q_raw)
        theme = (req.issue_theme_tag or "商品专业答疑").strip()[:64]
        entry_code = f"QA-{current.strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"[:32]
        pii_summary = PiiRedactionSummary(
            masked_phone_cnt=pii_res.masked_phone_cnt,
            masked_id_cnt=pii_res.masked_id_cnt,
            masked_address_cnt=pii_res.masked_address_cnt,
            masked_wechat_cnt=pii_res.masked_wechat_cnt,
            masked_nick_cnt=0,
        )
        meta = {
            "question_text": pii_res.masked_text,
            "full_draft": "",
            "pii_redaction_summary": pii_summary.model_dump(),
            "degraded_to_manual": False,
        }
        row = CsScriptAndQcReview(
            entry_code=entry_code,
            entry_type="PRODUCT_QA",
            spu_id=spu.id,
            spu_code=spu.spu_code,
            issue_theme_tag=theme,
            ai_draft_text=_dump_draft_meta(meta),
            approved_standard_text=None,
            warehouse_sign_status="NOT_REQUIRED",
            approval_status="DRAFT",
            created_by=actor_id,
            updated_by=actor_id,
        )
        session.add(row)
        await session.flush()
        audit_row = await write_audit_log(
            session,
            module_code="M06_CS_QA",
            action_code="CS_QA_ASKED",
            entity_type="cs_script_and_qc_review",
            entity_id=row.entry_code,
            before_snapshot={},
            after_snapshot={
                "entry_id": row.id,
                "spu_code": spu.spu_code,
                "issue_theme_tag": theme,
                "question_text": pii_res.masked_text,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        dto = _to_qa_script_dto(row, spu_name=spu.spu_name, creator_name=user_ctx.real_name)
        return CsAssistantResponse(
            action="QA_ASK",
            qa_item=dto,
            pii_redaction_summary=pii_summary,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # 2. QA_DRAFT: Product Specialist generates AI compliant answer draft (10s breaker)
    # ------------------------------------------------------------------
    if req.action == "QA_DRAFT":
        row_existing: CsScriptAndQcReview | None = None
        if req.entry_id is not None:
            row_existing = (
                await session.execute(
                    select(CsScriptAndQcReview).where(
                        CsScriptAndQcReview.id == req.entry_id,
                        CsScriptAndQcReview.entry_type == "PRODUCT_QA",
                        CsScriptAndQcReview.is_deleted.is_(False),
                    )
                )
            ).scalar_one_or_none()
            if row_existing is None:
                raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "协同问答记录不存在", http_status=404)
            target_spu_code = row_existing.spu_code or (req.spu_code or "").strip().upper()
            meta_prev = _parse_draft_meta(row_existing.ai_draft_text)
            q_text = mask_pii_text(
                (req.question_text or "").strip() or str(meta_prev.get("question_text") or "")
            ).masked_text
            theme = (req.issue_theme_tag or row_existing.issue_theme_tag).strip()[:64]
        else:
            if not req.spu_code or not req.spu_code.strip():
                raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "QA_DRAFT 必须指定 entry_id 或 spu_code")
            target_spu_code = req.spu_code.strip().upper()
            q_text = mask_pii_text((req.question_text or "请说明该款成分与洗护要点").strip()).masked_text
            theme = (req.issue_theme_tag or "洗护与面料说明").strip()[:64]
            meta_prev = {}

        spu = (
            await session.execute(
                select(ProdSpuMaster).where(
                    ProdSpuMaster.spu_code == target_spu_code,
                    ProdSpuMaster.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if spu is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"款号不存在: {target_spu_code}", http_status=404)

        public_comp = _sanitize_cs_json(list(spu.fabric_composition_json or []))
        public_care = _sanitize_cs_json(dict(spu.care_and_selling_json or {}))
        fabric_summary = _format_fabric_composition_summary(
            public_comp if isinstance(public_comp, list) else []
        )
        wash_care, _pts, _missing = _extract_wash_and_selling(
            public_care if isinstance(public_care, dict) else {}
        )

        draft_text, degraded = await generate_product_qa_draft(
            spu_code=spu.spu_code,
            spu_name=spu.spu_name,
            issue_theme_tag=theme,
            question_text=q_text,
            fabric_summary=fabric_summary,
            exec_standard=spu.exec_standard,
            safety_category=spu.safety_category,
            wash_care=wash_care,
            llm_callable=llm_callable,
        )
        new_meta = {
            **meta_prev,
            "question_text": q_text,
            "full_draft": draft_text,
            "degraded_to_manual": degraded,
        }

        if row_existing is None:
            entry_code = f"QA-{current.strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"[:32]
            row = CsScriptAndQcReview(
                entry_code=entry_code,
                entry_type="PRODUCT_QA",
                spu_id=spu.id,
                spu_code=spu.spu_code,
                issue_theme_tag=theme,
                ai_draft_text=_dump_draft_meta(new_meta),
                approved_standard_text=None,
                warehouse_sign_status="NOT_REQUIRED",
                approval_status="DRAFT",
                created_by=actor_id,
                updated_by=actor_id,
            )
            session.add(row)
            await session.flush()
        else:
            if req.version is not None:
                assert_version_match(
                    row_existing,
                    req.version,
                    entity_type="cs_script_and_qc_review",
                    entity_id=row_existing.entry_code,
                )
            updated = await update_with_version(
                session,
                CsScriptAndQcReview,
                entity_id=row_existing.id,
                expected_version=req.version if req.version is not None else row_existing.version,
                values={
                    "issue_theme_tag": theme,
                    "ai_draft_text": _dump_draft_meta(new_meta),
                },
                updated_by=actor_id,
            )
            assert updated is not None
            row = updated

        audit_row = await write_audit_log(
            session,
            module_code="M06_CS_QA",
            action_code="CS_QA_AI_DRAFTED",
            entity_type="cs_script_and_qc_review",
            entity_id=row.entry_code,
            before_snapshot={},
            after_snapshot={
                "entry_id": row.id,
                "spu_code": spu.spu_code,
                "degraded_to_manual": degraded,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        name_map = await _load_user_names(session, {row.created_by})
        dto = _to_qa_script_dto(
            row,
            spu_name=spu.spu_name,
            creator_name=name_map.get(row.created_by, user_ctx.real_name),
        )
        return CsAssistantResponse(
            action="QA_DRAFT",
            qa_item=dto,
            degraded_to_manual=degraded,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # 3. QA_PUBLISH: Product Specialist publishes Q&A into APPROVED frontline KB (TC-013)
    # ------------------------------------------------------------------
    if req.action == "QA_PUBLISH":
        if req.entry_id is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "QA_PUBLISH 必须提供 entry_id")
        row_qa = (
            await session.execute(
                select(CsScriptAndQcReview).where(
                    CsScriptAndQcReview.id == req.entry_id,
                    CsScriptAndQcReview.entry_type == "PRODUCT_QA",
                    CsScriptAndQcReview.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if row_qa is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "协同问答记录不存在", http_status=404)

        expected_ver = req.version if req.version is not None else row_qa.version
        assert_version_match(
            row_qa,
            expected_ver,
            entity_type="cs_script_and_qc_review",
            entity_id=row_qa.entry_code,
        )
        meta_cur = _parse_draft_meta(row_qa.ai_draft_text)
        final_raw = (req.approved_standard_text or "").strip() or str(meta_cur.get("full_draft") or "").strip()
        if len(final_raw) < 4:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "标准答复内容不能为空且至少 4 个字")

        # TC-013 / REQ-014 hard block on forbidden absolute promise words (e.g. 绝对不缩水)
        forbidden_hits = scan_forbidden_promise_words(final_raw)
        if forbidden_hits:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"答复草稿包含极限/绝对化承诺词({', '.join(forbidden_hits)})，请修改合规表述后再同步知识库",
                data={"forbidden_hits": list(forbidden_hits)},
            )

        masked_final = mask_pii_text(final_raw).masked_text
        before_snap = serialize_audit_snapshot(row_qa)
        updated = await update_with_version(
            session,
            CsScriptAndQcReview,
            entity_id=row_qa.id,
            expected_version=expected_ver,
            values={
                "approved_standard_text": masked_final,
                "approval_status": "APPROVED",
            },
            updated_by=actor_id,
        )
        assert updated is not None

        audit_row = await write_audit_log(
            session,
            module_code="M06_CS_QA",
            action_code="CS_QA_PUBLISHED",
            entity_type="cs_script_and_qc_review",
            entity_id=updated.entry_code,
            before_snapshot=before_snap,
            after_snapshot={
                "entry_id": updated.id,
                "spu_code": updated.spu_code,
                "approval_status": "APPROVED",
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        await _invalidate_spu_or_all_cs_cache(updated.spu_code)

        spu_name: str | None = None
        if updated.spu_code:
            spu_name = (
                await session.execute(
                    select(ProdSpuMaster.spu_name).where(ProdSpuMaster.spu_code == updated.spu_code)
                )
            ).scalar_one_or_none()
        name_map = await _load_user_names(session, {updated.created_by})
        dto = _to_qa_script_dto(
            updated,
            spu_name=spu_name,
            creator_name=name_map.get(updated.created_by, user_ctx.real_name),
        )
        return CsAssistantResponse(
            action="QA_PUBLISH",
            qa_item=dto,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # 4. COMPLAINT_POLISH: Pre-persistence PII mask + 10s AI 3-part polish -> DRAFT (REQ-056)
    # ------------------------------------------------------------------
    if req.action == "COMPLAINT_POLISH":
        raw_complaint = (req.raw_complaint_text or "").strip()
        if len(raw_complaint) < 4:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "客诉记录正文(raw_complaint_text)不能为空")

        spu_obj: ProdSpuMaster | None = None
        norm_spu_opt: str | None = None
        if req.spu_code and req.spu_code.strip():
            norm_spu_opt = req.spu_code.strip().upper()
            spu_obj = (
                await session.execute(
                    select(ProdSpuMaster).where(
                        ProdSpuMaster.spu_code == norm_spu_opt,
                        ProdSpuMaster.is_deleted.is_(False),
                    )
                )
            ).scalar_one_or_none()
            if spu_obj is None:
                raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"款号不存在: {norm_spu_opt}", http_status=404)

        # MANDATORY PRE-PERSISTENCE PII MASKING (Redline #1 / RULE-036)
        pii_res = mask_pii_text(raw_complaint)
        pii_summary = PiiRedactionSummary(
            masked_phone_cnt=pii_res.masked_phone_cnt,
            masked_id_cnt=pii_res.masked_id_cnt,
            masked_address_cnt=pii_res.masked_address_cnt,
            masked_wechat_cnt=pii_res.masked_wechat_cnt,
            masked_nick_cnt=0,
        )
        theme = (req.issue_theme_tag or "客诉安抚与售后方案").strip()[:64]
        three_part, degraded = await polish_complaint_three_part_script(
            spu_code=norm_spu_opt,
            issue_theme_tag=theme,
            masked_complaint_text=pii_res.masked_text,
            llm_callable=llm_callable,
        )

        entry_code = f"SCR-{current.strftime('%y%m%d')}-{uuid.uuid4().hex[:6].upper()}"[:32]
        meta = {
            "masked_complaint_excerpt": pii_res.masked_text[:400],
            "empathy_part": three_part.empathy_part,
            "explanation_part": three_part.explanation_part,
            "solution_part": three_part.solution_part,
            "full_draft": three_part.full_draft,
            "pii_redaction_summary": pii_summary.model_dump(),
            "degraded_to_manual": degraded,
            "reject_reason": "",
        }
        row_sc = CsScriptAndQcReview(
            entry_code=entry_code,
            entry_type="CS_SCRIPT",
            spu_id=spu_obj.id if spu_obj is not None else None,
            spu_code=spu_obj.spu_code if spu_obj is not None else None,
            issue_theme_tag=theme,
            ai_draft_text=_dump_draft_meta(meta),
            approved_standard_text=None,  # Strictly invisible to frontline GET_SPU_CARD!
            warehouse_sign_status="NOT_REQUIRED",
            approval_status="DRAFT",
            created_by=actor_id,
            updated_by=actor_id,
        )
        session.add(row_sc)
        await session.flush()

        audit_row = await write_audit_log(
            session,
            module_code="M06_CS_SCRIPT",
            action_code="CS_COMPLAINT_POLISHED_DRAFT",
            entity_type="cs_script_and_qc_review",
            entity_id=row_sc.entry_code,
            before_snapshot={},
            after_snapshot={
                "entry_id": row_sc.id,
                "spu_code": row_sc.spu_code,
                "issue_theme_tag": theme,
                "approval_status": "DRAFT",
                "pii_redaction_summary": pii_summary.model_dump(),
                "degraded_to_manual": degraded,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        dto = _to_qa_script_dto(
            row_sc,
            spu_name=spu_obj.spu_name if spu_obj is not None else None,
            creator_name=user_ctx.real_name,
        )
        return CsAssistantResponse(
            action="COMPLAINT_POLISH",
            script_item=dto,
            pii_redaction_summary=pii_summary,
            degraded_to_manual=degraded,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # 5. SCRIPT_AUDIT: CS Head / GM approves or rejects script (40303 anti-self-review + 40901)
    # ------------------------------------------------------------------
    if req.action == "SCRIPT_AUDIT":
        if req.entry_id is None or req.decision not in ("APPROVE", "REJECT"):
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                "SCRIPT_AUDIT 必须提供 entry_id 与 decision(APPROVE/REJECT)",
            )

        audit_target = (
            await session.execute(
                select(CsScriptAndQcReview).where(
                    CsScriptAndQcReview.id == req.entry_id,
                    CsScriptAndQcReview.entry_type.in_(("CS_SCRIPT", "PRODUCT_QA")),
                    CsScriptAndQcReview.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if audit_target is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "话术记录不存在", http_status=404)

        # Anti-self-review (SoD -> 403 / 40303)
        if audit_target.created_by == actor_id:
            await record_security_audit(
                session,
                action_code="SOD_SELF_REVIEW_BLOCKED",
                entity_type="cs_script_and_qc_review",
                entity_id=audit_target.entry_code,
                user_ctx=user_ctx,
                detail={
                    "action": "SCRIPT_AUDIT",
                    "decision": req.decision,
                    "error_code": int(ErrorCode.SOD_SELF_REVIEW_FORBIDDEN),
                },
                client_ip=client_ip,
            )
            assert_not_self_review(
                audit_target.created_by,
                user_ctx,
                message="职责分离限制：话术起草人本人不可自审自发",
            )

        expected_ver = req.version if req.version is not None else audit_target.version
        assert_version_match(
            audit_target,
            expected_ver,
            entity_type="cs_script_and_qc_review",
            entity_id=audit_target.entry_code,
        )

        meta_cur = _parse_draft_meta(audit_target.ai_draft_text)
        before_snap = serialize_audit_snapshot(audit_target)

        if req.decision == "REJECT":
            reason_clean = (req.reject_reason or "").strip()
            if len(reason_clean) < 2:
                raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "驳回话术时须填写明确修改意见(reject_reason)")
            meta_cur["reject_reason"] = reason_clean
            updated = await update_with_version(
                session,
                CsScriptAndQcReview,
                entity_id=audit_target.id,
                expected_version=expected_ver,
                values={
                    "approval_status": "REJECTED",
                    "approved_standard_text": None,
                    "ai_draft_text": _dump_draft_meta(meta_cur),
                },
                updated_by=actor_id,
            )
        else:
            final_text = (req.approved_standard_text or "").strip() or str(meta_cur.get("full_draft") or "").strip()
            if len(final_text) < 4:
                raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "核准发布的标准话术正文不能为空")
            forbidden_hits = scan_forbidden_promise_words(final_text)
            if forbidden_hits:
                raise BizError(
                    ErrorCode.INVALID_PARAM_OR_ENUM,
                    f"标准话术包含禁用极限承诺词({', '.join(forbidden_hits)})，请修正后再核准上线",
                    data={"forbidden_hits": list(forbidden_hits)},
                )
            masked_text = mask_pii_text(final_text).masked_text
            meta_cur["reject_reason"] = ""
            updated = await update_with_version(
                session,
                CsScriptAndQcReview,
                entity_id=audit_target.id,
                expected_version=expected_ver,
                values={
                    "approval_status": "APPROVED",
                    "approved_standard_text": masked_text,
                    "ai_draft_text": _dump_draft_meta(meta_cur),
                },
                updated_by=actor_id,
            )

        assert updated is not None
        audit_row = await write_audit_log(
            session,
            module_code="M06_CS_SCRIPT",
            action_code=f"CS_SCRIPT_AUDIT_{req.decision}",
            entity_type="cs_script_and_qc_review",
            entity_id=updated.entry_code,
            before_snapshot=before_snap,
            after_snapshot={
                "entry_id": updated.id,
                "spu_code": updated.spu_code,
                "approval_status": updated.approval_status,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        # Evict CS SPU card hot cache whenever an approved script goes live or gets pulled
        await _invalidate_spu_or_all_cs_cache(updated.spu_code)

        spu_name = None
        if updated.spu_code:
            spu_name = (
                await session.execute(
                    select(ProdSpuMaster.spu_name).where(ProdSpuMaster.spu_code == updated.spu_code)
                )
            ).scalar_one_or_none()
        name_map = await _load_user_names(session, {updated.created_by})
        dto = _to_qa_script_dto(
            updated,
            spu_name=spu_name,
            creator_name=name_map.get(updated.created_by, ""),
        )
        return CsAssistantResponse(
            action="SCRIPT_AUDIT",
            script_item=dto,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # 6. IMPORT_DEFECT_TABLE: High-freq defect detection + CHK-036 dual-loop trigger (REQ-057)
    # ------------------------------------------------------------------
    if req.action == "IMPORT_DEFECT_TABLE":
        imp_res = await import_defect_rows(
            session,
            user_ctx,
            defect_rows=req.defect_rows,
            review_month=req.review_month,
            client_ip=client_ip,
            now=current,
        )
        return CsAssistantResponse(
            action="IMPORT_DEFECT_TABLE",
            defect_import_result=imp_res,
            chk036_tickets=imp_res.chk036_tickets,
            audit_log_id=imp_res.audit_log_id,
            operated_at=imp_res.operated_at,
        )

    # ------------------------------------------------------------------
    # 7. SIGN_WAREHOUSE_WARN: Warehouse QC signs receipt & rework plan (TC-029)
    # ------------------------------------------------------------------
    if req.action == "SIGN_WAREHOUSE_WARN":
        if req.entry_id is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "SIGN_WAREHOUSE_WARN 必须提供 entry_id")
        plan_clean = (req.rework_plan or "").strip()
        if len(plan_clean) < 4:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "后道仓管签收预警单须填写加严拦检/返修方案(rework_plan)")

        qc_row = (
            await session.execute(
                select(CsScriptAndQcReview).where(
                    CsScriptAndQcReview.id == req.entry_id,
                    CsScriptAndQcReview.entry_type == "QC_DEFECT_REVIEW",
                    CsScriptAndQcReview.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if qc_row is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "次品品控复盘记录不存在", http_status=404)

        expected_ver = req.version if req.version is not None else qc_row.version
        assert_version_match(
            qc_row,
            expected_ver,
            entity_type="cs_script_and_qc_review",
            entity_id=qc_row.entry_code,
        )
        before_snap = serialize_audit_snapshot(qc_row)
        signed_iso = to_shanghai_iso(current)
        meta_cur = _parse_draft_meta(qc_row.ai_draft_text)
        meta_cur.update(
            {
                "rework_plan": plan_clean,
                "warehouse_signed_by_id": actor_id,
                "warehouse_signed_by_name": user_ctx.real_name,
                "warehouse_signed_at": signed_iso,
            }
        )
        warn_no = qc_row.warehouse_warn_no or f"WHW-{current.strftime('%y%m')}-{uuid.uuid4().hex[:6].upper()}"
        updated = await update_with_version(
            session,
            CsScriptAndQcReview,
            entity_id=qc_row.id,
            expected_version=expected_ver,
            values={
                "warehouse_warn_no": warn_no[:32],
                "warehouse_sign_status": "SIGNED_EXECUTING",
                "ai_draft_text": _dump_draft_meta(meta_cur),
            },
            updated_by=actor_id,
        )
        assert updated is not None

        audit_row = await write_audit_log(
            session,
            module_code="M06_QC_LOOP",
            action_code="WAREHOUSE_QC_SIGNED_WARN",
            entity_type="cs_script_and_qc_review",
            entity_id=updated.entry_code,
            before_snapshot=before_snap,
            after_snapshot={
                "entry_id": updated.id,
                "warehouse_warn_no": updated.warehouse_warn_no,
                "warehouse_sign_status": "SIGNED_EXECUTING",
                "warehouse_signed_at": signed_iso,
                "rework_plan": plan_clean,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        spu_name = (
            await session.execute(
                select(ProdSpuMaster.spu_name).where(ProdSpuMaster.spu_code == updated.spu_code)
            )
        ).scalar_one_or_none() or (updated.spu_code or "")
        signed_defect_dto = await _build_defect_review_dto(session, updated, spu_name=str(spu_name))
        return CsAssistantResponse(
            action="SIGN_WAREHOUSE_WARN",
            defect_item=signed_defect_dto,
            audit_log_id=audit_row.id,
            operated_at=signed_iso,
        )

    # ------------------------------------------------------------------
    # 8. CLOSE_DEFECT_LOOP: Iron 422 / 42207 dual-loop close gate verified against PG16!
    # ------------------------------------------------------------------
    if req.action == "CLOSE_DEFECT_LOOP":
        if req.entry_id is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "CLOSE_DEFECT_LOOP 必须提供 entry_id")

        qc_row = (
            await session.execute(
                select(CsScriptAndQcReview).where(
                    CsScriptAndQcReview.id == req.entry_id,
                    CsScriptAndQcReview.entry_type == "QC_DEFECT_REVIEW",
                    CsScriptAndQcReview.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if qc_row is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "次品品控复盘记录不存在", http_status=404)

        expected_ver = req.version if req.version is not None else qc_row.version
        assert_version_match(
            qc_row,
            expected_ver,
            entity_type="cs_script_and_qc_review",
            entity_id=qc_row.entry_code,
        )

        # Resolve & validate linked APPROVED script strictly against real PG16 state
        target_script_id = (
            req.linked_script_id
            if req.linked_script_id is not None
            else qc_row.linked_standard_script_id
        )
        missing_conditions: list[str] = []
        valid_script_id: int | None = None

        if target_script_id is None:
            missing_conditions.append("缺少已审核生效(APPROVED)的标准应答话术")
        else:
            s_row = (
                await session.execute(
                    select(CsScriptAndQcReview).where(
                        CsScriptAndQcReview.id == target_script_id,
                        CsScriptAndQcReview.entry_type.in_(("PRODUCT_QA", "CS_SCRIPT")),
                        CsScriptAndQcReview.approval_status == "APPROVED",
                        CsScriptAndQcReview.approved_standard_text.is_not(None),
                        func.btrim(CsScriptAndQcReview.approved_standard_text) != "",
                        CsScriptAndQcReview.is_deleted.is_(False),
                    )
                )
            ).scalar_one_or_none()
            if s_row is None:
                missing_conditions.append(
                    f"关联的标准话术 ID={target_script_id} 不存在或尚未审核生效(APPROVED)"
                )
            else:
                valid_script_id = s_row.id

        if qc_row.warehouse_sign_status != "SIGNED_EXECUTING":
            missing_conditions.append("后道仓管尚未签收执行品控预警单(SIGNED_EXECUTING)")

        if missing_conditions:
            raise BizError(
                ErrorCode.CHK036_DUAL_LOOP_INCOMPLETE,
                "品控复盘必须同时完成①补齐审核标准话术 与 ②后道仓管签收预警单 方可闭环",
                data={
                    "missing_conditions": missing_conditions,
                    "linked_standard_script_id": valid_script_id,
                    "warehouse_sign_status": qc_row.warehouse_sign_status,
                },
            )

        assert valid_script_id is not None
        before_snap = serialize_audit_snapshot(qc_row)
        updated = await update_with_version(
            session,
            CsScriptAndQcReview,
            entity_id=qc_row.id,
            expected_version=expected_ver,
            values={
                "linked_standard_script_id": valid_script_id,
                "approval_status": "DUAL_LOOP_CLOSED",
            },
            updated_by=actor_id,
        )
        assert updated is not None

        # Atomically close any open linked CHK-036 alert ticket in the same transaction
        open_tickets = (
            await session.execute(
                select(GovAlertTicket).where(
                    GovAlertTicket.rule_code == "CHK-036",
                    GovAlertTicket.target_entity_key == updated.entry_code,
                    GovAlertTicket.ticket_status.notin_(("CLOSED", "FALSE_POSITIVE_ARCHIVED")),
                    GovAlertTicket.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        closed_ticket_nos: list[str] = []
        for tkt in open_tickets:
            tkt.ticket_status = "CLOSED"
            tkt.closed_at = current
            tkt.reviewer_user_id = actor_id
            tkt.rectify_summary = (req.close_note or "双闭环达标：标准话术已生效且后道仓管已签收拦检").strip()
            tkt.updated_by = actor_id
            closed_ticket_nos.append(tkt.ticket_no)

        audit_row = await write_audit_log(
            session,
            module_code="M06_QC_LOOP",
            action_code="CHK036_DUAL_LOOP_CLOSED",
            entity_type="cs_script_and_qc_review",
            entity_id=updated.entry_code,
            before_snapshot=before_snap,
            after_snapshot={
                "entry_id": updated.id,
                "approval_status": "DUAL_LOOP_CLOSED",
                "linked_standard_script_id": valid_script_id,
                "warehouse_sign_status": updated.warehouse_sign_status,
                "closed_chk036_tickets": closed_ticket_nos,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        spu_name = (
            await session.execute(
                select(ProdSpuMaster.spu_name).where(ProdSpuMaster.spu_code == updated.spu_code)
            )
        ).scalar_one_or_none() or (updated.spu_code or "")
        closed_defect_dto = await _build_defect_review_dto(session, updated, spu_name=str(spu_name))
        return CsAssistantResponse(
            action="CLOSE_DEFECT_LOOP",
            defect_item=closed_defect_dto,
            chk036_tickets=closed_ticket_nos,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"不支持的 API-032 动作枚举: {req.action}")


async def import_defect_rows(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    defect_rows: list[CsDefectRowInput],
    review_month: str | None = None,
    client_ip: str = "",
    now: datetime | None = None,
) -> CsDefectImportResponse:
    """Import 《次品表》 rows, evaluate against dynamic CHK-036 thresholds & trigger CHK-036 dual-loop."""
    if not defect_rows:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "IMPORT_DEFECT_TABLE 至少须包含 1 行次品数据")

    current = _to_shanghai(now)
    actor_id = user_ctx.user_id
    eff_month = (review_month or _current_year_month(current)).strip()[:10]
    prev_month = prev_year_month(eff_month)

    chk036_rule = await RuleLoader.get_rule(session, "CHK-036")
    thresholds = parse_chk036_params(chk036_rule.threshold_params if chk036_rule else None)

    spu_codes = sorted({r.spu_code.strip().upper() for r in defect_rows})
    spu_rows = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code.in_(spu_codes),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    spu_map = {s.spu_code: s for s in spu_rows}
    missing_spus = [c for c in spu_codes if c not in spu_map]
    if missing_spus:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"次品表关联款号(SPU)不存在: {', '.join(missing_spus)}",
            http_status=404,
        )

    # Pre-load prior-month QC_DEFECT_REVIEW records for automatic repetition detection
    prev_rows = (
        await session.execute(
            select(CsScriptAndQcReview).where(
                CsScriptAndQcReview.is_deleted.is_(False),
                CsScriptAndQcReview.entry_type == "QC_DEFECT_REVIEW",
                CsScriptAndQcReview.review_month == prev_month,
                CsScriptAndQcReview.spu_code.in_(spu_codes),
            )
        )
    ).scalars().all()
    prev_rate_map: dict[tuple[str, str], Decimal] = {}
    for pr in prev_rows:
        if pr.spu_code and pr.curr_defect_rate_pct is not None:
            prev_rate_map[(pr.spu_code, pr.issue_theme_tag)] = pr.curr_defect_rate_pct

    result_items: list[CsDefectReviewItem] = []
    chk036_tickets: list[str] = []
    high_freq_cnt = 0
    month_compact = eff_month.replace("-", "")

    for row_in in defect_rows:
        norm_spu = row_in.spu_code.strip().upper()
        spu = spu_map[norm_spu]
        theme = row_in.issue_theme_tag.strip()[:64]

        matched_script = await _find_matching_approved_script(
            session, spu_code=norm_spu, issue_theme_tag=theme
        )
        prev_rate = (
            row_in.prev_month_defect_rate
            if row_in.prev_month_defect_rate is not None
            else prev_rate_map.get((norm_spu, theme))
        )

        outcome = evaluate_defect_record(
            defect_qty=row_in.defect_qty,
            shipped_qty=row_in.shipped_qty,
            issue_theme_tag=theme,
            prev_defect_rate_pct=prev_rate,
            explicit_major_defect=row_in.is_major_defect,
            has_approved_script=(matched_script is not None),
            thresholds=thresholds,
        )

        entry_code = f"QC-{month_compact}-{uuid.uuid4().hex[:8].upper()}"[:32]
        warn_no = (
            f"WHW-{month_compact}-{uuid.uuid4().hex[:6].upper()}"[:32]
            if outcome.needs_chk036_dual_loop
            else None
        )
        wh_status = "UNSIGNED" if outcome.needs_chk036_dual_loop else "NOT_REQUIRED"
        app_status = "DUAL_LOOP_OPEN" if outcome.needs_chk036_dual_loop else "DRAFT"

        tkt_no: str | None = None
        if outcome.is_high_freq:
            high_freq_cnt += 1
        if outcome.needs_chk036_dual_loop:
            prev_clause = (
                f"（上月{outcome.prev_defect_rate_pct}%→本月{outcome.curr_defect_rate_pct}%重复出现）"
                if outcome.is_repeated_prev_month
                else f"（本月次品率{outcome.curr_defect_rate_pct}%）"
            )
            script_clause = "缺少已审核标准话术" if matched_script is None else "同类问题重复复发"
            alert = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-036",
                target_entity_type="QC_DEFECT_REVIEW",
                target_entity_key=entry_code,
                error_summary=(
                    f"[{eff_month}] {norm_spu}({spu.spu_name})「{theme}」次品{outcome.defect_qty}件"
                    f"{prev_clause}且{script_clause}，请客服主管补齐标准话术并通知后道仓管签收预警单{warn_no}（知会采购）"
                )[:512],
                assignee_user_id=actor_id,
                ai_evidence_snapshot={
                    "entry_code": entry_code,
                    "review_month": eff_month,
                    "spu_code": norm_spu,
                    "spu_name": spu.spu_name,
                    "issue_theme_tag": theme,
                    "defect_qty": outcome.defect_qty,
                    "shipped_qty": outcome.shipped_qty,
                    "curr_defect_rate_pct": str(outcome.curr_defect_rate_pct),
                    "prev_defect_rate_pct": (
                        str(outcome.prev_defect_rate_pct)
                        if outcome.prev_defect_rate_pct is not None
                        else None
                    ),
                    "warehouse_warn_no": warn_no,
                    "cc_procurement_notified": True,
                    "supplier_batch_hint": (row_in.supplier_batch_hint or "").strip(),
                },
                actor_user_id=actor_id,
                now=current,
            )
            tkt_no = alert.ticket_no
            chk036_tickets.append(tkt_no)

        meta: dict[str, Any] = {
            "shipped_qty": outcome.shipped_qty,
            "is_high_freq": outcome.is_high_freq,
            "is_major_defect": outcome.is_major_defect,
            "is_repeated_prev_month": outcome.is_repeated_prev_month,
            "chk036_ticket_no": tkt_no,
            "cc_procurement_notified": outcome.needs_chk036_dual_loop,
            "supplier_batch_hint": (row_in.supplier_batch_hint or "").strip(),
            "rework_plan": "",
        }
        qc_row = CsScriptAndQcReview(
            entry_code=entry_code,
            entry_type="QC_DEFECT_REVIEW",
            spu_id=spu.id,
            spu_code=norm_spu,
            issue_theme_tag=theme,
            ai_draft_text=_dump_draft_meta(meta),
            approved_standard_text=None,
            review_month=eff_month,
            defect_qty=outcome.defect_qty,
            curr_defect_rate_pct=outcome.curr_defect_rate_pct,
            prev_defect_rate_pct=outcome.prev_defect_rate_pct,
            linked_standard_script_id=matched_script.id if matched_script is not None else None,
            warehouse_warn_no=warn_no,
            warehouse_sign_status=wh_status,
            approval_status=app_status,
            created_by=actor_id,
            updated_by=actor_id,
        )
        session.add(qc_row)
        await session.flush()
        dto = await _build_defect_review_dto(session, qc_row, spu_name=spu.spu_name)
        result_items.append(dto)

    audit_row = await write_audit_log(
        session,
        module_code="M06_QC_LOOP",
        action_code="DEFECT_TABLE_IMPORTED",
        entity_type="cs_script_and_qc_review",
        entity_id=f"DEF-{eff_month}-{uuid.uuid4().hex[:6].upper()}"[:64],
        before_snapshot={},
        after_snapshot={
            "review_month": eff_month,
            "imported_cnt": len(result_items),
            "high_freq_cnt": high_freq_cnt,
            "chk036_tickets": chk036_tickets,
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return CsDefectImportResponse(
        imported_cnt=len(result_items),
        high_freq_cnt=high_freq_cnt,
        chk036_tickets=chk036_tickets,
        high_freq_defect_spus=result_items,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )


# =====================================================================
# Read Lists & Monthly MoM Defect-Rate Comparison
# =====================================================================


async def list_qa_and_scripts(
    session: AsyncSession,
    *,
    entry_type: str | None = None,
    spu_code: str | None = None,
    approval_status: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedData[CsQaScriptItem]:
    """Paginated list of Product-CS Q&A and weekly CS scripts (`GET /api/v1/cs/qa-scripts`)."""
    stmt = (
        select(CsScriptAndQcReview, ProdSpuMaster.spu_name)
        .outerjoin(ProdSpuMaster, CsScriptAndQcReview.spu_id == ProdSpuMaster.id)
        .where(
            CsScriptAndQcReview.is_deleted.is_(False),
            CsScriptAndQcReview.entry_type.in_(("PRODUCT_QA", "CS_SCRIPT")),
        )
    )
    if entry_type in ("PRODUCT_QA", "CS_SCRIPT"):
        stmt = stmt.where(CsScriptAndQcReview.entry_type == entry_type)
    if spu_code and spu_code.strip():
        stmt = stmt.where(CsScriptAndQcReview.spu_code == spu_code.strip().upper())
    if approval_status in ("DRAFT", "APPROVED", "REJECTED"):
        stmt = stmt.where(CsScriptAndQcReview.approval_status == approval_status)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                CsScriptAndQcReview.entry_code.ilike(kw),
                CsScriptAndQcReview.spu_code.ilike(kw),
                CsScriptAndQcReview.issue_theme_tag.ilike(kw),
                ProdSpuMaster.spu_name.ilike(kw),
            )
        )

    rows = (
        await session.execute(
            stmt.order_by(CsScriptAndQcReview.updated_at.desc(), CsScriptAndQcReview.id.desc())
        )
    ).all()
    user_ids = {int(r[0].created_by) for r in rows}
    name_map = await _load_user_names(session, user_ids)

    items = [
        _to_qa_script_dto(
            r,
            spu_name=str(spu_n) if spu_n is not None else None,
            creator_name=name_map.get(r.created_by, ""),
        )
        for r, spu_n in rows
    ]
    total = len(items)
    page_items = items[(page - 1) * page_size : page * page_size]
    return PaginatedData[CsQaScriptItem](
        total=total,
        page=page,
        page_size=page_size,
        records=page_items,
    )


async def list_defect_reviews(
    session: AsyncSession,
    *,
    review_month: str | None = None,
    spu_code: str | None = None,
    approval_status: str | None = None,
    warehouse_sign_status: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> CsDefectReviewListResponse:
    """Paginated `QC_DEFECT_REVIEW` dual-loop board (`GET /api/v1/cs/defects/reviews`)."""
    stmt = (
        select(CsScriptAndQcReview, ProdSpuMaster.spu_name)
        .outerjoin(ProdSpuMaster, CsScriptAndQcReview.spu_id == ProdSpuMaster.id)
        .where(
            CsScriptAndQcReview.is_deleted.is_(False),
            CsScriptAndQcReview.entry_type == "QC_DEFECT_REVIEW",
        )
    )
    if review_month and review_month.strip():
        stmt = stmt.where(CsScriptAndQcReview.review_month == review_month.strip())
    if spu_code and spu_code.strip():
        stmt = stmt.where(CsScriptAndQcReview.spu_code == spu_code.strip().upper())
    if approval_status in ("DRAFT", "DUAL_LOOP_OPEN", "DUAL_LOOP_CLOSED"):
        stmt = stmt.where(CsScriptAndQcReview.approval_status == approval_status)
    if warehouse_sign_status in ("NOT_REQUIRED", "UNSIGNED", "SIGNED_EXECUTING"):
        stmt = stmt.where(CsScriptAndQcReview.warehouse_sign_status == warehouse_sign_status)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                CsScriptAndQcReview.entry_code.ilike(kw),
                CsScriptAndQcReview.spu_code.ilike(kw),
                CsScriptAndQcReview.issue_theme_tag.ilike(kw),
                ProdSpuMaster.spu_name.ilike(kw),
            )
        )

    rows = (
        await session.execute(
            stmt.order_by(CsScriptAndQcReview.updated_at.desc(), CsScriptAndQcReview.id.desc())
        )
    ).all()

    linked_ids = {
        int(r.linked_standard_script_id)
        for r, _n in rows
        if r.linked_standard_script_id is not None
    }
    script_map: dict[int, tuple[str, bool]] = {}
    if linked_ids:
        s_rows = (
            await session.execute(
                select(
                    CsScriptAndQcReview.id,
                    CsScriptAndQcReview.entry_code,
                    CsScriptAndQcReview.approval_status,
                    CsScriptAndQcReview.approved_standard_text,
                ).where(
                    CsScriptAndQcReview.id.in_(linked_ids),
                    CsScriptAndQcReview.is_deleted.is_(False),
                )
            )
        ).all()
        for sid, scode, sstatus, stext in s_rows:
            script_map[int(sid)] = (
                str(scode),
                str(sstatus) == "APPROVED" and bool(str(stext or "").strip()),
            )

    items: list[CsDefectReviewItem] = []
    for r, spu_n in rows:
        dto = await _build_defect_review_dto(
            session,
            r,
            spu_name=str(spu_n or r.spu_code or ""),
            script_map=script_map,
        )
        items.append(dto)

    total = len(items)
    open_cnt = sum(1 for it in items if it.approval_status == "DUAL_LOOP_OPEN")
    closed_cnt = sum(1 for it in items if it.approval_status == "DUAL_LOOP_CLOSED")
    unsigned_cnt = sum(1 for it in items if it.warehouse_sign_status == "UNSIGNED")

    page_items = items[(page - 1) * page_size : page * page_size]
    return CsDefectReviewListResponse(
        total=total,
        page=page,
        page_size=page_size,
        summary=CsDefectReviewSummary(
            total_cnt=total,
            dual_loop_open_cnt=open_cnt,
            dual_loop_closed_cnt=closed_cnt,
            unsigned_warn_cnt=unsigned_cnt,
        ),
        records=page_items,
    )


async def get_monthly_quality_comparison(
    session: AsyncSession,
    *,
    review_month: str | None = None,
    spu_code: str | None = None,
    now: datetime | None = None,
) -> CsMonthlyQualityComparisonResponse:
    """Build 《月度次品率改善对比表》 using pure-Decimal MoM rates (`GET /api/v1/cs/defects/monthly-comparison`)."""
    current = _to_shanghai(now)
    eff_month = (review_month or _current_year_month(current)).strip()[:10]
    prev_m = prev_year_month(eff_month)

    stmt = (
        select(CsScriptAndQcReview, ProdSpuMaster.spu_name)
        .outerjoin(ProdSpuMaster, CsScriptAndQcReview.spu_id == ProdSpuMaster.id)
        .where(
            CsScriptAndQcReview.is_deleted.is_(False),
            CsScriptAndQcReview.entry_type == "QC_DEFECT_REVIEW",
            CsScriptAndQcReview.review_month == eff_month,
        )
    )
    if spu_code and spu_code.strip():
        stmt = stmt.where(CsScriptAndQcReview.spu_code == spu_code.strip().upper())

    rows = (
        await session.execute(
            stmt.order_by(CsScriptAndQcReview.curr_defect_rate_pct.desc(), CsScriptAndQcReview.id.desc())
        )
    ).all()

    items: list[CsMonthlyQualityItem] = []
    agg_inputs: list[tuple[Decimal, Decimal | None, Any]] = []

    for r, spu_n in rows:
        meta = _parse_draft_meta(r.ai_draft_text)
        curr_r = r.curr_defect_rate_pct if r.curr_defect_rate_pct is not None else Decimal("0.00")
        prev_r = r.prev_defect_rate_pct
        if prev_r is None:
            trend_val: Any = "NEW_ISSUE"
            delta_val = None
        else:
            diff_r = (curr_r - prev_r).quantize(Decimal("0.01"))
            delta_val = str(diff_r)
            if diff_r < Decimal("0.00"):
                trend_val = "IMPROVED"
            elif diff_r > Decimal("0.00"):
                trend_val = "WORSENED"
            else:
                trend_val = "UNCHANGED"
        agg_inputs.append((curr_r, prev_r, trend_val))
        items.append(
            CsMonthlyQualityItem(
                id=r.id,
                entry_code=r.entry_code,
                spu_code=r.spu_code or "",
                spu_name=str(spu_n or r.spu_code or ""),
                issue_theme_tag=r.issue_theme_tag,
                review_month=eff_month,
                defect_qty=r.defect_qty,
                prev_month_defect_rate=(
                    str(prev_r.quantize(Decimal("0.01"))) if prev_r is not None else None
                ),
                curr_defect_rate=str(curr_r.quantize(Decimal("0.01"))),
                delta_pp=delta_val,
                trend=trend_val,
                approval_status=cast(
                    CsDefectApprovalStatus,
                    r.approval_status
                    if r.approval_status in ("DRAFT", "DUAL_LOOP_OPEN", "DUAL_LOOP_CLOSED")
                    else "DRAFT",
                ),
                warehouse_sign_status=cast(
                    CsWarehouseSignStatus,
                    r.warehouse_sign_status
                    if r.warehouse_sign_status in ("NOT_REQUIRED", "UNSIGNED", "SIGNED_EXECUTING")
                    else "NOT_REQUIRED",
                ),
                linked_standard_script_id=r.linked_standard_script_id,
                chk036_ticket_no=(
                    str(meta["chk036_ticket_no"]) if meta.get("chk036_ticket_no") else None
                ),
            )
        )

    agg = compute_monthly_comparison_summary(agg_inputs)
    return CsMonthlyQualityComparisonResponse(
        review_month=eff_month,
        prev_month=prev_m,
        summary=CsMonthlyQualitySummary(
            spu_cnt=agg.spu_cnt,
            improved_cnt=agg.improved_cnt,
            worsened_cnt=agg.worsened_cnt,
            unchanged_cnt=agg.unchanged_cnt,
            avg_curr_defect_rate_pct=str(agg.avg_curr_defect_rate_pct),
            avg_prev_defect_rate_pct=str(agg.avg_prev_defect_rate_pct),
            avg_delta_pp=str(agg.avg_delta_pp),
        ),
        items=items,
        generated_at=to_shanghai_iso(current),
    )


# =====================================================================
# `.xlsx` Templates (`nosniff`) & Batch Imports (`42202` / `42223`)
# =====================================================================


def build_complaints_template_xlsx() -> bytes:
    """Build standard zero-cost `.xlsx` template for weekly complaint PII masking & script polish."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "周度客诉话术润色导入模板"
    ws.append(["spu_code", "issue_theme_tag", "raw_complaint_text"])
    ws.append(
        [
            "SPU-2026AW-088",
            "侧缝开线售后安抚",
            "买家反馈收到衣服侧缝有点开线，很着急周五穿去参加活动，希望快速解决。",
        ]
    )
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def build_defects_template_xlsx() -> bytes:
    """Build standard zero-cost `.xlsx` template for 《次品表》 import (`REQ-057` / `CHK-036`)."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "月度次品表导入模板"
    ws.append(
        [
            "spu_code",
            "sku_code",
            "issue_theme_tag",
            "defect_qty",
            "shipped_qty",
            "prev_month_defect_rate",
            "is_major_defect",
            "supplier_batch_hint",
        ]
    )
    ws.append(
        [
            "SPU-2026AW-052",
            "SPU-2026AW-052-BK-M",
            "侧缝开线",
            14,
            270,
            "5.80",
            "TRUE",
            "PO-20261201",
        ]
    )
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


async def import_complaints_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    spu_code_override: str | None = None,
    client_ip: str = "",
    now: datetime | None = None,
    llm_callable: LlmCsCallable | None = None,
) -> CsComplaintExcelImportResponse:
    """Parse `.xlsx`/`.csv` weekly complaints (`422/42202`), mask PII & polish 3-part DRAFT scripts."""
    all_rows = _read_tabular_rows(file_bytes, filename)
    if len(all_rows) < 2:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "客诉导入模板至少须包含表头与 1 行数据")

    raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
    col_map: dict[str, int] = {}
    for idx, hdr in enumerate(raw_headers):
        canonical = _COMPLAINT_EXCEL_ALIASES.get(hdr.lower()) or _COMPLAINT_EXCEL_ALIASES.get(hdr)
        if canonical:
            col_map[canonical] = idx

    missing = [c for c in ("issue_theme_tag", "raw_complaint_text") if c not in col_map]
    if missing:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"客诉导入模板缺少必需列: {', '.join(missing)}",
            data={
                "errors": [
                    ExcelRowError(
                        row_index=1,
                        column_name=col,
                        raw_value="",
                        error_msg=f"表头缺少必需列 {col}",
                    ).model_dump()
                    for col in missing
                ]
            },
        )

    errors: list[ExcelRowError] = []
    parsed_rows: list[tuple[str | None, str, str]] = []

    def _cell(row: list[Any], key: str) -> Any:
        pos = col_map.get(key)
        return row[pos] if (pos is not None and pos < len(row)) else None

    for row_idx, row in enumerate(all_rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        spu_val = str(_cell(row, "spu_code") or spu_code_override or "").strip().upper() or None
        theme = str(_cell(row, "issue_theme_tag") or "").strip()
        raw_txt = str(_cell(row, "raw_complaint_text") or "").strip()
        if not theme:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="issue_theme_tag",
                    raw_value="",
                    error_msg="客诉主题(issue_theme_tag)不能为空",
                )
            )
            continue
        if len(raw_txt) < 4:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="raw_complaint_text",
                    raw_value=raw_txt,
                    error_msg="客诉原文不能为空且至少 4 个字符",
                )
            )
            continue
        parsed_rows.append((spu_val, theme[:64], raw_txt[:3000]))

    if errors:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"客诉导入存在 {len(errors)} 处校验错误，请修正后重传",
            data={"errors": [e.model_dump() for e in errors]},
        )
    if not parsed_rows:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "导入文件未包含任何有效客诉记录")

    scripts_out: list[CsQaScriptItem] = []
    phone_sum = 0
    id_sum = 0
    addr_sum = 0
    wx_sum = 0
    any_degraded = False
    last_audit_id: int | None = None
    current = _to_shanghai(now)

    for spu_val, theme, raw_txt in parsed_rows:
        resp = await execute_cs_mode_b_action(
            session,
            user_ctx,
            CsAssistantActionRequest(
                action="COMPLAINT_POLISH",
                spu_code=spu_val,
                issue_theme_tag=theme,
                raw_complaint_text=raw_txt,
            ),
            client_ip=client_ip,
            now=current,
            llm_callable=llm_callable,
        )
        if resp.script_item is not None:
            scripts_out.append(resp.script_item)
        if resp.pii_redaction_summary is not None:
            phone_sum += resp.pii_redaction_summary.masked_phone_cnt
            id_sum += resp.pii_redaction_summary.masked_id_cnt
            addr_sum += resp.pii_redaction_summary.masked_address_cnt
            wx_sum += resp.pii_redaction_summary.masked_wechat_cnt
        if resp.degraded_to_manual:
            any_degraded = True
        last_audit_id = resp.audit_log_id

    return CsComplaintExcelImportResponse(
        imported_cnt=len(scripts_out),
        pii_redaction_summary=PiiRedactionSummary(
            masked_phone_cnt=phone_sum,
            masked_id_cnt=id_sum,
            masked_address_cnt=addr_sum,
            masked_wechat_cnt=wx_sum,
            masked_nick_cnt=0,
        ),
        scripts=scripts_out,
        degraded_to_manual=any_degraded,
        audit_log_id=last_audit_id,
        operated_at=to_shanghai_iso(current),
    )


async def import_defects_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    review_month: str | None = None,
    client_ip: str = "",
    now: datetime | None = None,
) -> CsDefectImportResponse:
    """Parse `.xlsx`/`.csv` 《次品表》 (`422/42223` missing cols, `422/42202` row errors) & trigger CHK-036."""
    all_rows = _read_tabular_rows(file_bytes, filename)
    if len(all_rows) < 2:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "次品表导入模板至少须包含表头与 1 行数据")

    raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
    col_map: dict[str, int] = {}
    for idx, hdr in enumerate(raw_headers):
        canonical = _DEFECT_EXCEL_ALIASES.get(hdr.lower()) or _DEFECT_EXCEL_ALIASES.get(hdr)
        if canonical:
            col_map[canonical] = idx

    required = ("spu_code", "issue_theme_tag", "defect_qty", "shipped_qty")
    missing = [c for c in required if c not in col_map]
    if missing:
        raise BizError(
            ErrorCode.DEFECT_REPORT_MISSING_COLUMNS,
            f"次品表缺少必需列: {', '.join(missing)}",
            data={
                "errors": [
                    ExcelRowError(
                        row_index=1,
                        column_name=col,
                        raw_value="",
                        error_msg=f"次品表头缺少必需列 {col}",
                    ).model_dump()
                    for col in missing
                ]
            },
        )

    errors: list[ExcelRowError] = []
    parsed_rows: list[CsDefectRowInput] = []

    def _cell(row: list[Any], key: str) -> Any:
        pos = col_map.get(key)
        return row[pos] if (pos is not None and pos < len(row)) else None

    for row_idx, row in enumerate(all_rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        spu_code = str(_cell(row, "spu_code") or "").strip().upper()
        if len(spu_code) < 3:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="spu_code",
                    raw_value=spu_code,
                    error_msg="款号(spu_code)不能为空且长度至少 3 位",
                )
            )
            continue

        theme = str(_cell(row, "issue_theme_tag") or "").strip()
        if not theme:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="issue_theme_tag",
                    raw_value="",
                    error_msg="次品缺陷类别不能为空",
                )
            )
            continue

        dq_raw = _cell(row, "defect_qty")
        try:
            dq_dec = Decimal(str(dq_raw).strip())
            dq_int = int(dq_dec)
            if dq_dec != Decimal(dq_int) or dq_int < 0:
                raise ValueError("invalid defect_qty")
        except (InvalidOperation, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="defect_qty",
                    raw_value=str(dq_raw or ""),
                    error_msg="次品件数(defect_qty)必须为非负整数",
                )
            )
            continue

        sq_raw = _cell(row, "shipped_qty")
        try:
            sq_dec = Decimal(str(sq_raw).strip())
            sq_int = int(sq_dec)
            if sq_dec != Decimal(sq_int) or sq_int < 0:
                raise ValueError("invalid shipped_qty")
        except (InvalidOperation, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="shipped_qty",
                    raw_value=str(sq_raw or ""),
                    error_msg="发货总件数(shipped_qty)必须为非负整数",
                )
            )
            continue

        prev_raw = _cell(row, "prev_month_defect_rate")
        prev_dec: Decimal | None = None
        if prev_raw is not None and str(prev_raw).strip() != "":
            try:
                p = Decimal(str(prev_raw).strip().rstrip("%"))
                if p < Decimal("0") or p > Decimal("100"):
                    raise ValueError("rate range")
                prev_dec = p
            except (InvalidOperation, ValueError):
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="prev_month_defect_rate",
                        raw_value=str(prev_raw),
                        error_msg="上月次品率必须在 0~100 区间内",
                    )
                )
                continue

        major_raw = _cell(row, "is_major_defect")
        is_major = (
            major_raw
            if isinstance(major_raw, bool)
            else str(major_raw or "").strip().lower() in ("1", "true", "yes", "y", "是")
        )
        parsed_rows.append(
            CsDefectRowInput(
                spu_code=spu_code,
                sku_code=str(_cell(row, "sku_code") or "").strip().upper() or None,
                issue_theme_tag=theme[:64],
                defect_qty=dq_int,
                shipped_qty=sq_int,
                prev_month_defect_rate=prev_dec,
                is_major_defect=is_major,
                supplier_batch_hint=str(_cell(row, "supplier_batch_hint") or "").strip()[:64] or None,
            )
        )

    if errors:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"次品表导入存在 {len(errors)} 处校验错误，请修正后重新上传",
            data={"errors": [e.model_dump() for e in errors]},
        )
    if not parsed_rows:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "导入文件未包含任何有效次品数据行")

    return await import_defect_rows(
        session,
        user_ctx,
        defect_rows=parsed_rows,
        review_month=review_month,
        client_ip=client_ip,
        now=now,
    )
