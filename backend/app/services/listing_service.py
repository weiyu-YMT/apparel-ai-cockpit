"""Business services for API-020 (4-channel drafts), API-021 (12+4 dual precheck) & API-022 (publish/patrol).

Implements REQ-024, REQ-025, REQ-034, REQ-035, RULE-021, RULE-022, and TC-020:
- API-020: Builds zero-cost pit-mapped drafts across DOUYIN/TMALL/WECHAT_VIDEO/XIAOHONGSHU only
  when SPU is VALIDATED_ACTIVE, promotion_paused=False, and vis_asset_package is COMPLETE (42215).
- API-021: Executes deterministic 12-item attribute check (CHK-003 -> 运营主管+总经理) + 4-item
  VisualPrecheckEngine QA (CHK-025 -> 视觉主管) wrapped in strict 10s circuit breaker (degrades to
  4-item manual checklist with fallback_error_code=50301, or raises 503/50301 when strict).
  Honors Settings.INTERCEPT_OBSERVATION_ONLY (SW-007) and Visual Head/GM logged OCR exemption.
- API-022: Splits ready drafts into Excel/OpenAPI pit-mapped 《上架完成清单》 (zero cost columns,
  invalidating CS Redis cache) vs 《异常拦截清单》 (42216 when 0 ready or strict mode); PATROL_BYPASS
  catches unverified online listings -> CHK-027 (视觉主管).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.ecom_adapter import (
    EcomDualChannelAdapter,
    EcomPublishRow,
    ExcelEcomDriver,
)
from app.ai_engine.visual_precheck import (
    VisualPrecheckEngine,
    VisualPrecheckInput,
)
from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.config import Settings, get_settings
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import RoleCode, UserContext, record_security_audit
from app.models.channel import OpsChannelListing
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.visual import VisAssetPackage
from app.rules.alert_engine import AlertEngine
from app.rules.rule_loader import RuleLoader
from app.schemas.common import quantize_money, to_shanghai_iso
from app.schemas.visual_listing import (
    AttrCheckItemResult,
    BypassPatrolFinding,
    CreatedDraftItem,
    InterceptedListingItem,
    ListingBatchPublishRequest,
    ListingBatchPublishResponse,
    ListingChannelCode,
    ListingDetailItem,
    ListingDraftGenerateRequest,
    ListingDraftGenerateResponse,
    ListingLifecycleStatus,
    ListingListResponse,
    ListingPatchRequest,
    ListingPrecheckItemResult,
    ListingPrecheckRequest,
    ListingPrecheckResponse,
    ListingSummaryItem,
    ListingTabCounts,
    PrecheckItemStatus,
    PublishedListingItem,
    SkippedSpuItem,
    VisualCheckItemResult,
    VisualCheckKey,
    VisualOverrideItem,
)
from app.services.cs_service import (
    _format_fabric_composition_summary,
    invalidate_cs_spu_card_cache,
)

VALID_CHANNELS: tuple[ListingChannelCode, ...] = (
    "DOUYIN",
    "TMALL",
    "WECHAT_VIDEO",
    "XIAOHONGSHU",
)
VALID_LISTING_STATUSES: frozenset[str] = frozenset(
    {"DRAFT", "AI_CHECKING", "INTERCEPTED", "READY_TO_PUBLISH", "PUBLISHED", "OFFLINE_RECTIFYING"}
)
VALID_CHECK_STATUSES: frozenset[str] = frozenset({"PENDING", "PASS", "INTERCEPTED"})

_DEFAULT_SHIP_TEMPLATES: dict[str, str] = {
    "DOUYIN": "TPL-DY-STD-48H",
    "TMALL": "TPL-TM-STD-48H",
    "WECHAT_VIDEO": "TPL-WV-STD-48H",
    "XIAOHONGSHU": "TPL-XHS-STD-48H",
}

_CHANNEL_URL_PREFIX: dict[str, str] = {
    "DOUYIN": "https://haohuo.jinritemai.com/ecommerce/trade/detail/index.html?id=",
    "TMALL": "https://detail.tmall.com/item.htm?id=",
    "WECHAT_VIDEO": "https://channels.weixin.qq.com/shop/goods/",
    "XIAOHONGSHU": "https://www.xiaohongshu.com/goods-detail/",
}

_CHANNEL_TITLE_MAX_LEN: dict[str, int] = {
    "DOUYIN": 60,
    "TMALL": 60,
    "WECHAT_VIDEO": 60,
    "XIAOHONGSHU": 60,
}


def _first_asset_url(assets: list[Any]) -> str:
    for item in assets:
        if isinstance(item, dict) and item.get("url"):
            return str(item["url"])
        if isinstance(item, str) and item.strip():
            return item.strip()
    return ""


def _check_pkg_visual_fidelity_gate(pkg: VisAssetPackage) -> str | None:
    """P1-03 hard cross-module gate: require APPROVED color audit and no SSIM circuit break."""
    bench = pkg.lighting_benchmark_json if isinstance(pkg.lighting_benchmark_json, dict) else {}
    wb_meta = bench.get("white_bg_pipeline_meta")
    if isinstance(wb_meta, dict) and bool(wb_meta.get("ssim_circuit_broken")):
        return (
            "视觉白底图触发高频纹理 SSIM 熔断(ssim_circuit_broken=TRUE)，已转人工设计师精修，"
            "禁止流转四渠道上架"
        )
    if pkg.color_audit_status != "APPROVED":
        if pkg.color_audit_status == "REJECTED_RED_ALERT":
            return (
                "关联视觉素材包色差/保真审核处于红灯驳回态(REJECTED_RED_ALERT)，"
                "禁止生成草稿、预检放行或发布上架"
            )
        return (
            f"关联视觉素材包尚未通过色差保真审核(color_audit_status={pkg.color_audit_status}，"
            "须经 API-019 审核为 APPROVED 后方可上架)"
        )
    return None


def _first_white_bg_url(white_bg: dict[str, Any]) -> str:
    for val in white_bg.values():
        if isinstance(val, dict) and val.get("url"):
            return str(val["url"])
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _build_default_pit_payload(
    *,
    spu: ProdSpuMaster,
    skus: list[ProdSkuMaster],
    pkg: VisAssetPackage,
    channel_code: str,
    override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble zero-cost channel pit-mapping & 12-attribute draft payload (RULE-036 safe!)."""
    sku_rows = [
        {
            "sku_code": s.sku_code,
            "skc_color_code": s.skc_color_code,
            "color_name": s.color_name,
            "size_code": s.size_code,
            "tag_orig_price": str(quantize_money(s.tag_orig_price)),
            "daily_sell_price": str(quantize_money(s.daily_sell_price)),
        }
        for s in skus
    ]
    payload: dict[str, Any] = {
        "channel_code": channel_code,
        "spu_code": spu.spu_code,
        "category_path": spu.category_path,
        "origin_type": spu.origin_type,
        "exec_standard": spu.exec_standard,
        "safety_category": spu.safety_category,
        "skus": sku_rows,
        "fabric_composition_json": list(spu.fabric_composition_json or []),
        "size_table_json": dict(spu.size_table_json or {}),
        "qc_report_url": spu.qc_report_url or "",
        "customs_decl_url": spu.customs_decl_url or "",
        "default_ship_window": spu.default_ship_window,
        "ship_template_id": _DEFAULT_SHIP_TEMPLATES.get(channel_code, "TPL-STD-48H"),
        "pit_slots": {
            "slot_1_main_1x1": _first_asset_url(list(pkg.main_1x1_urls_json or [])),
            "slot_2_main_3x4": _first_asset_url(list(pkg.main_3x4_urls_json or [])),
            "slot_5_white_bg": _first_white_bg_url(dict(pkg.white_bg_urls_json or {})),
            "skc_color_imgs": dict(pkg.skc_color_imgs_json or {}),
            "detail_slices": list(pkg.detail_slices_json or []),
        },
    }
    if override:
        for k, v in override.items():
            # Strip cost/supplier fields defensively even if someone tries to inject them
            if any(tok in str(k).lower() for tok in ("cost", "settlement", "supplier")):
                continue
            if k == "skc_color_imgs" and isinstance(v, dict):
                payload["pit_slots"]["skc_color_imgs"] = v
            elif k == "pit_slots" and isinstance(v, dict):
                payload["pit_slots"].update(v)
            else:
                payload[k] = v
    return payload


