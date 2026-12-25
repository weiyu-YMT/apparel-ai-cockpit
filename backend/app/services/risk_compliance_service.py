"""Business services for DEV-016: API-023 price ledger, API-024 promo recalc & API-025 patrol scan.

Implements all 6 red high-risk compliance triggers + 1 blue size-chart trigger:
- CHK-008 (HIGH, 运营主管+总经理): Price mismatch / expired welfare -> price_freeze_flag=TRUE.
- CHK-020 (HIGH, 总经理): Main-image/detail display price vs ledger mismatch.
- CHK-022 (HIGH, 总经理): Promo post-discount miscalc (>=0.01), below floor, or >15min expired banner.
- CHK-018 (HIGH, 视觉主管+总经理): Main-image text coverage (>20%) or OCR forbidden words.
- CHK-019 (LOW, 视觉主管): Detail size table missing active SKU sizes or category dimensions.
- CHK-021 (HIGH, 总经理+合规): Detail composition vs hangtag mismatch (Walkthrough Path 1!).
- CHK-011 (HIGH, 总经理+合规): Live script / detail / main copy Ad Law & medical/inducement words.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.ocr_compliance import (
    compare_ocr_with_entered_composition,
    parse_hangtag_composition_text,
)
from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.redis_client import get_redis
from app.core.security import UserContext, record_security_audit
from app.models.channel import OpsChannelInventorySnap, OpsChannelListing
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.visual import VisShopBannerPatrol
from app.rules.alert_engine import AlertEngine
from app.rules.apparel_standards import FORBIDDEN_AD_WORDS, validate_composition_and_title
from app.rules.calculators import (
    PromoCoupon,
    PromoRuleInput,
    PromoTier,
    calc_promo_final_price,
    q2,
)
from app.rules.rule_loader import RuleLoader
from app.schemas.common import PaginatedData, quantize_money, to_shanghai_iso
from app.schemas.risk_compliance import (
    PatrolHitDetail,
    PatrolHitSummary,
    PatrolScanRequest,
    PatrolScanResponse,
    PatrolScanTargetInput,
    PriceLedgerRequest,
    PriceLedgerResponse,
    PriceLedgerRowItem,
    PricePatrolResultItem,
    PromoRecalcPatrolRequest,
    PromoRecalcPatrolResponse,
    PromoSkuCalcResult,
    RiskChannelCode,
)
from app.services.cs_service import invalidate_cs_spu_card_cache

logger = logging.getLogger(__name__)

FULL_SCAN_COOLDOWN_SEC = 300  # 5 minutes per Spec 02 API-025 / PAGE-010

# Live-stream medical/health/inducement high-risk terms mapped to safe replacement wording
LIVE_HIGH_RISK_REPLACEMENTS: dict[str, str] = {
    "包治关节寒气": "秋冬加厚保暖，日常防风护膝体感舒适",
    "包治百病": "日常舒适穿着体验",
    "包治": "呵护日常舒适穿着",
    "治疗": "日常舒缓体感（严禁医疗功效宣称）",
    "根治": "改善日常穿着舒适度",
    "关节寒气": "秋冬保暖防风",
    "防癌": "符合国家纺织品安全标准",
    "抗菌99.9%": "以第三方权威质检报告实测抑菌数据为准",
    "私下加微信": "请点击店铺官方客服咨询",
    "加我微信": "请通过平台官方客服通道联系",
    "全网最低价": "本场专属活动价",
    "全网销量第一": "店铺人气热销款",
    "假一赔十": "正品保障，支持官方验货",
    "绝对不缩水": "按水洗唛建议护理不易变形",
    "永不缩水": "按洗护建议护理保持版型",
    "永不起球": "高支精纺工艺，日常规范护理更耐穿",
    "零甲醛": "符合 GB 18401 国家安全技术规范",
    "史上最低": "当季精选优惠价",
    "第一品牌": "品质精选品牌",
}

_REQUIRED_CATEGORY_DIMENSIONS: dict[str, tuple[str, ...]] = {
    "裤": ("裤长", "腰围", "臀围"),
    "裙": ("裙长", "腰围"),
    "外套": ("衣长", "胸围", "肩宽", "袖长"),
    "大衣": ("衣长", "胸围", "肩宽", "袖长"),
    "衬衫": ("衣长", "胸围", "肩宽", "袖长"),
    "T恤": ("衣长", "胸围", "肩宽"),
    "毛衣": ("衣长", "胸围", "袖长"),
}


def _to_shanghai(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _is_welfare_active(sku: ProdSkuMaster, now: datetime) -> bool:
    if not sku.welfare_registered or sku.welfare_price is None:
        return False
    if sku.welfare_valid_until is None:
        return True
    return _to_shanghai(sku.welfare_valid_until) > now


def _is_welfare_expired(sku: ProdSkuMaster, now: datetime) -> bool:
    if not sku.welfare_registered or sku.welfare_valid_until is None:
        return False
    return _to_shanghai(sku.welfare_valid_until) <= now


async def list_price_ledger(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    welfare_registered: bool | None = None,
    price_freeze_flag: bool | None = None,
    page: int = 1,
    page_size: int = 20,
    now: datetime | None = None,
) -> PaginatedData[PriceLedgerRowItem]:
    """Paginated 4-tier SKU price ledger for PAGE-010 Tab 1 (RULE-036 strips cost for non-cost roles)."""
    current = _to_shanghai(now) if now else datetime.now(SHANGHAI_TZ)
    stmt = (
        select(ProdSkuMaster, ProdSpuMaster.spu_name)
        .join(ProdSpuMaster, ProdSkuMaster.spu_id == ProdSpuMaster.id)
        .where(
            ProdSkuMaster.is_deleted.is_(False),
            ProdSpuMaster.is_deleted.is_(False),
        )
    )
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                ProdSkuMaster.sku_code.ilike(kw),
                ProdSkuMaster.spu_code.ilike(kw),
                ProdSpuMaster.spu_name.ilike(kw),
            )
        )
    if welfare_registered is not None:
        stmt = stmt.where(ProdSkuMaster.welfare_registered.is_(welfare_registered))
    if price_freeze_flag is not None:
        stmt = stmt.where(ProdSkuMaster.price_freeze_flag.is_(price_freeze_flag))

    all_rows = (
        await session.execute(
            stmt.order_by(
                ProdSkuMaster.price_freeze_flag.desc(),
                ProdSkuMaster.updated_at.desc(),
                ProdSkuMaster.id.asc(),
            )
        )
    ).all()
    total = len(all_rows)
    page_rows = all_rows[(page - 1) * page_size : page * page_size]

    records = [
        PriceLedgerRowItem(
            sku_id=sku.id,
            spu_id=sku.spu_id,
            spu_code=sku.spu_code,
            spu_name=str(spu_name),
            sku_code=sku.sku_code,
            color_name=sku.color_name,
            size_code=sku.size_code,
            tag_orig_price=str(quantize_money(sku.tag_orig_price)),
            daily_sell_price=str(quantize_money(sku.daily_sell_price)),
            promo_floor_price=str(quantize_money(sku.promo_floor_price)),
            unit_cost_price=(
                str(quantize_money(sku.unit_cost_price))
                if sku.unit_cost_price is not None
                else None
            ),
            welfare_registered=sku.welfare_registered,
            welfare_price=(
                str(quantize_money(sku.welfare_price)) if sku.welfare_price is not None else None
            ),
            welfare_valid_until=(
                to_shanghai_iso(sku.welfare_valid_until) if sku.welfare_valid_until else None
            ),
            welfare_active=_is_welfare_active(sku, current),
            price_freeze_flag=sku.price_freeze_flag,
            version=sku.version,
            updated_at=to_shanghai_iso(sku.updated_at),
        )
        for sku, spu_name in page_rows
    ]
    return PaginatedData[PriceLedgerRowItem](
        total=total,
        page=page,
        page_size=page_size,
        records=records,
    )


async def execute_price_ledger_action(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: PriceLedgerRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
) -> PriceLedgerResponse:
    """API-023: Update price ledger, register welfare (40305), unfreeze, or patrol (CHK-008/020)."""
    current = _to_shanghai(now) if now else datetime.now(SHANGHAI_TZ)
    actor_id = user_ctx.user_id if user_ctx is not None else 0
    can_approve = user_ctx is None or ("ops:price:approve" in user_ctx.perm_codes)

    # ------------------------------------------------------------------
    # Branch A: PATROL_PRICE_LEDGER (Decision Table B: P1~P3 -> CHK-008 & CHK-020)
    # ------------------------------------------------------------------
    if req.action == "PATROL_PRICE_LEDGER":
        patrol_results: list[PricePatrolResultItem] = []
        frozen_codes: list[str] = []
        alert_tickets: list[str] = []
        evict_spus: list[str] = []

        if req.patrol_items:
            sku_codes = sorted({it.sku_code.strip().upper() for it in req.patrol_items})
            skus = (
                await session.execute(
                    select(ProdSkuMaster).where(
                        ProdSkuMaster.sku_code.in_(sku_codes),
                        ProdSkuMaster.is_deleted.is_(False),
                    )
                )
            ).scalars().all()
            sku_map = {s.sku_code: s for s in skus}

            for item in req.patrol_items:
                code = item.sku_code.strip().upper()
                sku = sku_map.get(code)
                if sku is None:
                    raise BizError(
                        ErrorCode.INVALID_PARAM_OR_ENUM,
                        f"SKU 价格台账不存在: {code}",
                        http_status=404,
                    )

                welfare_active = _is_welfare_active(sku, current)
                welfare_expired = _is_welfare_expired(sku, current)
                daily_p = quantize_money(sku.daily_sell_price)
                floor_p = quantize_money(sku.promo_floor_price)
                welfare_p = quantize_money(sku.welfare_price) if sku.welfare_price is not None else None

                # Decision Table B anchor selection
                anchor = welfare_p if welfare_active and welfare_p is not None else daily_p

                reasons: list[str] = []
                item_tickets: list[str] = []
                sell_mismatch = False
                display_mismatch = False
                is_exempt_welfare = False

                obs_sell = (
                    quantize_money(item.online_sell_price)
                    if item.online_sell_price is not None
                    else (
                        quantize_money(item.activity_price)
                        if item.activity_price is not None
                        else None
                    )
                )
                obs_disp = (
                    quantize_money(item.display_price) if item.display_price is not None else None
                )

                if obs_sell is not None:
                    if welfare_active and welfare_p is not None:
                        if obs_sell == welfare_p:
                            is_exempt_welfare = True
                        else:
                            sell_mismatch = True
                            reasons.append(
                                f"有效福利款线上售卖价({obs_sell}元)与备案福利价({welfare_p}元)不一致"
                            )
                    elif item.is_promo_active:
                        if obs_sell < floor_p or obs_sell > daily_p:
                            sell_mismatch = True
                            reasons.append(
                                f"大促活动价({obs_sell}元)超出核准区间[{floor_p}, {daily_p}]且无有效福利款备案"
                            )
                    else:
                        if obs_sell != daily_p:
                            sell_mismatch = True
                            if (
                                welfare_expired
                                and welfare_p is not None
                                and sku.welfare_valid_until is not None
                                and obs_sell == welfare_p
                            ):
                                reasons.append(
                                    f"福利款备案已过期(截止 {to_shanghai_iso(sku.welfare_valid_until)})"
                                    f"但线上仍维持低价({obs_sell}元)，未恢复核准价({daily_p}元)"
                                )
                            else:
                                reasons.append(
                                    f"线上售卖价({obs_sell}元)偏离台账核准日常价({daily_p}元)且无有效福利款登记"
                                )
                elif welfare_expired and sku.welfare_valid_until is not None:
                    sell_mismatch = True
                    reasons.append(
                        f"福利款备案已于 {to_shanghai_iso(sku.welfare_valid_until)} 到期，"
                        f"请核验线上价格已恢复原价({daily_p}元)"
                    )

                if obs_disp is not None and obs_disp != anchor and not (
                    item.is_promo_active and floor_p <= obs_disp <= daily_p
                ):
                    display_mismatch = True
                    reasons.append(
                        f"主图/页面展示价({obs_disp}元)与台账当前生效锚定价({anchor}元)不一致"
                    )

                if sell_mismatch:
                    sku.price_freeze_flag = True
                    sku.updated_by = actor_id
                    if code not in frozen_codes:
                        frozen_codes.append(code)
                    evict_spus.append(sku.spu_code)
                    tkt_008 = await AlertEngine.trigger_alert(
                        session,
                        rule_code="CHK-008",
                        target_entity_type="SKU_PRICE",
                        target_entity_key=f"{code}:{item.channel_code}",
                        error_summary=f"{code}({item.channel_code}) 价格异常已自动冻结：{'；'.join(reasons)}",
                        assignee_user_id=actor_id,
                        ai_evidence_snapshot={
                            "sku_code": code,
                            "channel_code": item.channel_code,
                            "expected_anchor": str(anchor),
                            "observed_sell_price": str(obs_sell) if obs_sell is not None else None,
                            "welfare_expired": welfare_expired,
                        },
                        actor_user_id=actor_id,
                        now=current,
                    )
                    item_tickets.append(tkt_008.ticket_no)
                    alert_tickets.append(tkt_008.ticket_no)

                if display_mismatch:
                    tkt_020 = await AlertEngine.trigger_alert(
                        session,
                        rule_code="CHK-020",
                        target_entity_type="SKU_DISPLAY_PRICE",
                        target_entity_key=f"{code}:{item.channel_code}",
                        error_summary=(
                            f"{code}({item.channel_code}) 视觉展示价({obs_disp}元)与台账锚定价({anchor}元)不符"
                        ),
                        assignee_user_id=actor_id,
                        ai_evidence_snapshot={
                            "sku_code": code,
                            "channel_code": item.channel_code,
                            "expected_anchor": str(anchor),
                            "observed_display_price": str(obs_disp),
                        },
                        actor_user_id=actor_id,
                        now=current,
                    )
                    item_tickets.append(tkt_020.ticket_no)
                    alert_tickets.append(tkt_020.ticket_no)

                patrol_results.append(
                    PricePatrolResultItem(
                        sku_code=code,
                        spu_code=sku.spu_code,
                        channel_code=item.channel_code,
                        expected_anchor_price=str(anchor),
                        observed_sell_price=str(obs_sell) if obs_sell is not None else None,
                        observed_display_price=str(obs_disp) if obs_disp is not None else None,
                        is_exempt_welfare=is_exempt_welfare,
                        welfare_expired=welfare_expired,
                        sell_price_mismatch=sell_mismatch,
                        display_price_mismatch=display_mismatch,
                        price_freeze_flag=sku.price_freeze_flag,
                        reasons=reasons,
                        ticket_nos=item_tickets,
                    )
                )
        else:
            # Scheduled JOB-007 sweep: find all registered welfare SKUs whose welfare_valid_until <= now
            expired_skus = (
                await session.execute(
                    select(ProdSkuMaster).where(
                        ProdSkuMaster.is_deleted.is_(False),
                        ProdSkuMaster.welfare_registered.is_(True),
                        ProdSkuMaster.welfare_valid_until.is_not(None),
                        ProdSkuMaster.welfare_valid_until <= current,
                    )
                )
            ).scalars().all()
            for sku in expired_skus:
                sku.price_freeze_flag = True
                sku.updated_by = actor_id
                frozen_codes.append(sku.sku_code)
                evict_spus.append(sku.spu_code)
                valid_iso = (
                    to_shanghai_iso(sku.welfare_valid_until)
                    if sku.welfare_valid_until is not None
                    else ""
                )
                reason = (
                    f"福利款备案已于 {valid_iso} 到期，"
                    f"自动冻结并督办核验恢复原价({quantize_money(sku.daily_sell_price)}元)"
                )
                tkt = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-008",
                    target_entity_type="SKU_PRICE",
                    target_entity_key=f"{sku.sku_code}:WELFARE_EXPIRED",
                    error_summary=f"{sku.sku_code} 福利款到期未恢复报警：{reason}",
                    assignee_user_id=actor_id,
                    ai_evidence_snapshot={
                        "sku_code": sku.sku_code,
                        "welfare_price": str(quantize_money(sku.welfare_price))
                        if sku.welfare_price is not None
                        else None,
                        "welfare_valid_until": valid_iso or None,
                    },
                    actor_user_id=actor_id,
                    now=current,
                )
                alert_tickets.append(tkt.ticket_no)
                patrol_results.append(
                    PricePatrolResultItem(
                        sku_code=sku.sku_code,
                        spu_code=sku.spu_code,
                        channel_code=req.channel_code,
                        expected_anchor_price=str(quantize_money(sku.daily_sell_price)),
                        welfare_expired=True,
                        sell_price_mismatch=True,
                        price_freeze_flag=True,
                        reasons=[reason],
                        ticket_nos=[tkt.ticket_no],
                    )
                )

        await session.flush()
        audit_row = await write_audit_log(
            session,
            module_code="M04_PRICE_LEDGER",
            action_code="PRICE_LEDGER_PATROL",
            entity_type="prod_sku_master",
            entity_id="PATROL_PRICE_LEDGER",
            before_snapshot={},
            after_snapshot={
                "checked_count": len(patrol_results),
                "frozen_sku_codes": frozen_codes,
                "alert_tickets": alert_tickets,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            operator_name_role="JOB-007(SYSTEM)" if user_ctx is None else None,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        if evict_spus:
            await invalidate_cs_spu_card_cache(evict_spus)

        return PriceLedgerResponse(
            action="PATROL_PRICE_LEDGER",
            patrol_results=patrol_results,
            frozen_sku_codes=frozen_codes,
            alert_tickets=alert_tickets,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Branch B: UPDATE_PRICE / REGISTER_WELFARE / UNFREEZE_AFTER_FIX
    # ------------------------------------------------------------------
    if not req.sku_code or not req.sku_code.strip():
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"{req.action} 必须指定有效的 sku_code")

    norm_sku = req.sku_code.strip().upper()
    sku = (
        await session.execute(
            select(ProdSkuMaster).where(
                ProdSkuMaster.sku_code == norm_sku,
                ProdSkuMaster.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if sku is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"SKU 价格台账不存在: {norm_sku}",
            http_status=404,
        )

    expected_ver = req.version if req.version is not None else sku.version
    assert_version_match(sku, expected_ver, entity_type="prod_sku_master", entity_id=norm_sku)
    before_snap = serialize_audit_snapshot(sku)
    update_vals: dict[str, Any] = {}

    if req.action == "REGISTER_WELFARE":
        if not can_approve:
            if user_ctx is not None:
                await record_security_audit(
                    session,
                    action_code="RBAC_FORBIDDEN",
                    entity_type="prod_sku_master",
                    entity_id=norm_sku,
                    user_ctx=user_ctx,
                    detail={
                        "reason": "welfare_price_unapproved_40305",
                        "required_perm": "ops:price:approve",
                        "error_code": int(ErrorCode.WELFARE_PRICE_UNAPPROVED),
                    },
                    client_ip=client_ip,
                )
            raise BizError(
                ErrorCode.WELFARE_PRICE_UNAPPROVED,
                "未经主管审批福利款不得直接生效低于核准底价的价格",
            )
        if req.welfare_price is None or req.welfare_valid_until is None:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                "福利款登记必须填写特批福利价(welfare_price)与明确有效期(welfare_valid_until)",
            )
        q_welf = quantize_money(req.welfare_price)
        if q_welf >= quantize_money(sku.daily_sell_price):
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"福利款特批价({q_welf})须低于核准日常售卖价({quantize_money(sku.daily_sell_price)})",
            )
        valid_until = _to_shanghai(req.welfare_valid_until)
        if valid_until <= current:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "福利款有效期截止时间必须晚于当前时间")
        update_vals["welfare_registered"] = True
        update_vals["welfare_price"] = q_welf
        update_vals["welfare_valid_until"] = valid_until

    elif req.action == "UNFREEZE_AFTER_FIX":
        if not can_approve:
            if user_ctx is not None:
                await record_security_audit(
                    session,
                    action_code="RBAC_FORBIDDEN",
                    entity_type="prod_sku_master",
                    entity_id=norm_sku,
                    user_ctx=user_ctx,
                    detail={"reason": "unfreeze_requires_ops_price_approve"},
                    client_ip=client_ip,
                )
            raise BizError(
                ErrorCode.RBAC_FORBIDDEN,
                "仅运营主管(ROLE_DEPT_HEAD/OPS)或总经理(ROLE_GM)可复核解冻价格异常 SKU",
            )
        update_vals["price_freeze_flag"] = False
        if _is_welfare_expired(sku, current):
            update_vals["welfare_registered"] = False
            update_vals["welfare_price"] = None
            update_vals["welfare_valid_until"] = None

    else:  # UPDATE_PRICE
        if sku.price_freeze_flag:
            raise BizError(
                ErrorCode.WELFARE_PRICE_UNAPPROVED,
                f"SKU {norm_sku} 当前处于价格异常红灯冻结态，须经主管执行 UNFREEZE_AFTER_FIX 复核解冻后再调价",
            )
        new_tag = (
            quantize_money(req.tag_orig_price)
            if req.tag_orig_price is not None
            else quantize_money(sku.tag_orig_price)
        )
        new_daily = (
            quantize_money(req.daily_sell_price)
            if req.daily_sell_price is not None
            else quantize_money(sku.daily_sell_price)
        )
        new_floor = (
            quantize_money(req.promo_floor_price)
            if req.promo_floor_price is not None
            else quantize_money(sku.promo_floor_price)
        )

        if new_daily > new_tag:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"日常售卖价({new_daily})不得高于吊牌原价({new_tag})")
        if new_daily < new_floor and not can_approve:
            raise BizError(
                ErrorCode.WELFARE_PRICE_UNAPPROVED,
                "未经主管审批福利款不得直接生效低于核准底价的价格",
            )
        if new_floor > new_daily:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"大促底价({new_floor})不得高于日常售卖价({new_daily})")

        update_vals["tag_orig_price"] = new_tag
        update_vals["daily_sell_price"] = new_daily
        update_vals["promo_floor_price"] = new_floor

    updated_sku = await update_with_version(
        session,
        ProdSkuMaster,
        entity_id=sku.id,
        expected_version=expected_ver,
        values=update_vals,
        updated_by=actor_id,
    )
    assert updated_sku is not None

    audit_row = await write_audit_log(
        session,
        module_code="M04_PRICE_LEDGER",
        action_code=f"PRICE_LEDGER_{req.action}",
        entity_type="prod_sku_master",
        entity_id=norm_sku,
        before_snapshot=before_snap,
        after_snapshot={
            "sku": serialize_audit_snapshot(updated_sku),
            "welfare_note": req.welfare_note or "",
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()
    await invalidate_cs_spu_card_cache(updated_sku.spu_code)

    return PriceLedgerResponse(
        action=req.action,
        sku_code=updated_sku.sku_code,
        ledger_version=updated_sku.version,
        tag_orig_price=str(quantize_money(updated_sku.tag_orig_price)),
        daily_sell_price=str(quantize_money(updated_sku.daily_sell_price)),
        promo_floor_price=str(quantize_money(updated_sku.promo_floor_price)),
        welfare_registered=updated_sku.welfare_registered,
        welfare_price=(
            str(quantize_money(updated_sku.welfare_price))
            if updated_sku.welfare_price is not None
            else None
        ),
        welfare_valid_until=(
            to_shanghai_iso(updated_sku.welfare_valid_until)
            if updated_sku.welfare_valid_until
            else None
        ),
        price_freeze_flag=updated_sku.price_freeze_flag,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )


async def run_promo_recalc_patrol(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: PromoRecalcPatrolRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
) -> PromoRecalcPatrolResponse:
    """API-024: Pure-Decimal promo/coupon recalculation & end+15min expiry guard (CHK-022)."""
    current = _to_shanghai(now) if now else datetime.now(SHANGHAI_TZ)
    actor_id = user_ctx.user_id if user_ctx is not None else 0

    rule_cfg = await RuleLoader.get_rule(session, "CHK-022")
    tolerance = (
        rule_cfg.get_decimal("promo_diff_tolerance_amt", Decimal("0.01"))
        if rule_cfg
        else Decimal("0.01")
    )
    grace_minutes = rule_cfg.get_int("offline_grace_minutes", 15) if rule_cfg else 15

    rule_input = PromoRuleInput(
        full_reduce_mode=req.rule_json.full_reduce_mode,
        step_threshold=req.rule_json.step_threshold,
        step_reduce_amt=req.rule_json.step_reduce_amt,
        tiers=tuple(
            PromoTier(threshold=t.threshold, reduce_amt=t.reduce_amt) for t in req.rule_json.tiers
        ),
        coupons=tuple(
            PromoCoupon(min_spend=c.min_spend, discount_amt=c.discount_amt, label=c.label)
            for c in req.rule_json.coupons
        ),
        instant_discount_amt=req.rule_json.instant_discount_amt,
    )

    sku_codes = sorted({s.sku_code.strip().upper() for s in req.skus})
    skus = (
        await session.execute(
            select(ProdSkuMaster).where(
                ProdSkuMaster.sku_code.in_(sku_codes),
                ProdSkuMaster.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    sku_map = {s.sku_code: s for s in skus}
    missing = [c for c in sku_codes if c not in sku_map]
    if missing:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"SKU 不存在: {', '.join(missing)}",
            http_status=404,
        )

    snap_rows = (
        await session.execute(
            select(OpsChannelInventorySnap).where(
                OpsChannelInventorySnap.sku_id.in_([s.id for s in skus]),
                OpsChannelInventorySnap.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    snap_by_sku_id = {sn.sku_id: sn for sn in snap_rows}

    is_expired_online = False
    if req.banner_still_online and req.activity_end_at is not None:
        end_local = _to_shanghai(req.activity_end_at)
        if current > end_local + timedelta(minutes=grace_minutes):
            is_expired_online = True

    calc_results: list[PromoSkuCalcResult] = []
    error_cnt = 0

    for item in req.skus:
        code = item.sku_code.strip().upper()
        sku = sku_map[code]
        act_price = (
            q2(item.activity_price)
            if item.activity_price is not None
            else q2(sku.daily_sell_price)
        )
        outcome = calc_promo_final_price(activity_price=act_price, rule=rule_input)
        claimed = q2(item.page_claimed_final_price)
        diff_amt = q2(claimed - outcome.system_calc_price)

        welfare_active = _is_welfare_active(sku, current)
        floor_p = q2(sku.promo_floor_price)
        if welfare_active and sku.welfare_price is not None:
            protection_floor = min(floor_p, q2(sku.welfare_price))
        else:
            protection_floor = floor_p

        below_floor = outcome.system_calc_price < protection_floor
        miscalc = abs(diff_amt) >= tolerance

        reasons: list[str] = []
        if miscalc:
            reasons.append(
                f"宣传券后价({claimed}元)与系统复算券后价({outcome.system_calc_price}元)偏差 {diff_amt} 元"
            )
        if below_floor:
            reasons.append(
                f"系统复算券后价({outcome.system_calc_price}元)跌破保护底价({protection_floor}元)"
            )
        if is_expired_online:
            assert req.activity_end_at is not None
            reasons.append(
                f"活动已于 {to_shanghai_iso(req.activity_end_at)} 结束超 {grace_minutes} 分钟但促销横幅仍在线未下线"
            )

        is_error = bool(reasons)
        red_ticket_id: int | None = None
        red_ticket_no: str | None = None
        if is_error:
            error_cnt += 1
            if not req.dry_run:
                tkt = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-022",
                    target_entity_type="PROMO_ACTIVITY_SKU",
                    target_entity_key=f"{req.activity_id}:{code}",
                    error_summary=(
                        f"活动 {req.activity_id}({req.channel_code}) SKU {code} 促销利益点红灯："
                        + "；".join(reasons)
                    ),
                    assignee_user_id=actor_id,
                    ai_evidence_snapshot={
                        "activity_id": req.activity_id,
                        "channel_code": req.channel_code,
                        "sku_code": code,
                        "system_calc_price": str(outcome.system_calc_price),
                        "claimed_price": str(claimed),
                        "diff_amt": str(diff_amt),
                        "is_expired_online": is_expired_online,
                        "formula_desc": outcome.formula_desc,
                    },
                    actor_user_id=actor_id,
                    now=current,
                )
                red_ticket_id = tkt.id
                red_ticket_no = tkt.ticket_no

        if not req.dry_run and sku.id in snap_by_sku_id:
            snap = snap_by_sku_id[sku.id]
            snap.promo_recalc_snapshot_json = {
                "activity_id": req.activity_id,
                "channel_code": req.channel_code,
                "activity_end_at": to_shanghai_iso(req.activity_end_at)
                if req.activity_end_at
                else None,
                "banner_still_online": req.banner_still_online,
                "system_calc_price": str(outcome.system_calc_price),
                "claimed_price": str(claimed),
                "diff_amt": str(diff_amt),
                "is_expired_online": is_expired_online,
                "is_error": is_error,
                "red_ticket_no": red_ticket_no,
                "checked_at": to_shanghai_iso(current),
            }
            snap.updated_by = actor_id

        calc_results.append(
            PromoSkuCalcResult(
                sku_code=code,
                spu_code=sku.spu_code,
                activity_price=str(outcome.activity_price),
                full_reduce_amt=str(outcome.full_reduce_amt),
                coupon_discount_amt=str(outcome.coupon_discount_amt),
                instant_discount_amt=str(outcome.instant_discount_amt),
                system_calc_price=str(outcome.system_calc_price),
                claimed_price=str(claimed),
                diff_amt=str(diff_amt),
                protection_floor_price=str(protection_floor),
                below_floor=below_floor,
                is_expired_online=is_expired_online,
                is_error=is_error,
                error_reasons=reasons,
                formula_desc=outcome.formula_desc,
                red_ticket_id=red_ticket_id,
                red_ticket_no=red_ticket_no,
            )
        )

    audit_id: int | None = None
    if not req.dry_run:
        await session.flush()
        audit_row = await write_audit_log(
            session,
            module_code="M03_PROMO_RISK",
            action_code="PROMO_RECALC_PATROL",
            entity_type="ops_channel_inventory_snap",
            entity_id=req.activity_id[:64],
            before_snapshot={},
            after_snapshot={
                "activity_id": req.activity_id,
                "channel_code": req.channel_code,
                "error_count": error_cnt,
                "tickets": [r.red_ticket_no for r in calc_results if r.red_ticket_no],
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            operator_name_role="JOB-007(SYSTEM)" if user_ctx is None else None,
            client_ip=client_ip,
            flush=True,
        )
        audit_id = audit_row.id
        await session.commit()

    return PromoRecalcPatrolResponse(
        activity_id=req.activity_id,
        channel_code=req.channel_code,
        dry_run=req.dry_run,
        error_count=error_cnt,
        calc_results=calc_results,
        audit_log_id=audit_id,
        operated_at=to_shanghai_iso(current),
    )


def _scan_text_forbidden_terms(
    text: str,
    *,
    include_live_risk: bool = True,
    trademark_whitelist: list[str] | None = None,
) -> tuple[list[str], list[str], dict[str, str]]:
    """Return (matched_terms, replacement_suggestions, term->safe_replacement map)."""
    cleaned = text.strip()
    if not cleaned:
        return [], [], {}
    wl = [w.strip() for w in (trademark_whitelist or []) if w and w.strip()]
    masked = cleaned
    for safe_mark in wl:
        masked = masked.replace(safe_mark, "")

    matched: list[str] = []
    suggestions: list[str] = []
    replacements: dict[str, str] = {}

    # Check live medical/inducement dictionary first (longer specific phrases first)
    if include_live_risk:
        for term, repl in sorted(LIVE_HIGH_RISK_REPLACEMENTS.items(), key=lambda x: -len(x[0])):
            if term in masked and not any(term in m for m in matched):
                matched.append(term)
                replacements[term] = repl
                suggestions.append(f"将「{term}」替换为「{repl}」")

    # Check general Advertising Law extreme words
    for word in FORBIDDEN_AD_WORDS:
        if word in masked and not any(word in m for m in matched):
            matched.append(word)
            replacements[word] = "精选品质"
            suggestions.append(f"删除或柔化广告法极限词「{word}」")

    return matched, suggestions, replacements


async def run_compliance_patrol_scan(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: PatrolScanRequest,
    *,
    client_ip: str = "",
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> PatrolScanResponse:
    """API-025: Omnichannel compliance patrol (CHK-018, CHK-019, CHK-021, CHK-011) + 5m rate limit."""
    current = _to_shanghai(now) if now else datetime.now(SHANGHAI_TZ)
    actor_id = user_ctx.user_id if user_ctx is not None else 0
    job_id = f"PATROL-{current.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
    scopes = set(req.scan_scopes)

    # 1. 5-minute rate limit ONLY for unbounded full-store scans (422 / 42901)
    is_full_scan = (
        not req.dry_run
        and (
            req.is_full_shop_scan
            or (not req.spu_codes and not req.targets and not (req.scan_text and req.scan_text.strip()))
        )
    )
    if is_full_scan:
        rate_key = f"patrol:full_scan_cd:{req.channel_code or 'ALL'}"
        try:
            r_client = redis_client if redis_client is not None else get_redis()
            acquired = await r_client.set(rate_key, job_id, nx=True, ex=FULL_SCAN_COOLDOWN_SEC)
            if not acquired:
                raise BizError(
                    ErrorCode.FULL_SCAN_RATE_LIMITED,
                    "全店深度扫描任务正在运行中，请勿5分钟内重复触发",
                    data={"rate_limit_key": rate_key, "cooldown_sec": FULL_SCAN_COOLDOWN_SEC},
                )
        except BizError:
            raise
        except Exception as exc:
            logger.warning("Full-scan Redis rate limit bypassed due to Redis error: %s", exc)

    chk018_rule = await RuleLoader.get_rule(session, "CHK-018")
    max_text_cov = (
        chk018_rule.get_decimal("max_text_coverage_pct", Decimal("20.0"))
        if chk018_rule
        else Decimal("20.0")
    )

    # 2. Build unified scan targets (explicit targets[] + spu_codes[]/published listings + raw scan_text)
    target_list: list[PatrolScanTargetInput] = list(req.targets)
    explicit_spus = {t.spu_code.strip().upper() for t in target_list if t.spu_code}

    # Resolve listings for requested spu_codes (or full published catalog)
    if req.spu_codes or is_full_scan:
        lst_stmt = select(OpsChannelListing).where(OpsChannelListing.is_deleted.is_(False))
        if req.spu_codes:
            norm_req_spus = [c.strip().upper() for c in req.spu_codes if c and c.strip()]
            lst_stmt = lst_stmt.where(OpsChannelListing.spu_code.in_(norm_req_spus))
        else:
            lst_stmt = lst_stmt.where(OpsChannelListing.listing_status == "PUBLISHED")
        if req.channel_code:
            lst_stmt = lst_stmt.where(OpsChannelListing.channel_code == req.channel_code)

        db_listings = (await session.execute(lst_stmt.order_by(OpsChannelListing.id.asc()))).scalars().all()
        for lst in db_listings:
            if lst.spu_code in explicit_spus:
                continue
            snap = dict(lst.online_patrol_snapshot_json or {})
            ch_code: RiskChannelCode = (
                lst.channel_code  # type: ignore[assignment]
                if lst.channel_code in ("DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU")
                else "TMALL"
            )
            cov_raw = snap.get("main_img_text_coverage_pct")
            cov_dec = Decimal(str(cov_raw)) if cov_raw is not None else None
            target_list.append(
                PatrolScanTargetInput(
                    spu_code=lst.spu_code,
                    channel_code=ch_code,
                    main_img_ocr_text=snap.get("main_img_ocr_text"),
                    main_img_text_coverage_pct=cov_dec,
                    detail_size_table_sizes=snap.get("detail_size_table_sizes"),
                    detail_size_dimensions=snap.get("detail_size_dimensions"),
                    detail_fabric_text=snap.get("detail_fabric_text"),
                    live_script_text=snap.get("live_script_text"),
                    assignee_user_id=int(lst.updated_by or lst.created_by) or None,
                )
            )

    if req.scan_text and req.scan_text.strip():
        target_list.append(
            PatrolScanTargetInput(
                spu_code=req.spu_codes[0].strip().upper() if req.spu_codes else None,
                channel_code=req.channel_code or "DOUYIN",
                live_script_text=req.scan_text.strip(),
                detail_fabric_text=req.scan_text.strip() if "FABRIC_HANGTAG" in scopes else None,
            )
        )

    # Load referenced SPUs & SKUs for ground-truth hangtag & size comparisons
    ref_spu_codes = sorted({t.spu_code.strip().upper() for t in target_list if t.spu_code})
    spu_by_code: dict[str, ProdSpuMaster] = {}
    skus_by_spu_id: dict[int, list[ProdSkuMaster]] = {}
    if ref_spu_codes:
        spus = (
            await session.execute(
                select(ProdSpuMaster).where(
                    ProdSpuMaster.spu_code.in_(ref_spu_codes),
                    ProdSpuMaster.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        spu_by_code = {s.spu_code: s for s in spus}
        spu_ids = [s.id for s in spus]
        if spu_ids:
            all_skus = (
                await session.execute(
                    select(ProdSkuMaster).where(
                        ProdSkuMaster.spu_id.in_(spu_ids),
                        ProdSkuMaster.is_deleted.is_(False),
                    )
                )
            ).scalars().all()
            for sku in all_skus:
                skus_by_spu_id.setdefault(sku.spu_id, []).append(sku)

    hit_details: list[PatrolHitDetail] = []
    high_cnt = 0
    medium_cnt = 0
    low_cnt = 0

    async def _record_hit(
        *,
        rule_code: str,
        severity: str,
        scope: Any,
        spu_code: str | None,
        channel_code: str,
        evidence_snippet: str,
        matched_terms: list[str],
        replacements: dict[str, str] | None = None,
        suggested_fix: str,
        assignee_id: int,
    ) -> None:
        nonlocal high_cnt, medium_cnt, low_cnt
        if severity == "HIGH":
            high_cnt += 1
        elif severity == "MEDIUM":
            medium_cnt += 1
        else:
            low_cnt += 1

        ticket_id: int | None = None
        ticket_no: str | None = None
        if not req.dry_run:
            target_key = f"{spu_code or 'AD_HOC'}:{channel_code}:{scope}"
            alert_res = await AlertEngine.trigger_alert(
                session,
                rule_code=rule_code,
                target_entity_type="COMPLIANCE_PATROL",
                target_entity_key=target_key,
                error_summary=f"[{rule_code}] {spu_code or '直播话术'}({channel_code})：{evidence_snippet}",
                assignee_user_id=assignee_id,
                ai_evidence_snapshot={
                    "job_id": job_id,
                    "scope": scope,
                    "spu_code": spu_code,
                    "channel_code": channel_code,
                    "evidence_snippet": evidence_snippet,
                    "matched_terms": matched_terms,
                    "replacements": replacements or {},
                    "suggested_fix": suggested_fix,
                },
                actor_user_id=actor_id,
                now=current,
            )
            ticket_id = alert_res.id
            ticket_no = alert_res.ticket_no

        sev_lit = "HIGH" if severity == "HIGH" else ("MEDIUM" if severity == "MEDIUM" else "LOW")
        hit_details.append(
            PatrolHitDetail(
                rule_code=rule_code,
                severity_level=sev_lit,
                scope=scope,
                spu_code=spu_code,
                channel_code=channel_code,
                evidence_snippet=evidence_snippet,
                matched_terms=matched_terms,
                replacements=dict(replacements or {}),
                suggested_fix=suggested_fix,
                ticket_id=ticket_id,
                ticket_no=ticket_no,
            )
        )

    banner_scanned_cnt = 0
    if "BANNER_LINK" in scopes:
        banner_stmt = select(VisShopBannerPatrol).where(
            VisShopBannerPatrol.is_deleted.is_(False),
            VisShopBannerPatrol.is_online.is_(True),
        )
        if req.channel_code:
            banner_stmt = banner_stmt.where(VisShopBannerPatrol.channel_code == req.channel_code)
        online_banners = (
            await session.execute(banner_stmt.order_by(VisShopBannerPatrol.id.asc()))
        ).scalars().all()
        banner_scanned_cnt = len(online_banners)
        banner_spu_ids = [b.expected_spu_id for b in online_banners if b.expected_spu_id]
        banner_spu_map: dict[int, ProdSpuMaster] = {}
        if banner_spu_ids:
            b_spus = (
                await session.execute(
                    select(ProdSpuMaster).where(
                        ProdSpuMaster.id.in_(banner_spu_ids),
                        ProdSpuMaster.is_deleted.is_(False),
                    )
                )
            ).scalars().all()
            banner_spu_map = {s.id: s for s in b_spus}

        for banner in online_banners:
            b_reasons: list[str] = []
            b_spu = banner_spu_map.get(banner.expected_spu_id) if banner.expected_spu_id else None
            if banner.patrol_result in ("DEAD_LINK", "TARGET_MISMATCH"):
                b_reasons.append(f"展位 {banner.slot_code} 跳转链接巡检异常({banner.patrol_result})")
            elif banner.last_http_status >= 400:
                b_reasons.append(
                    f"展位 {banner.slot_code} 跳转链接返回异常状态码 HTTP {banner.last_http_status}"
                )
            elif not banner.target_jump_url.startswith(("http://", "https://")):
                b_reasons.append(f"展位 {banner.slot_code} 跳转链接格式非法")
            if b_spu is not None and (
                b_spu.promotion_paused or b_spu.master_status in ("ARCHIVED", "DRAFT")
            ):
                b_reasons.append(
                    f"展位 {banner.slot_code} 目标款 {b_spu.spu_code} 当前已停推或未生效"
                    f"({b_spu.master_status}/paused={b_spu.promotion_paused})"
                )
            if b_reasons:
                await _record_hit(
                    rule_code="CHK-017",
                    severity="MEDIUM",
                    scope="BANNER_LINK",
                    spu_code=b_spu.spu_code if b_spu else banner.slot_code,
                    channel_code=banner.channel_code,
                    evidence_snippet="；".join(b_reasons),
                    matched_terms=[banner.slot_code],
                    suggested_fix="通知视觉装修岗核实并修复首页海报跳转链接与落地商品页",
                    assignee_id=int(banner.updated_by or banner.created_by) or actor_id,
                )

    for target in target_list:
        t_spu_code = target.spu_code.strip().upper() if target.spu_code else None
        spu = spu_by_code.get(t_spu_code) if t_spu_code else None
        assignee = target.assignee_user_id or (int(spu.updated_by or spu.created_by) if spu else 0) or actor_id

        # --------------------------------------------------------------
        # Scope 1: MAIN_IMG -> CHK-018 (HIGH, 视觉主管+总经理)
        # --------------------------------------------------------------
        if "MAIN_IMG" in scopes:
            img_reasons: list[str] = []
            img_terms: list[str] = []
            img_fixes: list[str] = []

            if target.main_img_text_coverage_pct is not None and target.main_img_text_coverage_pct > max_text_cov:
                img_reasons.append(
                    f"主图促销文字覆盖占比 {target.main_img_text_coverage_pct}% 超过平台牛皮癣阈值 {max_text_cov}%"
                )
                img_terms.append(f"文字占比{target.main_img_text_coverage_pct}%")
                img_fixes.append(f"精简主图文字贴片，将文字面积压降至 {max_text_cov}% 以内并重传纯净主图")

            if target.main_img_ocr_text:
                m_terms, m_sugg, m_repl = _scan_text_forbidden_terms(
                    target.main_img_ocr_text,
                    include_live_risk=True,
                    trademark_whitelist=req.trademark_whitelist,
                )
                if m_terms:
                    img_reasons.append(f"主图OCR命中广告法极限/违禁词: {', '.join(m_terms)}")
                    img_terms.extend(m_terms)
                    img_fixes.extend(m_sugg)
            else:
                m_repl = {}

            if img_reasons:
                await _record_hit(
                    rule_code="CHK-018",
                    severity="HIGH",
                    scope="MAIN_IMG",
                    spu_code=t_spu_code,
                    channel_code=target.channel_code,
                    evidence_snippet="；".join(img_reasons),
                    matched_terms=img_terms,
                    replacements=m_repl,
                    suggested_fix="；".join(img_fixes) or "下架违规主图并更换纯净实拍图复核",
                    assignee_id=assignee,
                )

        # --------------------------------------------------------------
        # Scope 2: SIZE_TABLE -> CHK-019 (LOW, 视觉主管)
        # --------------------------------------------------------------
        if "SIZE_TABLE" in scopes and spu is not None:
            spu_skus = skus_by_spu_id.get(spu.id, [])
            active_sizes = sorted({s.size_code.strip().upper() for s in spu_skus})
            size_issues: list[str] = []
            missing_items: list[str] = []

            if target.detail_size_table_sizes is not None:
                ocr_sizes = {s.strip().upper() for s in target.detail_size_table_sizes if s.strip()}
                missing_sz = [sz for sz in active_sizes if sz not in ocr_sizes]
                if missing_sz:
                    size_issues.append(
                        f"详情页尺码表缺少在售SKU尺码档位: {', '.join(missing_sz)}"
                    )
                    missing_items.extend(missing_sz)

            if target.detail_size_dimensions is not None:
                provided_dims = {d.strip() for d in target.detail_size_dimensions if d.strip()}
                for cat_kw, req_dims in _REQUIRED_CATEGORY_DIMENSIONS.items():
                    if cat_kw in spu.category_path:
                        missing_dims = [d for d in req_dims if d not in provided_dims]
                        if missing_dims:
                            size_issues.append(
                                f"品类[{spu.category_path}]详情尺码表缺少必填测量项: {', '.join(missing_dims)}"
                            )
                            missing_items.extend(missing_dims)
                        break

            if size_issues:
                await _record_hit(
                    rule_code="CHK-019",
                    severity="LOW",
                    scope="SIZE_TABLE",
                    spu_code=t_spu_code,
                    channel_code=target.channel_code,
                    evidence_snippet="；".join(size_issues),
                    matched_terms=missing_items,
                    suggested_fix="详情设计补录完整尺码档位与品类必填测量维度并重新切片上传",
                    assignee_id=assignee,
                )

        # --------------------------------------------------------------
        # Scope 3: FABRIC_HANGTAG -> CHK-021 (HIGH, 总经理+合规 — Walkthrough Path 1!)
        # --------------------------------------------------------------
        if "FABRIC_HANGTAG" in scopes and spu is not None:
            hangtag_issues: list[str] = []
            matched_fibers: list[str] = []

            if not spu.fabric_composition_json:
                hangtag_issues.append("商品主数据尚未锁定吊牌实测成分，无法验证防打假一致性")
            elif target.detail_fabric_text and target.detail_fabric_text.strip():
                detail_txt = target.detail_fabric_text.strip()
                # Check 1: title/copy anti-fraud (catches "100%纯羊毛" vs 85%绵羊毛+15%桑蚕丝)
                title_chk = validate_composition_and_title(
                    fabric_composition=list(spu.fabric_composition_json),
                    standard_title=detail_txt,
                )
                if title_chk.unverified_material_words:
                    hangtag_issues.append(
                        "详情页材质表述与吊牌成分不符（含夸大/未验证材质词: "
                        + ", ".join(title_chk.unverified_material_words)
                        + "）"
                    )
                    matched_fibers.extend(title_chk.unverified_material_words)

                # Check 2: structured OCR percentage comparison
                parsed_detail = parse_hangtag_composition_text(detail_txt)
                if parsed_detail:
                    ocr_diffs = compare_ocr_with_entered_composition(
                        parsed_detail,
                        list(spu.fabric_composition_json),
                    )
                    for diff_msg in ocr_diffs:
                        if diff_msg not in hangtag_issues:
                            hangtag_issues.append(diff_msg)

            if hangtag_issues:
                await _record_hit(
                    rule_code="CHK-021",
                    severity="HIGH",
                    scope="FABRIC_HANGTAG",
                    spu_code=t_spu_code,
                    channel_code=target.channel_code,
                    evidence_snippet="；".join(hangtag_issues),
                    matched_terms=matched_fibers or ["成分与吊牌不一致"],
                    suggested_fix="立即修正详情页成分描述与吊牌实拍图逐字逐比例一致，上传改前改后全屏留痕截图提交主管+合规双复核",
                    assignee_id=assignee,
                )

        # --------------------------------------------------------------
        # Scope 4: LIVE_SCRIPT -> CHK-011 (HIGH, 总经理+合规)
        # --------------------------------------------------------------
        if "LIVE_SCRIPT" in scopes and target.live_script_text and target.live_script_text.strip():
            script_txt = target.live_script_text.strip()
            s_terms, s_sugg, s_repl = _scan_text_forbidden_terms(
                script_txt,
                include_live_risk=True,
                trademark_whitelist=req.trademark_whitelist,
            )
            if spu is not None and spu.fabric_composition_json:
                comp_chk = validate_composition_and_title(
                    fabric_composition=list(spu.fabric_composition_json),
                    standard_title=script_txt,
                )
                for um in comp_chk.unverified_material_words:
                    if um not in s_terms:
                        s_terms.append(um)
                        s_repl[um] = "以吊牌实测成分为准"
                        s_sugg.append(f"删除直播手卡中与吊牌不符的材质词「{um}」")

            if s_terms:
                await _record_hit(
                    rule_code="CHK-011",
                    severity="HIGH",
                    scope="LIVE_SCRIPT",
                    spu_code=t_spu_code,
                    channel_code=target.channel_code,
                    evidence_snippet=f"直播话术/页面文案命中高危违规表达: {', '.join(s_terms)}",
                    matched_terms=s_terms,
                    replacements=s_repl,
                    suggested_fix="；".join(s_sugg) or "立即替换违规话术并提交合规专员复核",
                    assignee_id=assignee,
                )

    sanitized_text: str | None = None
    if req.scan_text and req.scan_text.strip():
        cleaned_out = req.scan_text.strip()
        all_repls: dict[str, str] = {}
        for h in hit_details:
            all_repls.update(h.replacements)
        for bad_term, safe_word in sorted(all_repls.items(), key=lambda kv: -len(kv[0])):
            cleaned_out = cleaned_out.replace(bad_term, safe_word)
        sanitized_text = cleaned_out

    total_scanned = len(target_list) + banner_scanned_cnt
    audit_id: int | None = None
    if not req.dry_run:
        await session.flush()
        audit_row = await write_audit_log(
            session,
            module_code="M03_COMPLIANCE_PATROL",
            action_code="COMPLIANCE_PATROL_SCAN",
            entity_type="gov_alert_ticket",
            entity_id=job_id[:64],
            before_snapshot={},
            after_snapshot={
                "job_id": job_id,
                "scopes": list(req.scan_scopes),
                "scanned_cnt": total_scanned,
                "hit_summary": {"HIGH": high_cnt, "MEDIUM": medium_cnt, "LOW": low_cnt},
                "tickets": [h.ticket_no for h in hit_details if h.ticket_no],
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            operator_name_role="JOB-008(SYSTEM)" if user_ctx is None else None,
            client_ip=client_ip,
            flush=True,
        )
        audit_id = audit_row.id
        await session.commit()

    return PatrolScanResponse(
        job_id=job_id,
        dry_run=req.dry_run,
        scanned_cnt=total_scanned,
        hit_summary=PatrolHitSummary(HIGH=high_cnt, MEDIUM=medium_cnt, LOW=low_cnt),
        hit_details=hit_details,
        sanitized_text=sanitized_text,
        audit_log_id=audit_id,
        operated_at=to_shanghai_iso(current),
    )