def _parse_dec(val: Any) -> Decimal | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return quantize_money(Decimal(str(val)))
    except (InvalidOperation, ValueError):
        return None


def _evaluate_12_attributes(
    *,
    spu: ProdSpuMaster,
    skus: list[ProdSkuMaster],
    payload: dict[str, Any],
) -> tuple[bool, list[AttrCheckItemResult], list[str]]:
    """Run exact 12-item full-listing attribute check (REQ-035 / RULE-022 / CHK-003)."""
    items: list[AttrCheckItemResult] = []
    failed_labels: list[str] = []

    def _rec(
        key: str,
        label: str,
        passed: bool,
        detail: str,
        *,
        exempt: bool = False,
    ) -> None:
        st = "EXEMPT_DOMESTIC" if exempt else ("PASS" if passed else "FAIL")
        items.append(
            AttrCheckItemResult(key=key, label=label, passed=passed, status=st, detail=detail)
        )
        if not passed:
            failed_labels.append(f"{label}: {detail}")

    draft_skus_raw = payload.get("skus")
    draft_skus: list[dict[str, Any]] = (
        [x for x in draft_skus_raw if isinstance(x, dict)]
        if isinstance(draft_skus_raw, list)
        else []
    )
    draft_by_code = {str(s.get("sku_code", "")).strip().upper(): s for s in draft_skus}
    master_by_code = {s.sku_code: s for s in skus}

    # 1. Category
    draft_cat = str(payload.get("category_path") or "").strip()
    cat_ok = bool(draft_cat) and draft_cat == spu.category_path.strip()
    _rec(
        "category",
        "①类目",
        cat_ok,
        "类目与主数据一致" if cat_ok else f"草稿类目({draft_cat or '空'})与主数据({spu.category_path})不一致",
    )

    # 2. SKU-SKC mapping
    master_skcs = {s.skc_color_code for s in skus}
    draft_skcs = {str(s.get("skc_color_code", "")).strip() for s in draft_skus if s.get("skc_color_code")}
    skc_ok = (
        bool(master_by_code)
        and set(draft_by_code.keys()) == set(master_by_code.keys())
        and draft_skcs == master_skcs
    )
    _rec(
        "sku_skc",
        "②SKU-SKC",
        skc_ok,
        f"共 {len(skus)} 条 SKU/SKC 映射完整一致" if skc_ok else "草稿 SKU/SKC 集合与主数据不一致或缺失",
    )

    # 3. Colors
    master_colors = {s.color_name for s in skus}
    draft_colors = {str(s.get("color_name", "")).strip() for s in draft_skus if s.get("color_name")}
    color_ok = bool(master_colors) and draft_colors == master_colors
    color_detail = (
        "全部在售颜色与主数据一致"
        if color_ok
        else f"颜色不符(草稿={sorted(draft_colors)}, 主数据={sorted(master_colors)})"
    )
    _rec("color", "③颜色", color_ok, color_detail)

    # 4. Sizes
    master_sizes = {s.size_code for s in skus}
    draft_sizes = {str(s.get("size_code", "")).strip().upper() for s in draft_skus if s.get("size_code")}
    size_ok = bool(master_sizes) and draft_sizes == master_sizes
    size_detail = (
        "全部在售尺码与主数据一致"
        if size_ok
        else f"尺码不符(草稿={sorted(draft_sizes)}, 主数据={sorted(master_sizes)})"
    )
    _rec("size", "④尺码", size_ok, size_detail)

    # 5. Spu/Sku codes
    draft_spu_code = str(payload.get("spu_code") or "").strip().upper()
    code_ok = draft_spu_code == spu.spu_code and set(draft_by_code.keys()) == set(master_by_code.keys())
    _rec(
        "code",
        "⑤编码",
        code_ok,
        f"货号 {spu.spu_code} 与全部 SKU 编码一致" if code_ok else "草稿货号或 SKU 编码缺失/不匹配",
    )

    # 6. Prices (exact Decimal match against prod_sku_master daily_sell_price & tag_orig_price)
    price_diffs: list[str] = []
    for code, m_sku in master_by_code.items():
        d_sku = draft_by_code.get(code)
        if d_sku is None:
            price_diffs.append(f"缺SKU {code}")
            continue
        d_sell = _parse_dec(d_sku.get("daily_sell_price"))
        d_tag = _parse_dec(d_sku.get("tag_orig_price"))
        if d_sell != quantize_money(m_sku.daily_sell_price):
            price_diffs.append(f"{code} 售卖价({d_sell})!=主数据({quantize_money(m_sku.daily_sell_price)})")
        if d_tag != quantize_money(m_sku.tag_orig_price):
            price_diffs.append(f"{code} 吊牌价({d_tag})!=主数据({quantize_money(m_sku.tag_orig_price)})")
    price_ok = bool(master_by_code) and len(price_diffs) == 0
    _rec(
        "price",
        "⑥价格",
        price_ok,
        "SKU 吊牌价与日常售卖价 100% 对齐主数据" if price_ok else "；".join(price_diffs),
    )

    # 7. Fabric composition
    draft_comp = payload.get("fabric_composition_json")
    comp_ok = bool(spu.fabric_composition_json) and draft_comp == spu.fabric_composition_json
    _rec(
        "composition",
        "⑦成分",
        comp_ok,
        "吊牌面料成分与主数据 100% 一致" if comp_ok else "草稿面料成分缺失或与主数据吊牌成分不一致",
    )

    # 8. Size recommendation / chart covering active sizes
    draft_size_tbl = payload.get("size_table_json")
    size_tbl_ok = isinstance(draft_size_tbl, dict) and bool(draft_size_tbl)
    if size_tbl_ok and isinstance(draft_size_tbl, dict):
        tbl_sizes = draft_size_tbl.get("sizes")
        if isinstance(tbl_sizes, list) and tbl_sizes:
            covered = {str(s).strip().upper() for s in tbl_sizes}
            missing_sz = sorted(master_sizes - covered)
            if missing_sz:
                size_tbl_ok = False
                _rec(
                    "size_recommendation",
                    "⑧尺码推荐",
                    False,
                    f"尺码表漏列在售尺码: {', '.join(missing_sz)}",
                )
            else:
                _rec("size_recommendation", "⑧尺码推荐", True, "实测尺码表与尺码推荐完整覆盖全部在售尺码")
        else:
            _rec("size_recommendation", "⑧尺码推荐", True, "已挂接标准实测尺码表")
    else:
        _rec("size_recommendation", "⑧尺码推荐", False, "缺失实测尺码表与尺码推荐")

    # 9. QC report (TC-020 explicit defect!)
    draft_qc = str(payload.get("qc_report_url") or "").strip()
    qc_ok = bool(draft_qc)
    _rec(
        "qc_report",
        "⑨质检报告",
        qc_ok,
        "质检报告附件齐全" if qc_ok else "漏传商品质检报告(qc_report_url)",
    )

    # 10. Customs declaration (DOMESTIC auto-exempt; IMPORTED mandatory)
    if spu.origin_type == "DOMESTIC":
        _rec(
            "customs_declaration",
            "⑩报关单",
            True,
            "国产商品免检报关单",
            exempt=True,
        )
    else:
        draft_customs = str(payload.get("customs_decl_url") or "").strip()
        cust_ok = bool(draft_customs)
        _rec(
            "customs_declaration",
            "⑩报关单",
            cust_ok,
            "进口报关单齐全" if cust_ok else "进口商品漏传进口报关单(customs_decl_url)",
        )

    # 11. Ship window
    draft_window = str(payload.get("default_ship_window") or "").strip().upper()
    win_ok = draft_window in ("24H", "48H", "3D", "7D") and draft_window == spu.default_ship_window
    win_detail = (
        f"发货时效 {draft_window} 与主数据一致"
        if win_ok
        else f"发货时效({draft_window or '空'})与主数据({spu.default_ship_window})不一致"
    )
    _rec("ship_window", "⑪发货时间", win_ok, win_detail)

    # 12. Shipping template
    draft_tpl = str(payload.get("ship_template_id") or "").strip()
    tpl_ok = bool(draft_tpl)
    _rec(
        "ship_template",
        "⑫发货模板",
        tpl_ok,
        f"已绑定渠道发货模板 {draft_tpl}" if tpl_ok else "缺失目标渠道发货模板(ship_template_id)",
    )

    return len(failed_labels) == 0, items, failed_labels


def _listing_to_summary(row: OpsChannelListing, spu_name: str) -> ListingSummaryItem:
    attr_json = dict(row.attr_12_check_json or {})
    vis_json = dict(row.visual_4_precheck_json or {})
    patrol_json = dict(row.online_patrol_snapshot_json or {})
    failed_attrs = attr_json.get("failed_attrs")
    failed_vis = vis_json.get("failed_visual_items")
    tickets: list[str] = []
    for src in (attr_json.get("ticket_no"), vis_json.get("ticket_no")):
        if src and str(src) not in tickets:
            tickets.append(str(src))
    if isinstance(patrol_json.get("bypass_ticket_no"), str) and patrol_json["bypass_ticket_no"]:
        t = patrol_json["bypass_ticket_no"]
        if t not in tickets:
            tickets.append(t)

    chan: ListingChannelCode = (
        row.channel_code if row.channel_code in VALID_CHANNELS else "DOUYIN"
    )
    attr_st: PrecheckItemStatus = (
        row.attr_check_status  # type: ignore[assignment]
        if row.attr_check_status in VALID_CHECK_STATUSES
        else "PENDING"
    )
    vis_st: PrecheckItemStatus = (
        row.visual_precheck_status  # type: ignore[assignment]
        if row.visual_precheck_status in VALID_CHECK_STATUSES
        else "PENDING"
    )
    list_st: ListingLifecycleStatus = (
        row.listing_status  # type: ignore[assignment]
        if row.listing_status in VALID_LISTING_STATUSES
        else "DRAFT"
    )
    return ListingSummaryItem(
        id=row.id,
        spu_id=row.spu_id,
        spu_code=row.spu_code,
        spu_name=spu_name,
        asset_package_id=row.asset_package_id,
        channel_code=chan,
        shop_code=row.shop_code,
        channel_title=row.channel_title,
        attr_check_status=attr_st,
        visual_precheck_status=vis_st,
        listing_status=list_st,
        platform_item_id=row.platform_item_id,
        platform_item_url=row.platform_item_url,
        need_recheck=bool(patrol_json.get("need_recheck", False)),
        failed_attr_count=len(failed_attrs) if isinstance(failed_attrs, list) else 0,
        failed_visual_count=len(failed_vis) if isinstance(failed_vis, list) else 0,
        ticket_nos=tickets,
        version=row.version,
        created_at=to_shanghai_iso(row.created_at),
        updated_at=to_shanghai_iso(row.updated_at),
    )


async def list_channel_listings(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    channel_code: str | None = None,
    listing_status: str | None = None,
    attr_check_status: str | None = None,
    visual_precheck_status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> ListingListResponse:
    """Paginated channel listings with PAGE-009 5-tab counts."""
    base_rows = (
        await session.execute(
            select(OpsChannelListing, ProdSpuMaster.spu_name)
            .join(ProdSpuMaster, OpsChannelListing.spu_id == ProdSpuMaster.id)
            .where(
                OpsChannelListing.is_deleted.is_(False),
                ProdSpuMaster.is_deleted.is_(False),
            )
            .order_by(OpsChannelListing.updated_at.desc(), OpsChannelListing.id.desc())
        )
    ).all()

    tab_counts = ListingTabCounts(
        all=len(base_rows),
        pending_check=sum(
            1 for r, _ in base_rows if r.listing_status in ("DRAFT", "AI_CHECKING")
        ),
        intercepted=sum(1 for r, _ in base_rows if r.listing_status == "INTERCEPTED"),
        ready_to_publish=sum(1 for r, _ in base_rows if r.listing_status == "READY_TO_PUBLISH"),
        published=sum(1 for r, _ in base_rows if r.listing_status == "PUBLISHED"),
    )

    filtered: list[tuple[OpsChannelListing, str]] = [
        (r, str(nm)) for r, nm in base_rows
    ]
    if keyword and keyword.strip():
        kw = keyword.strip().lower()
        filtered = [
            (r, nm)
            for r, nm in filtered
            if kw in r.spu_code.lower()
            or kw in nm.lower()
            or kw in r.channel_title.lower()
            or (r.platform_item_id and kw in r.platform_item_id.lower())
        ]
    if channel_code is not None:
        ch = channel_code.strip().upper()
        if ch not in VALID_CHANNELS:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法渠道枚举: {channel_code}")
        filtered = [(r, nm) for r, nm in filtered if r.channel_code == ch]
    if listing_status is not None:
        st = listing_status.strip().upper()
        if st not in VALID_LISTING_STATUSES:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法上架状态枚举: {listing_status}")
        filtered = [(r, nm) for r, nm in filtered if r.listing_status == st]
    if attr_check_status is not None:
        ac = attr_check_status.strip().upper()
        if ac not in VALID_CHECK_STATUSES:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法属性核对状态: {attr_check_status}")
        filtered = [(r, nm) for r, nm in filtered if r.attr_check_status == ac]
    if visual_precheck_status is not None:
        vc = visual_precheck_status.strip().upper()
        if vc not in VALID_CHECK_STATUSES:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法视觉质检状态: {visual_precheck_status}")
        filtered = [(r, nm) for r, nm in filtered if r.visual_precheck_status == vc]

    total = len(filtered)
    page_slice = filtered[(page - 1) * page_size : page * page_size]
    records = [_listing_to_summary(r, nm) for r, nm in page_slice]
    return ListingListResponse(
        total=total,
        page=page,
        page_size=page_size,
        tab_counts=tab_counts,
        records=records,
    )


async def get_channel_listing_detail(
    session: AsyncSession,
    listing_id: int,
) -> ListingDetailItem:
    """Return single channel listing detail including 12-attr & 4-visual JSON reports."""
    row = (
        await session.execute(
            select(OpsChannelListing, ProdSpuMaster.spu_name)
            .join(ProdSpuMaster, OpsChannelListing.spu_id == ProdSpuMaster.id)
            .where(
                OpsChannelListing.id == listing_id,
                OpsChannelListing.is_deleted.is_(False),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).one_or_none()
    if row is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"渠道上架草稿不存在: listing_id={listing_id}",
            http_status=status.HTTP_404_NOT_FOUND,
        )
    listing, spu_name = row
    base = _listing_to_summary(listing, spu_name)
    return ListingDetailItem(
        **base.model_dump(),
        pit_mapping_payload_json=dict(listing.pit_mapping_payload_json or {}),
        attr_12_check_json=dict(listing.attr_12_check_json or {}),
        visual_4_precheck_json=dict(listing.visual_4_precheck_json or {}),
        online_patrol_snapshot_json=dict(listing.online_patrol_snapshot_json or {}),
    )


async def patch_channel_listing(
    session: AsyncSession,
    user_ctx: UserContext,
    listing_id: int,
    req: ListingPatchRequest,
    *,
    client_ip: str = "",
) -> ListingDetailItem:
    """Edit listing draft title/payload with optimistic lock (40901); resets precheck to PENDING."""
    row = (
        await session.execute(
            select(OpsChannelListing, ProdSpuMaster.spu_name)
            .join(ProdSpuMaster, OpsChannelListing.spu_id == ProdSpuMaster.id)
            .where(
                OpsChannelListing.id == listing_id,
                OpsChannelListing.is_deleted.is_(False),
            )
        )
    ).one_or_none()
    if row is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"渠道上架草稿不存在: listing_id={listing_id}",
            http_status=status.HTTP_404_NOT_FOUND,
        )
    listing, spu_name = row
    assert_version_match(
        listing,
        req.version,
        entity_type="ops_channel_listing",
        entity_id=str(listing.id),
    )

    before_snap = serialize_audit_snapshot(listing)
    merged_payload = dict(listing.pit_mapping_payload_json or {})
    if req.pit_mapping_payload_json:
        for k, v in req.pit_mapping_payload_json.items():
            if any(tok in str(k).lower() for tok in ("cost", "settlement", "supplier")):
                continue
            if k == "pit_slots" and isinstance(v, dict):
                slots = dict(merged_payload.get("pit_slots") or {})
                slots.update(v)
                merged_payload["pit_slots"] = slots
            else:
                merged_payload[k] = v

    update_vals: dict[str, Any] = {
        "pit_mapping_payload_json": merged_payload,
        "attr_check_status": "PENDING",
        "visual_precheck_status": "PENDING",
        "listing_status": "DRAFT",
    }
    if req.channel_title is not None:
        update_vals["channel_title"] = req.channel_title.strip()

    updated = await update_with_version(
        session,
        OpsChannelListing,
        entity_id=listing.id,
        expected_version=req.version,
        values=update_vals,
        updated_by=user_ctx.user_id,
    )
    assert updated is not None

    await write_audit_log(
        session,
        module_code="M04_CHANNEL_LISTING",
        action_code="LISTING_DRAFT_UPDATED",
        entity_type="ops_channel_listing",
        entity_id=str(updated.id),
        before_snapshot=before_snap,
        after_snapshot=serialize_audit_snapshot(updated),
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    base = _listing_to_summary(updated, spu_name)
    return ListingDetailItem(
        **base.model_dump(),
        pit_mapping_payload_json=dict(updated.pit_mapping_payload_json or {}),
        attr_12_check_json=dict(updated.attr_12_check_json or {}),
        visual_4_precheck_json=dict(updated.visual_4_precheck_json or {}),
        online_patrol_snapshot_json=dict(updated.online_patrol_snapshot_json or {}),
    )


async def batch_generate_listing_drafts(
    session: AsyncSession,
    user_ctx: UserContext,
    req: ListingDraftGenerateRequest,
    *,
    client_ip: str = "",
) -> ListingDraftGenerateResponse:
    """API-020: Generate 4-channel listing drafts from active SPU + COMPLETE visual package."""
    norm_codes = list(dict.fromkeys(c.strip().upper() for c in req.spu_codes if c and c.strip()))
    if not norm_codes:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "必须指定至少 1 个 spu_code")

    channels = list(dict.fromkeys(req.target_channels))
    shop_code = req.shop_code.strip()

    spus = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code.in_(norm_codes),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    spu_by_code = {s.spu_code: s for s in spus}
    spu_ids = [s.id for s in spus]

    skus_by_spu: dict[int, list[ProdSkuMaster]] = {sid: [] for sid in spu_ids}
    if spu_ids:
        sku_rows = (
            await session.execute(
                select(ProdSkuMaster)
                .where(
                    ProdSkuMaster.spu_id.in_(spu_ids),
                    ProdSkuMaster.is_deleted.is_(False),
                )
                .order_by(ProdSkuMaster.id.asc())
            )
        ).scalars().all()
        for sku in sku_rows:
            skus_by_spu[sku.spu_id].append(sku)

    pkg_by_spu: dict[int, VisAssetPackage] = {}
    if spu_ids:
        pkg_rows = (
            await session.execute(
                select(VisAssetPackage)
                .where(
                    VisAssetPackage.spu_id.in_(spu_ids),
                    VisAssetPackage.is_deleted.is_(False),
                    VisAssetPackage.is_current.is_(True),
                )
                .order_by(VisAssetPackage.package_version.desc())
            )
        ).scalars().all()
        for p in pkg_rows:
            pkg_by_spu.setdefault(p.spu_id, p)

    eligible: list[tuple[ProdSpuMaster, list[ProdSkuMaster], VisAssetPackage]] = []
    skipped: list[SkippedSpuItem] = []

    has_color_fidelity_block = False
    for code in norm_codes:
        spu = spu_by_code.get(code)
        if spu is None:
            skipped.append(SkippedSpuItem(spu_code=code, reason="商品主数据不存在"))
            continue
        if spu.master_status != "VALIDATED_ACTIVE":
            skipped.append(
                SkippedSpuItem(
                    spu_code=code,
                    reason=f"商品主数据未生效(master_status={spu.master_status})",
                )
            )
            continue
        if spu.promotion_paused:
            skipped.append(
                SkippedSpuItem(
                    spu_code=code,
                    reason="商品处于ERP异常暂停推广态(promotion_paused=TRUE)，禁止生成上架草稿",
                )
            )
            continue
        pkg = pkg_by_spu.get(spu.id)
        if pkg is None or pkg.package_complete_status != "COMPLETE":
            skipped.append(
                SkippedSpuItem(
                    spu_code=code,
                    reason="视觉素材五槽位未齐套(INCOMPLETE)，禁止生成四渠道上架草稿",
                )
            )
            continue
        fidelity_block = _check_pkg_visual_fidelity_gate(pkg)
        if fidelity_block is not None:
            has_color_fidelity_block = True
            skipped.append(SkippedSpuItem(spu_code=code, reason=fidelity_block))
            continue
        eligible.append((spu, skus_by_spu.get(spu.id, []), pkg))

    if (req.strict_all_valid and skipped) or (not eligible and skipped):
        if has_color_fidelity_block:
            raise BizError(
                ErrorCode.DELTA_E_EXCEEDED_WITHOUT_APPROVAL,
                "关联视觉素材包未通过色差保真审核或已触发纹理 SSIM 熔断，禁止生成上架草稿",
                data={"skipped_spus": [s.model_dump() for s in skipped]},
            )
        raise BizError(
            ErrorCode.LISTING_PRECONDITION_UNMET,
            "商品处于ERP异常暂停推广态或素材未齐套",
            data={"skipped_spus": [s.model_dump() for s in skipped]},
        )

    created_drafts: list[CreatedDraftItem] = []
    for spu, skus, pkg in eligible:
        existing_map: dict[str, OpsChannelListing] = {
            r.channel_code: r
            for r in (
                await session.execute(
                    select(OpsChannelListing).where(
                        OpsChannelListing.spu_id == spu.id,
                        OpsChannelListing.shop_code == shop_code,
                        OpsChannelListing.is_deleted.is_(False),
                    )
                )
            )
            .scalars()
            .all()
        }

        for ch in channels:
            override = req.channel_overrides.get(ch)
            base_title = (
                str(override.get("channel_title")).strip()
                if (isinstance(override, dict) and override.get("channel_title"))
                else (spu.standard_title or spu.spu_name)
            )
            max_len = _CHANNEL_TITLE_MAX_LEN.get(ch, 60)
            adapted_title = base_title[:max_len]
            pit_payload = _build_default_pit_payload(
                spu=spu,
                skus=skus,
                pkg=pkg,
                channel_code=ch,
                override=override if isinstance(override, dict) else None,
            )

            existing = existing_map.get(ch)
            if existing is None:
                draft = OpsChannelListing(
                    spu_id=spu.id,
                    spu_code=spu.spu_code,
                    asset_package_id=pkg.id,
                    channel_code=ch,
                    shop_code=shop_code,
                    channel_title=adapted_title,
                    pit_mapping_payload_json=pit_payload,
                    attr_12_check_json={},
                    attr_check_status="PENDING",
                    visual_4_precheck_json={},
                    visual_precheck_status="PENDING",
                    listing_status="DRAFT",
                    created_by=user_ctx.user_id,
                    updated_by=user_ctx.user_id,
                )
                session.add(draft)
                await session.flush()
                saved = draft
            else:
                updated = await update_with_version(
                    session,
                    OpsChannelListing,
                    entity_id=existing.id,
                    expected_version=existing.version,
                    values={
                        "asset_package_id": pkg.id,
                        "channel_title": adapted_title,
                        "pit_mapping_payload_json": pit_payload,
                        "attr_check_status": "PENDING",
                        "visual_precheck_status": "PENDING",
                        "listing_status": "DRAFT",
                    },
                    updated_by=user_ctx.user_id,
                )
                assert updated is not None
                saved = updated

            created_drafts.append(
                CreatedDraftItem(
                    listing_id=saved.id,
                    spu_code=spu.spu_code,
                    channel_code=ch,
                    shop_code=shop_code,
                    channel_title=saved.channel_title,
                    draft_status="DRAFT",
                    asset_package_id=pkg.id,
                    version=saved.version,
                )
            )

    audit_row = await write_audit_log(
        session,
        module_code="M04_CHANNEL_LISTING",
        action_code="LISTING_DRAFTS_GENERATED",
        entity_type="ops_channel_listing",
        entity_id=",".join(norm_codes[:5])[:64],
        before_snapshot={},
        after_snapshot={
            "created_count": len(created_drafts),
            "skipped_count": len(skipped),
            "channels": channels,
            "created_ids": [d.listing_id for d in created_drafts],
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return ListingDraftGenerateResponse(
        created_drafts=created_drafts,
        skipped_spus=skipped,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(datetime.now(SHANGHAI_TZ)),
    )


def _can_exempt_visual_ocr(user_ctx: UserContext) -> bool:
    roles = set(user_ctx.roles)
    if RoleCode.ROLE_GM.value in roles:
        return True
    return RoleCode.ROLE_DEPT_HEAD.value in roles and user_ctx.dept_code == "VISUAL"


async def run_listing_precheck(
    session: AsyncSession,
    user_ctx: UserContext,
    req: ListingPrecheckRequest,
    *,
    client_ip: str = "",
    visual_engine: VisualPrecheckEngine | None = None,
    settings: Settings | None = None,
) -> ListingPrecheckResponse:
    """API-021: Execute 12-item attribute check (CHK-003) + 4-item visual AI QA (CHK-025)."""
    cfg = settings or get_settings()
    observation_only = bool(cfg.INTERCEPT_OBSERVATION_ONLY)
    engine = visual_engine if visual_engine is not None else VisualPrecheckEngine(settings=cfg)

    # Enforce Visual Dept Head / GM RBAC on any logged OCR false-positive exemption
    overrides_by_key: dict[tuple[int, str], VisualOverrideItem] = {}
    if req.manual_overrides:
        if not _can_exempt_visual_ocr(user_ctx):
            await record_security_audit(
                session,
                action_code="RBAC_FORBIDDEN",
                entity_type="ops_channel_listing",
                entity_id=",".join(str(o.listing_id) for o in req.manual_overrides[:5]),
                user_ctx=user_ctx,
                detail={
                    "reason": "only_visual_head_or_gm_can_exempt_visual_precheck",
                    "actual_roles": list(user_ctx.roles),
                    "dept_code": user_ctx.dept_code,
                },
                client_ip=client_ip,
            )
            raise BizError(
                ErrorCode.RBAC_FORBIDDEN,
                "仅视觉主管(ROLE_DEPT_HEAD/VISUAL)或总经理(ROLE_GM)可对视觉质检误报执行留痕复核豁免",
            )
        for ov in req.manual_overrides:
            overrides_by_key[(ov.listing_id, ov.check_key)] = ov

    unique_ids = list(dict.fromkeys(req.listing_ids))
    rows = (
        await session.execute(
            select(OpsChannelListing, ProdSpuMaster, VisAssetPackage)
            .join(ProdSpuMaster, OpsChannelListing.spu_id == ProdSpuMaster.id)
            .join(VisAssetPackage, OpsChannelListing.asset_package_id == VisAssetPackage.id)
            .where(
                OpsChannelListing.id.in_(unique_ids),
                OpsChannelListing.is_deleted.is_(False),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).all()
    row_by_id = {int(lst.id): (lst, spu, pkg) for lst, spu, pkg in rows}
    missing_ids = [lid for lid in unique_ids if lid not in row_by_id]
    if missing_ids:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"渠道上架草稿不存在: {missing_ids}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    spu_ids = sorted({int(spu.id) for _, spu, _ in rows})
    skus_by_spu: dict[int, list[ProdSkuMaster]] = {sid: [] for sid in spu_ids}
    all_skus = (
        await session.execute(
            select(ProdSkuMaster)
            .where(ProdSkuMaster.spu_id.in_(spu_ids), ProdSkuMaster.is_deleted.is_(False))
            .order_by(ProdSkuMaster.id.asc())
        )
    ).scalars().all()
    for sku in all_skus:
        skus_by_spu[sku.spu_id].append(sku)

    vis_rule = await RuleLoader.get_rule(session, "CHK-025")
    max_hue_diff = vis_rule.get_int("max_hue_diff", 25) if vis_rule else 25
    max_img_kb = vis_rule.get_int("max_image_size_kb", 5120) if vis_rule else 5120

    now = datetime.now(SHANGHAI_TZ)
    now_iso = to_shanghai_iso(now)
    results: list[ListingPrecheckItemResult] = []
    ready_cnt = 0
    intercepted_cnt = 0
    degraded_cnt = 0

    for lid in unique_ids:
        listing, spu, pkg = row_by_id[lid]
        fidelity_block = _check_pkg_visual_fidelity_gate(pkg)
        if fidelity_block is not None:
            raise BizError(
                ErrorCode.DELTA_E_EXCEEDED_WITHOUT_APPROVAL,
                f"{spu.spu_code}({listing.channel_code}) {fidelity_block}",
                data={
                    "listing_id": listing.id,
                    "spu_code": spu.spu_code,
                    "color_audit_status": pkg.color_audit_status,
                },
            )
        spu_skus = skus_by_spu.get(spu.id, [])
        payload = dict(listing.pit_mapping_payload_json or {})
        pit_slots = dict(payload.get("pit_slots") or {})

        # --------------------------------------------------------------
        # Gate 1: 12-Item Full-Listing Attribute Check (CHK-003)
        # --------------------------------------------------------------
        attr_passed, attr_items, failed_attrs = _evaluate_12_attributes(
            spu=spu,
            skus=spu_skus,
            payload=payload,
        )
        ticket_nos: list[str] = []
        attr_ticket_no: str | None = None
        if not attr_passed:
            alert_attr = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-003",
                target_entity_type="CHANNEL_LISTING",
                target_entity_key=f"{spu.spu_code}:{listing.channel_code}:{listing.shop_code}",
                error_summary=(
                    f"{spu.spu_code}({listing.channel_code}) 整链接12项属性核对未通过："
                    + "；".join(failed_attrs[:4])
                ),
                assignee_user_id=user_ctx.user_id,
                ai_evidence_snapshot={
                    "listing_id": listing.id,
                    "spu_code": spu.spu_code,
                    "channel_code": listing.channel_code,
                    "failed_attrs": failed_attrs,
                },
                actor_user_id=user_ctx.user_id,
                now=now,
            )
            attr_ticket_no = alert_attr.ticket_no
            ticket_nos.append(alert_attr.ticket_no)

        # --------------------------------------------------------------
        # Gate 2: 4-Item Visual AI QA with strict 10s breaker (CHK-025)
        # --------------------------------------------------------------
        sku_color_map = {s.skc_color_code: s.color_name for s in spu_skus}
        raw_pit_skc = pit_slots.get("skc_color_imgs")
        skc_imgs_for_check = (
            dict(raw_pit_skc)
            if isinstance(raw_pit_skc, dict)
            else dict(pkg.skc_color_imgs_json or {})
        )
        vis_input = VisualPrecheckInput(
            spu_code=spu.spu_code,
            channel_code=listing.channel_code,
            fabric_composition_json=list(spu.fabric_composition_json or []),
            sku_color_map=sku_color_map,
            main_1x1_assets=list(pkg.main_1x1_urls_json or []),
            main_3x4_assets=list(pkg.main_3x4_urls_json or []),
            white_bg_assets=dict(pkg.white_bg_urls_json or {}),
            skc_color_imgs=skc_imgs_for_check,
            detail_slices=list(pkg.detail_slices_json or []),
            max_hue_diff=max_hue_diff,
            max_image_size_kb=max_img_kb,
        )
        vis_outcome = await engine.run_four_checks(vis_input)

        if vis_outcome.degraded_to_manual and req.strict_ai_required:
            err_listing_id = int(listing.id)
            err_spu_code = str(spu.spu_code)
            await session.rollback()
            raise BizError(
                ErrorCode.DEPENDENCY_OR_AI_UNAVAILABLE,
                "OCR/视觉质检子服务超时(自动转人工逐项核对清单模式)",
                data={
                    "listing_id": err_listing_id,
                    "spu_code": err_spu_code,
                    "degraded_to_manual": True,
                    "manual_checklist": list(vis_outcome.manual_checklist),
                },
            )

        # Apply any Visual Head / GM logged exemptions
        vis_item_dtos: list[VisualCheckItemResult] = []
        effective_failed_vis: list[str] = []
        exempted_records: list[dict[str, Any]] = []

        for item in vis_outcome.items:
            check_key: VisualCheckKey = item.key  # type: ignore[assignment]
            ov_opt = overrides_by_key.get((listing.id, check_key))
            if not item.passed and not vis_outcome.degraded_to_manual and ov_opt is not None:
                vis_item_dtos.append(
                    VisualCheckItemResult(
                        key=check_key,
                        label=item.label,
                        passed=True,
                        status="EXEMPTED",
                        detail=f"视觉主管/总经理留痕豁免({user_ctx.real_name}): {ov_opt.override_reason}",
                        annotations=list(item.annotations),
                    )
                )
                exempted_records.append(
                    {
                        "check_key": check_key,
                        "reviewer_id": user_ctx.user_id,
                        "reviewer_name": user_ctx.real_name,
                        "override_reason": ov_opt.override_reason,
                        "exempted_at": now_iso,
                    }
                )
            else:
                st_lit = (
                    item.status
                    if item.status in ("PASS", "FAIL", "PENDING_MANUAL", "EXEMPTED")
                    else "FAIL"
                )
                vis_item_dtos.append(
                    VisualCheckItemResult(
                        key=check_key,
                        label=item.label,
                        passed=item.passed,
                        status=st_lit,
                        detail=item.detail,
                        annotations=list(item.annotations),
                    )
                )
                if not item.passed:
                    effective_failed_vis.append(f"{item.label}: {item.detail}")

        visual_passed = (not vis_outcome.degraded_to_manual) and len(effective_failed_vis) == 0
        vis_ticket_no: str | None = None
        if not visual_passed and not vis_outcome.degraded_to_manual:
            alert_vis = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-025",
                target_entity_type="CHANNEL_LISTING",
                target_entity_key=f"{spu.spu_code}:{listing.channel_code}:{listing.shop_code}",
                error_summary=(
                    f"{spu.spu_code}({listing.channel_code}) 前置4项视觉质检未通过："
                    + "；".join(effective_failed_vis[:4])
                ),
                assignee_user_id=user_ctx.user_id,
                ai_evidence_snapshot={
                    "listing_id": listing.id,
                    "spu_code": spu.spu_code,
                    "channel_code": listing.channel_code,
                    "failed_visual_items": effective_failed_vis,
                },
                actor_user_id=user_ctx.user_id,
                now=now,
            )
            vis_ticket_no = alert_vis.ticket_no
            ticket_nos.append(alert_vis.ticket_no)

        # Resolve DDL statuses respecting INTERCEPT_OBSERVATION_ONLY & degraded timeout
        attr_status: PrecheckItemStatus = "PASS" if attr_passed else "INTERCEPTED"
        if vis_outcome.degraded_to_manual:
            vis_status: PrecheckItemStatus = "PENDING"
        elif visual_passed:
            vis_status = "PASS"
        else:
            vis_status = "INTERCEPTED"

        overall_status: ListingLifecycleStatus
        if vis_outcome.degraded_to_manual:
            overall_status = "DRAFT" if attr_passed else "INTERCEPTED"
            degraded_cnt += 1
        elif (attr_passed and visual_passed) or observation_only:
            overall_status = "READY_TO_PUBLISH"
            ready_cnt += 1
        else:
            overall_status = "INTERCEPTED"
            intercepted_cnt += 1

        attr_json_out = {
            "checked_at": now_iso,
            "passed": attr_passed,
            "failed_attrs": failed_attrs,
            "ticket_no": attr_ticket_no,
            "items": [it.model_dump() for it in attr_items],
        }
        vis_json_out = {
            "checked_at": now_iso,
            "passed": visual_passed,
            "degraded_to_manual": vis_outcome.degraded_to_manual,
            "fallback_error_code": vis_outcome.fallback_error_code,
            "degraded_reason": vis_outcome.degraded_reason,
            "manual_checklist": list(vis_outcome.manual_checklist),
            "failed_visual_items": effective_failed_vis,
            "ticket_no": vis_ticket_no,
            "exemptions": exempted_records,
            "observation_only": observation_only,
            "items": [it.model_dump() for it in vis_item_dtos],
        }
        patrol_snap = dict(listing.online_patrol_snapshot_json or {})
        if attr_passed and visual_passed:
            patrol_snap["need_recheck"] = False
        patrol_snap["observation_only_passed"] = bool(
            observation_only and not (attr_passed and visual_passed) and not vis_outcome.degraded_to_manual
        )

        updated = await update_with_version(
            session,
            OpsChannelListing,
            entity_id=listing.id,
            expected_version=listing.version,
            values={
                "attr_12_check_json": attr_json_out,
                "attr_check_status": attr_status,
                "visual_4_precheck_json": vis_json_out,
                "visual_precheck_status": vis_status,
                "online_patrol_snapshot_json": patrol_snap,
                "listing_status": overall_status,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None

        pre_chan: ListingChannelCode = (
            listing.channel_code if listing.channel_code in VALID_CHANNELS else "DOUYIN"
        )
        results.append(
            ListingPrecheckItemResult(
                listing_id=updated.id,
                spu_code=spu.spu_code,
                channel_code=pre_chan,
                attr_12_passed=attr_passed,
                attr_items=attr_items,
                failed_attrs=failed_attrs,
                visual_4_passed=visual_passed,
                visual_items=vis_item_dtos,
                failed_visual_items=effective_failed_vis,
                overall_status=overall_status,
                observation_only=observation_only,
                degraded_to_manual=vis_outcome.degraded_to_manual,
                fallback_error_code=vis_outcome.fallback_error_code,
                degraded_reason=vis_outcome.degraded_reason,
                manual_checklist=list(vis_outcome.manual_checklist),
                ticket_nos=ticket_nos,
                version=updated.version,
            )
        )

    audit_row = await write_audit_log(
        session,
        module_code="M04_CHANNEL_LISTING",
        action_code="LISTING_DUAL_PRECHECK",
        entity_type="ops_channel_listing",
        entity_id=",".join(str(x) for x in unique_ids[:5])[:64],
        before_snapshot={},
        after_snapshot={
            "observation_only": observation_only,
            "ready_count": ready_cnt,
            "intercepted_count": intercepted_cnt,
            "degraded_count": degraded_cnt,
            "ticket_nos": [t for r in results for t in r.ticket_nos],
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return ListingPrecheckResponse(
        observation_only=observation_only,
        ready_count=ready_cnt,
        intercepted_count=intercepted_cnt,
        degraded_count=degraded_cnt,
        results=results,
        audit_log_id=audit_row.id,
        operated_at=now_iso,
    )


async def batch_publish_or_patrol_listings(
    session: AsyncSession,
    user_ctx: UserContext,
    req: ListingBatchPublishRequest,
    *,
    client_ip: str = "",
    adapter: EcomDualChannelAdapter | None = None,
    settings: Settings | None = None,
) -> ListingBatchPublishResponse:
    """API-022: Batch publish pit-mapped ready drafts (or 42216) & PATROL_BYPASS (CHK-027)."""
    cfg = settings or get_settings()
    now = datetime.now(SHANGHAI_TZ)
    now_iso = to_shanghai_iso(now)

    # ------------------------------------------------------------------
    # Mode 1: PATROL_BYPASS (catch unverified online links -> CHK-027)
    # ------------------------------------------------------------------
    if req.mode == "PATROL_BYPASS":
        if not req.online_listings:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                "PATROL_BYPASS 模式至少须提供 1 条线上在售链接快照(online_listings[])",
            )

        findings: list[BypassPatrolFinding] = []
        ticket_nos: list[str] = []

        for snap in req.online_listings:
            norm_spu = snap.spu_code.strip().upper()
            existing = (
                await session.execute(
                    select(OpsChannelListing).where(
                        OpsChannelListing.spu_code == norm_spu,
                        OpsChannelListing.channel_code == snap.channel_code,
                        OpsChannelListing.shop_code == snap.shop_code.strip(),
                        OpsChannelListing.is_deleted.is_(False),
                    )
                )
            ).scalar_one_or_none()

            is_legit = (
                existing is not None
                and existing.listing_status == "PUBLISHED"
                and existing.attr_check_status == "PASS"
                and existing.visual_precheck_status == "PASS"
            )
            if is_legit:
                continue

            if existing is None:
                reason = (
                    f"未通过系统前置质检即私自在 {snap.channel_code} 后台上架"
                    f"(platform_item_id={snap.platform_item_id})，系统内无对应草稿记录"
                )
            else:
                reason = (
                    f"未通过前置双检(listing_status={existing.listing_status}, "
                    f"attr={existing.attr_check_status}, visual={existing.visual_precheck_status})"
                    f"即绕过系统发布(platform_item_id={snap.platform_item_id})"
                )

            alert_res = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-027",
                target_entity_type="CHANNEL_LISTING_BYPASS",
                target_entity_key=f"{norm_spu}:{snap.channel_code}:{snap.platform_item_id}",
                error_summary=f"捕获未拦截绕过发布异常：{norm_spu}({snap.channel_code}) — {reason}",
                assignee_user_id=user_ctx.user_id,
                ai_evidence_snapshot={
                    "spu_code": norm_spu,
                    "channel_code": snap.channel_code,
                    "shop_code": snap.shop_code,
                    "platform_item_id": snap.platform_item_id,
                    "platform_item_url": snap.platform_item_url,
                    "reason": reason,
                },
                actor_user_id=user_ctx.user_id,
                now=now,
            )
            if existing is not None:
                psnap = dict(existing.online_patrol_snapshot_json or {})
                psnap["bypass_detected"] = True
                psnap["bypass_ticket_no"] = alert_res.ticket_no
                psnap["bypass_platform_item_id"] = snap.platform_item_id
                existing.online_patrol_snapshot_json = psnap
                existing.updated_by = user_ctx.user_id

            findings.append(
                BypassPatrolFinding(
                    spu_code=norm_spu,
                    channel_code=snap.channel_code,
                    shop_code=snap.shop_code,
                    platform_item_id=snap.platform_item_id,
                    reason=reason,
                    ticket_no=alert_res.ticket_no,
                )
            )
            ticket_nos.append(alert_res.ticket_no)

        await session.flush()
        audit_row = await write_audit_log(
            session,
            module_code="M04_CHANNEL_LISTING",
            action_code="LISTING_BYPASS_PATROL",
            entity_type="ops_channel_listing",
            entity_id="PATROL_BYPASS",
            before_snapshot={},
            after_snapshot={
                "checked_count": len(req.online_listings),
                "bypass_count": len(findings),
                "tickets": ticket_nos,
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        return ListingBatchPublishResponse(
            mode="PATROL_BYPASS",
            bypass_findings=findings,
            bypass_alert_tickets=ticket_nos,
            audit_log_id=audit_row.id,
            operated_at=now_iso,
        )

    # ------------------------------------------------------------------
    # Mode 2: PUBLISH_READY (split ready vs intercepted; NEVER export INTERCEPTED!)
    # ------------------------------------------------------------------
    if not req.listing_ids:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "PUBLISH_READY 模式必须指定至少 1 个 listing_id")

    unique_ids = list(dict.fromkeys(req.listing_ids))
    rows = (
        await session.execute(
            select(OpsChannelListing, ProdSpuMaster, VisAssetPackage)
            .join(ProdSpuMaster, OpsChannelListing.spu_id == ProdSpuMaster.id)
            .join(VisAssetPackage, OpsChannelListing.asset_package_id == VisAssetPackage.id)
            .where(
                OpsChannelListing.id.in_(unique_ids),
                OpsChannelListing.is_deleted.is_(False),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).all()
    row_by_id = {int(lst.id): (lst, spu, pkg) for lst, spu, pkg in rows}
    missing_ids = [lid for lid in unique_ids if lid not in row_by_id]
    if missing_ids:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"渠道上架草稿不存在: {missing_ids}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    ready_entries: list[tuple[OpsChannelListing, ProdSpuMaster, VisAssetPackage]] = []
    intercepted_items: list[InterceptedListingItem] = []

    has_color_fidelity_block = False
    for lid in unique_ids:
        listing, spu, pkg = row_by_id[lid]
        obs_allowed = bool(
            cfg.INTERCEPT_OBSERVATION_ONLY
            and (listing.online_patrol_snapshot_json or {}).get("observation_only_passed")
        )
        block_reasons: list[str] = []
        if spu.master_status != "VALIDATED_ACTIVE":
            block_reasons.append(f"商品主数据未生效({spu.master_status})")
        if spu.promotion_paused:
            block_reasons.append("商品处于ERP异常暂停推广态(promotion_paused=TRUE)")
        if pkg.package_complete_status != "COMPLETE":
            block_reasons.append("关联视觉素材包未齐套(INCOMPLETE)")
        fidelity_block = _check_pkg_visual_fidelity_gate(pkg)
        if fidelity_block is not None:
            has_color_fidelity_block = True
            block_reasons.append(fidelity_block)
        if listing.listing_status != "READY_TO_PUBLISH":
            block_reasons.append(f"草稿当前状态为 {listing.listing_status}，须先通过前置双检置为 READY_TO_PUBLISH")
        if not obs_allowed:
            if listing.attr_check_status != "PASS":
                block_reasons.append(f"12项整链接属性核对未通过({listing.attr_check_status})")
            if listing.visual_precheck_status != "PASS":
                block_reasons.append(f"4项前置视觉质检未通过({listing.visual_precheck_status})")

        if block_reasons:
            blk_chan: ListingChannelCode = (
                listing.channel_code if listing.channel_code in VALID_CHANNELS else "DOUYIN"
            )
            intercepted_items.append(
                InterceptedListingItem(
                    listing_id=listing.id,
                    spu_code=spu.spu_code,
                    channel_code=blk_chan,
                    listing_status=listing.listing_status,
                    block_reasons=block_reasons,
                )
            )
        else:
            ready_entries.append((listing, spu, pkg))

    if (req.strict_fail_on_intercepted and intercepted_items) or (
        not ready_entries and intercepted_items
    ):
        if has_color_fidelity_block:
            raise BizError(
                ErrorCode.DELTA_E_EXCEEDED_WITHOUT_APPROVAL,
                "发布批次包含色差审核未通过或触发纹理 SSIM 熔断的视觉素材包，已硬拦截",
                data={"intercepted_list": [i.model_dump() for i in intercepted_items]},
            )
        raise BizError(
            ErrorCode.INTERCEPTED_DRAFT_IN_PUBLISH_BATCH,
            "请求中包含未通过前置质检的被拦截草稿",
            data={"intercepted_list": [i.model_dump() for i in intercepted_items]},
        )

    # Assemble zero-cost pit-mapping rows for Excel / OpenAPI publishing
    spu_ids = sorted({int(spu.id) for _, spu, _ in ready_entries})
    skus_by_spu: dict[int, list[ProdSkuMaster]] = {sid: [] for sid in spu_ids}
    if spu_ids:
        sku_rows = (
            await session.execute(
                select(ProdSkuMaster).where(
                    ProdSkuMaster.spu_id.in_(spu_ids),
                    ProdSkuMaster.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        for s in sku_rows:
            skus_by_spu[s.spu_id].append(s)

    export_rows: list[EcomPublishRow] = []
    for listing, spu, pkg in ready_entries:
        payload = dict(listing.pit_mapping_payload_json or {})
        slots = dict(payload.get("pit_slots") or {})
        plat_id = listing.platform_item_id or f"{listing.channel_code}-{uuid.uuid4().hex[:10].upper()}"
        plat_url = listing.platform_item_url or f"{_CHANNEL_URL_PREFIX.get(listing.channel_code, 'https://shop.local/')}{plat_id}"
        spu_skus = skus_by_spu.get(spu.id, [])
        sell_prices = [quantize_money(s.daily_sell_price) for s in spu_skus]
        price_range_str = (
            f"{min(sell_prices)}~{max(sell_prices)}"
            if sell_prices and min(sell_prices) != max(sell_prices)
            else (str(sell_prices[0]) if sell_prices else "")
        )
        slot1 = str(
            slots.get("slot_1_main_1x1")
            or _first_asset_url(list(pkg.main_1x1_urls_json or []))
        )
        slot2 = str(
            slots.get("slot_2_main_3x4")
            or _first_asset_url(list(pkg.main_3x4_urls_json or []))
        )
        slot5 = str(
            slots.get("slot_5_white_bg")
            or _first_white_bg_url(dict(pkg.white_bg_urls_json or []))
        )
        ship_tpl = str(
            payload.get("ship_template_id")
            or _DEFAULT_SHIP_TEMPLATES.get(listing.channel_code, "")
        )
        export_rows.append(
            EcomPublishRow(
                listing_id=listing.id,
                channel_code=listing.channel_code,
                shop_code=listing.shop_code,
                spu_code=spu.spu_code,
                channel_title=listing.channel_title,
                category_path=spu.category_path,
                platform_item_id=plat_id,
                platform_item_url=plat_url,
                slot_1_main_1x1=slot1,
                slot_2_main_3x4=slot2,
                slot_5_white_bg=slot5,
                skc_color_imgs_json=dict(slots.get("skc_color_imgs") or pkg.skc_color_imgs_json or {}),
                detail_slices_cnt=len(list(slots.get("detail_slices") or pkg.detail_slices_json or [])),
                composition_summary=_format_fabric_composition_summary(list(spu.fabric_composition_json or [])),
                default_ship_window=str(payload.get("default_ship_window") or spu.default_ship_window),
                ship_template_id=ship_tpl,
                public_price_range=price_range_str,
            )
        )

    eff_adapter = adapter if adapter is not None else EcomDualChannelAdapter(settings=cfg)
    pub_res = await eff_adapter.publish_ready_listings(export_rows)

    published_items: list[PublishedListingItem] = []
    published_spu_codes: list[str] = []

    for listing, spu, _ in ready_entries:
        plat_id, plat_url = pub_res.published_ids[listing.id]
        updated = await update_with_version(
            session,
            OpsChannelListing,
            entity_id=listing.id,
            expected_version=listing.version,
            values={
                "platform_item_id": plat_id,
                "platform_item_url": plat_url,
                "listing_status": "PUBLISHED",
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None
        chan_pub: ListingChannelCode = listing.channel_code  # type: ignore[assignment]
        published_items.append(
            PublishedListingItem(
                listing_id=updated.id,
                spu_code=spu.spu_code,
                channel_code=chan_pub,
                shop_code=listing.shop_code,
                platform_item_id=plat_id,
                platform_item_url=plat_url,
                pit_mapping_ok=True,
                version=updated.version,
            )
        )
        published_spu_codes.append(spu.spu_code)

    audit_row = await write_audit_log(
        session,
        module_code="M04_CHANNEL_LISTING",
        action_code="LISTING_BATCH_PUBLISHED",
        entity_type="ops_channel_listing",
        entity_id=",".join(str(p.listing_id) for p in published_items[:5])[:64],
        before_snapshot={},
        after_snapshot={
            "adapter_mode": pub_res.mode_used,
            "published_ids": [p.listing_id for p in published_items],
            "intercepted_ids": [i.listing_id for i in intercepted_items],
            "export_package_name": pub_res.export_package_name,
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()
    await invalidate_cs_spu_card_cache(published_spu_codes)

    return ListingBatchPublishResponse(
        mode="PUBLISH_READY",
        adapter_mode=pub_res.mode_used,
        published_list=published_items,
        intercepted_list=intercepted_items,
        export_package_name=pub_res.export_package_name,
        export_file_url=pub_res.export_file_url,
        degraded_to_excel=pub_res.degraded_to_excel,
        fallback_error_code=pub_res.fallback_error_code,
        audit_log_id=audit_row.id,
        operated_at=now_iso,
    )


async def download_listing_export_package(
    package_name: str,
    *,
    excel_driver: ExcelEcomDriver | None = None,
) -> tuple[str, bytes]:
    """Stream zero-cost `.xlsx` multi-channel pit-mapping package from MinIO `biz-assets`."""
    driver = excel_driver if excel_driver is not None else ExcelEcomDriver()
    data = await driver.download_export_package(package_name)
    return package_name.strip(), bytes(data)
