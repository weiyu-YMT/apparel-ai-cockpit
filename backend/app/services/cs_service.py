"""Business services for API-032 CS instant SPU knowledge card & Redis hot cache (DEV-012 / REQ-055).

Design & Security Guarantees:
1. Strict SQL allowlist projection: never joins `sup_supplier_profile` and never loads
   `unit_cost_price`, `promo_floor_price`, `primary_supplier_id`, or `ai_draft_text`.
2. Role-independent Redis hot cache (`cs:spu_card:{spu_code}`, TTL 600s per Spec 07 Ch6.2):
   even when `ROLE_GM` or `ROLE_PROC_SPEC` warms the cache first, zero cost/floor/supplier
   information exists in Redis or HTTP responses.
3. Negative inventory clamping: any negative `raw_sellable_pool_qty` or negative per-channel
   inventory entry in `ops_channel_inventory_snap` is strictly clamped to `0`.
4. Strict `APPROVED`-only script isolation: only `entry_type IN ('PRODUCT_QA', 'CS_SCRIPT')`
   with `approval_status = 'APPROVED'` and non-blank `approved_standard_text` are visible.
5. Active cache invalidation (`invalidate_cs_spu_card_cache`) invoked post-commit on SPU,
   compliance, and ERP-sync mutations with graceful Redis-outage fallback.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import status
from redis.asyncio import Redis
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.desensitize import COST_SENSITIVE_KEYS, mask_phone_numbers
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import RedisKeys, get_redis
from app.models.channel import OpsChannelInventorySnap, OpsChannelListing
from app.models.customer_service import CsScriptAndQcReview
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.schemas.common import quantize_money, to_shanghai_iso
from app.schemas.cs import (
    CsApprovedScriptItem,
    CsAssistantResponse,
    CsChannelCode,
    CsMatchedBy,
    CsPriceRange,
    CsQuickReplySnippet,
    CsSkuStockItem,
    CsSpuParamCard,
    CsSpuSearchCandidate,
    CsStockStatus,
)

logger = logging.getLogger(__name__)

CANONICAL_CHANNELS: tuple[CsChannelCode, ...] = (
    "DOUYIN",
    "TMALL",
    "WECHAT_VIDEO",
    "XIAOHONGSHU",
)

_SKIN_CONTACT_LABELS: dict[str, str] = {
    "INFANT": "婴幼儿用品（A类）",
    "DIRECT_SKIN": "直接接触皮肤",
    "NON_DIRECT": "非直接接触皮肤",
}

_ORIGIN_LABELS: dict[str, str] = {
    "DOMESTIC": "国产",
    "IMPORTED": "进口",
}

_SAFETY_CATEGORY_LABELS: dict[str, str] = {
    "A": "A类（婴幼儿用品）",
    "B": "B类（直接接触皮肤）",
    "C": "C类（非直接接触皮肤）",
}

_SHIP_WINDOW_LABELS: dict[str, str] = {
    "24H": "付款后24小时内发货",
    "48H": "付款后48小时内发货",
    "3D": "付款后3天内发货",
    "7D": "预售/付款后7天内发货",
}

# Defensive forbidden keys stripped recursively from JSONB payloads before caching/returning
_CS_FORBIDDEN_EXACT_KEYS: frozenset[str] = COST_SENSITIVE_KEYS | frozenset(
    {
        "_compliance_snapshot",
        "promo_floor_price",
        "primary_supplier_id",
        "supplier_id",
        "supplier_code",
        "supplier_name",
        "supplier_contact",
        "contact_phone",
        "contact_name",
        "ai_draft_text",
        "bank_account",
        "tax_no",
        "oversell_factor_k",
        "raw_sellable_pool_qty",
    }
)

_CS_FORBIDDEN_KEY_TOKENS: tuple[str, ...] = (
    "supplier",
    "cost_price",
    "unit_cost",
    "floor_price",
    "settlement_term",
    "rebate",
    "deduction_amount",
    "ai_draft",
)

_EXPERIENCE_FIELD_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("洗护说明", ("wash", "wash_care", "washing", "care", "wash_tips")),
    ("弹性程度", ("elastic", "elasticity", "stretch")),
    ("厚薄克重", ("thickness", "weight", "gsm")),
    ("版型体感", ("fit", "silhouette", "touch_feel", "itchy", "sheer")),
)


def _is_forbidden_cs_key(key: str) -> bool:
    lowered = key.strip().lower()
    if lowered in _CS_FORBIDDEN_EXACT_KEYS:
        return True
    return any(tok in lowered for tok in _CS_FORBIDDEN_KEY_TOKENS)


def _sanitize_cs_json(value: Any) -> Any:
    """Recursively strip any forbidden/cost/supplier keys and mask 11-digit China mobile numbers."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_forbidden_cs_key(key_str):
                continue
            cleaned[key_str] = _sanitize_cs_json(v)
        return cleaned
    if isinstance(value, list):
        return [_sanitize_cs_json(item) for item in value]
    if isinstance(value, str):
        return mask_phone_numbers(value)
    return value


def _safe_nonneg_int(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        parsed = int(Decimal(str(value)))
    except (InvalidOperation, ValueError, TypeError):
        return 0
    return parsed if parsed > 0 else 0


def _clamp_channel_inventory(
    raw_pool_qty: int | None,
    channel_json: dict[str, Any] | None,
) -> tuple[dict[str, int], int]:
    """Clamp negative raw pool & negative per-channel stock strictly to 0 (Redline #4 / TC-024)."""
    zero_channels: dict[str, int] = {ch: 0 for ch in CANONICAL_CHANNELS}
    if raw_pool_qty is None:
        return zero_channels, 0
    if raw_pool_qty <= 0:
        return zero_channels, 0

    raw_map = channel_json if isinstance(channel_json, dict) else {}
    has_channel_keys = any(ch in raw_map for ch in CANONICAL_CHANNELS)
    clamped: dict[str, int] = {
        ch: _safe_nonneg_int(raw_map.get(ch)) for ch in CANONICAL_CHANNELS
    }
    if has_channel_keys:
        return clamped, sum(clamped.values())
    return clamped, int(raw_pool_qty)


def _format_pct_decimal(raw_pct: Any) -> str:
    try:
        dec = Decimal(str(raw_pct)).quantize(Decimal("0.1"))
    except (InvalidOperation, ValueError, TypeError):
        return str(raw_pct)
    return f"{dec}%"


def _format_fabric_composition_summary(comp_list: list[dict[str, Any]]) -> str:
    if not comp_list:
        return "暂未录入标准吊牌成分"
    part_texts: list[str] = []
    for entry in comp_list:
        if not isinstance(entry, dict):
            continue
        part_name = str(entry.get("part") or "主面料").strip()
        fibers = entry.get("fibers")
        if not isinstance(fibers, list) or not fibers:
            continue
        fiber_parts: list[str] = []
        for f in fibers:
            if not isinstance(f, dict):
                continue
            fname = str(f.get("name") or "").strip()
            fpct = f.get("pct")
            if fname and fpct is not None:
                fiber_parts.append(f"{fname} {_format_pct_decimal(fpct)}")
        if fiber_parts:
            part_texts.append(f"{part_name}：{'、'.join(fiber_parts)}")
    return "；".join(part_texts) if part_texts else "暂未录入标准吊牌成分"


def _extract_wash_and_selling(care_public: dict[str, Any]) -> tuple[str, list[str], list[str]]:
    wash_text = ""
    for key in ("wash", "wash_care", "washing", "care", "wash_tips"):
        val = care_public.get(key)
        if isinstance(val, str) and val.strip():
            wash_text = val.strip()
            break
        if isinstance(val, list):
            joined = "；".join(str(x).strip() for x in val if str(x).strip())
            if joined:
                wash_text = joined
                break

    selling_points: list[str] = []
    for key in ("selling_points", "highlights", "features", "selling_point"):
        val = care_public.get(key)
        if isinstance(val, list):
            for item in val:
                txt = str(item).strip()
                if txt and txt not in selling_points:
                    selling_points.append(txt)
        elif isinstance(val, str) and val.strip():
            for seg in val.replace("；", "\n").splitlines():
                txt = seg.strip()
                if txt and txt not in selling_points:
                    selling_points.append(txt)

    missing_hints: list[str] = []
    for label, candidate_keys in _EXPERIENCE_FIELD_HINTS:
        found = any(
            k in care_public
            and care_public[k] is not None
            and str(care_public[k]).strip() not in ("", "[]", "{}")
            for k in candidate_keys
        )
        if not found:
            missing_hints.append(label)

    return wash_text, selling_points, missing_hints


def _build_quick_reply_snippets(
    *,
    spu_code: str,
    spu_name: str,
    fabric_summary: str,
    exec_standard: str,
    safety_label: str,
    available_colors: list[str],
    available_sizes: list[str],
    size_table: dict[str, Any],
    wash_text: str,
    ship_window_desc: str,
    total_sellable_qty: int,
    promotion_paused: bool,
    skus: list[CsSkuStockItem],
    approved_scripts: list[CsApprovedScriptItem],
) -> list[CsQuickReplySnippet]:
    # 1. Composition snippet
    comp_parts = [f"亲，【{spu_name}（款号 {spu_code}）】的吊牌实测成分为：{fabric_summary}。"]
    if exec_standard:
        comp_parts.append(f"执行标准：{exec_standard}，安全类别：{safety_label}。")
    else:
        comp_parts.append(f"安全类别：{safety_label}。")
    comp_snippet = CsQuickReplySnippet(
        scenario_code="COMPOSITION",
        scenario_label="问成分与安全类别",
        copy_text="".join(comp_parts),
        ready=fabric_summary != "暂未录入标准吊牌成分",
    )

    # 2. Size snippet
    size_list_str = " / ".join(available_sizes) if available_sizes else "请参考详情页尺码表"
    color_list_str = "、".join(available_colors) if available_colors else ""
    rec_text = ""
    raw_rec = size_table.get("recommendations") or size_table.get("recommend") or size_table.get("tips")
    if isinstance(raw_rec, str) and raw_rec.strip():
        rec_text = f" 尺码建议：{raw_rec.strip()}。"
    elif isinstance(raw_rec, dict) and raw_rec:
        pairs = [f"{k}({v})" for k, v in list(raw_rec.items())[:6]]
        rec_text = f" 推荐参考：{'；'.join(pairs)}。"
    color_clause = f"颜色有{color_list_str}，" if color_list_str else ""
    size_snippet = CsQuickReplySnippet(
        scenario_code="SIZE",
        scenario_label="问尺码与推荐",
        copy_text=(
            f"亲，这款（{spu_code}）{color_clause}目前有 {size_list_str} 码。{rec_text}"
            "您可以发一下身高、体重和日常穿衣习惯，我马上为您推荐最合适的尺码哦~"
        ),
        ready=bool(available_sizes or size_table),
    )

    # 3. Wash & care snippet (prefers approved wash script if available, otherwise care text)
    approved_wash = next(
        (
            s.approved_standard_text
            for s in approved_scripts
            if any(tok in s.issue_theme_tag for tok in ("洗", "熨", "保养", "缩水", "浮毛"))
        ),
        "",
    )
    if wash_text:
        wash_body = f"亲，这款（{spu_code}）洗护建议：{wash_text}。"
        if approved_wash and approved_wash not in wash_body:
            wash_body = f"{wash_body} {approved_wash}"
        wash_ready = True
    elif approved_wash:
        wash_body = approved_wash
        wash_ready = True
    else:
        wash_body = (
            f"亲，这款（{spu_code}）建议参照水洗唛常规轻柔护理，切勿高温烘干或用力搓洗。"
            "如需确认特殊洗涤/熨烫细项，我马上为您向商品同事核实~"
        )
        wash_ready = False
    wash_snippet = CsQuickReplySnippet(
        scenario_code="WASH_CARE",
        scenario_label="问洗护保养",
        copy_text=wash_body,
        ready=wash_ready,
    )

    # 4. Shipping & live stock snippet
    in_stock_labels = [
        f"{s.color_name}/{s.size_code}({s.total_sellable_qty}件)"
        for s in skus
        if s.total_sellable_qty > 0
    ]
    if total_sellable_qty > 0:
        stock_desc = f"当前在售可拍总量 {total_sellable_qty} 件"
        if in_stock_labels:
            shown = "、".join(in_stock_labels[:6])
            suffix = "等" if len(in_stock_labels) > 6 else ""
            stock_desc += f"（有货规格：{shown}{suffix}）"
        ship_text = (
            f"亲，这款（{spu_code}）{stock_desc}，正常{ship_window_desc}。"
            "喜欢的话可以直接拍下，我们会尽快为您安排发出~"
        )
    else:
        ship_text = (
            f"亲，这款（{spu_code}）当前页面暂无可拍现货库存（常规时效：{ship_window_desc}），"
            "您可以先收藏关注，补货到仓后第一时间通知您~"
        )
    if promotion_paused:
        ship_text += "（注：该款当前暂未开放大促推广，请以店铺页面实付价为准。）"
    ship_snippet = CsQuickReplySnippet(
        scenario_code="SHIPPING_STOCK",
        scenario_label="问库存与发货时效",
        copy_text=ship_text,
        ready=True,
    )

    return [comp_snippet, size_snippet, wash_snippet, ship_snippet]


def _refresh_cached_card_for_request(
    card: CsSpuParamCard,
    *,
    include_general_scripts: bool,
) -> CsSpuParamCard:
    """Re-verify welfare price expiry & apply include_general_scripts filter after Redis cache read."""
    now = datetime.now(SHANGHAI_TZ)
    updated_skus: list[CsSkuStockItem] = []
    skus_changed = False
    for sku in card.skus:
        if sku.welfare_active and sku.welfare_valid_until:
            try:
                expires_at = datetime.fromisoformat(sku.welfare_valid_until)
                if expires_at <= now:
                    updated_skus.append(
                        sku.model_copy(
                            update={
                                "welfare_active": False,
                                "welfare_price": None,
                                "welfare_valid_until": None,
                            }
                        )
                    )
                    skus_changed = True
                    continue
            except ValueError:
                pass
        updated_skus.append(sku)

    filtered_scripts = (
        card.approved_scripts
        if include_general_scripts
        else [s for s in card.approved_scripts if s.scope == "SPU_SPECIFIC"]
    )
    if not skus_changed and len(filtered_scripts) == len(card.approved_scripts):
        return card
    return card.model_copy(
        update={
            "skus": updated_skus,
            "approved_scripts": filtered_scripts,
        }
    )


async def _read_card_from_cache(
    spu_code: str,
    *,
    redis_client: Redis | None = None,
) -> CsSpuParamCard | None:
    cache_key = RedisKeys.cs_spu_card_key(spu_code)
    try:
        client = redis_client if redis_client is not None else get_redis()
        raw = await client.get(cache_key)
        if not raw:
            return None
        return CsSpuParamCard.model_validate_json(raw)
    except Exception as exc:
        logger.warning("CS SPU card Redis read fallback to PG16 (key=%s): %s", cache_key, exc)
        return None


async def _write_card_to_cache(
    card: CsSpuParamCard,
    *,
    redis_client: Redis | None = None,
) -> None:
    cache_key = RedisKeys.cs_spu_card_key(card.spu_code)
    try:
        client = redis_client if redis_client is not None else get_redis()
        payload_json = card.model_dump_json()
        await client.set(cache_key, payload_json, ex=RedisKeys.CS_SPU_CARD_TTL_SEC)
    except Exception as exc:
        logger.warning("CS SPU card Redis write skipped (key=%s): %s", cache_key, exc)


async def invalidate_cs_spu_card_cache(
    spu_codes: str | Iterable[str],
    *,
    redis_client: Redis | None = None,
) -> int:
    """Actively evict `cs:spu_card:{spu_code}` keys from Redis after SPU/price/stock/script writes."""
    if isinstance(spu_codes, str):
        raw_codes: Iterable[str] = (spu_codes,)
    else:
        raw_codes = spu_codes

    keys = sorted(
        {
            RedisKeys.cs_spu_card_key(code.strip().upper())
            for code in raw_codes
            if code and code.strip()
        }
    )
    if not keys:
        return 0
    try:
        client = redis_client if redis_client is not None else get_redis()
        deleted = await client.delete(*keys)
        return int(deleted)
    except Exception as exc:
        logger.warning("CS SPU card Redis invalidation failed (keys=%s): %s", keys, exc)
        return 0


async def _build_card_from_db(
    session: AsyncSession,
    spu_code: str,
) -> CsSpuParamCard | None:
    """Aggregate public CS SPU card via strict column-level allowlist projection (0 cost/supplier)."""
    norm_code = spu_code.strip().upper()

    # 1. Strict allowlist SPU column projection (physically excludes primary_supplier_id & internal cols)
    spu_row = (
        await session.execute(
            select(
                ProdSpuMaster.id,
                ProdSpuMaster.spu_code,
                ProdSpuMaster.spu_name,
                ProdSpuMaster.standard_title,
                ProdSpuMaster.category_path,
                ProdSpuMaster.skin_contact_type,
                ProdSpuMaster.origin_type,
                ProdSpuMaster.craft_complexity_tag,
                ProdSpuMaster.exec_standard,
                ProdSpuMaster.safety_category,
                ProdSpuMaster.hangtag_img_url,
                ProdSpuMaster.fabric_composition_json,
                ProdSpuMaster.size_table_json,
                ProdSpuMaster.care_and_selling_json,
                ProdSpuMaster.default_ship_window,
                ProdSpuMaster.promotion_paused,
                ProdSpuMaster.master_status,
                ProdSpuMaster.version,
                ProdSpuMaster.updated_at,
            ).where(
                ProdSpuMaster.spu_code == norm_code,
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).one_or_none()
    if spu_row is None:
        return None

    spu_id = int(spu_row.id)
    raw_care = dict(spu_row.care_and_selling_json or {})
    snap_meta = raw_care.get("_compliance_snapshot")
    compliance_verified = (
        isinstance(snap_meta, dict)
        and str(snap_meta.get("std_check_status", "")) == "PASS"
        and str(snap_meta.get("comp_check_status", "")) == "PASS"
    )
    public_care = _sanitize_cs_json(raw_care)
    if not isinstance(public_care, dict):
        public_care = {}
    public_size_table = _sanitize_cs_json(dict(spu_row.size_table_json or {}))
    if not isinstance(public_size_table, dict):
        public_size_table = {}
    public_comp = _sanitize_cs_json(list(spu_row.fabric_composition_json or []))
    if not isinstance(public_comp, list):
        public_comp = []

    # 2. Strict allowlist SKU column projection (physically excludes unit_cost_price & promo_floor_price)
    sku_rows = (
        await session.execute(
            select(
                ProdSkuMaster.id,
                ProdSkuMaster.sku_code,
                ProdSkuMaster.skc_color_code,
                ProdSkuMaster.color_name,
                ProdSkuMaster.size_code,
                ProdSkuMaster.safety_stock_threshold,
                ProdSkuMaster.tag_orig_price,
                ProdSkuMaster.daily_sell_price,
                ProdSkuMaster.welfare_registered,
                ProdSkuMaster.welfare_price,
                ProdSkuMaster.welfare_valid_until,
                ProdSkuMaster.price_freeze_flag,
            )
            .where(
                ProdSkuMaster.spu_id == spu_id,
                ProdSkuMaster.is_deleted.is_(False),
            )
            .order_by(ProdSkuMaster.id.asc())
        )
    ).all()

    sku_ids = [int(r.id) for r in sku_rows]

    # 3. Live multi-channel inventory snapshots (strict allowlist + clamped non-negative)
    inv_by_sku_id: dict[int, tuple[int, dict[str, Any], datetime]] = {}
    if sku_ids:
        inv_rows = (
            await session.execute(
                select(
                    OpsChannelInventorySnap.sku_id,
                    OpsChannelInventorySnap.raw_sellable_pool_qty,
                    OpsChannelInventorySnap.channel_sellable_json,
                    OpsChannelInventorySnap.last_calc_at,
                ).where(
                    OpsChannelInventorySnap.sku_id.in_(sku_ids),
                    OpsChannelInventorySnap.is_deleted.is_(False),
                )
            )
        ).all()
        for inv in inv_rows:
            inv_by_sku_id[int(inv.sku_id)] = (
                int(inv.raw_sellable_pool_qty),
                dict(inv.channel_sellable_json or {}),
                inv.last_calc_at,
            )

    # 4. Strictly APPROVED PRODUCT_QA & CS_SCRIPT entries (NEVER DRAFT/REJECTED/QC_DEFECT_REVIEW/ai_draft_text)
    script_rows = (
        await session.execute(
            select(
                CsScriptAndQcReview.id,
                CsScriptAndQcReview.entry_code,
                CsScriptAndQcReview.entry_type,
                CsScriptAndQcReview.spu_id,
                CsScriptAndQcReview.spu_code,
                CsScriptAndQcReview.issue_theme_tag,
                CsScriptAndQcReview.approved_standard_text,
                CsScriptAndQcReview.updated_at,
            )
            .where(
                CsScriptAndQcReview.is_deleted.is_(False),
                CsScriptAndQcReview.entry_type.in_(("PRODUCT_QA", "CS_SCRIPT")),
                CsScriptAndQcReview.approval_status == "APPROVED",
                CsScriptAndQcReview.approved_standard_text.is_not(None),
                func.btrim(CsScriptAndQcReview.approved_standard_text) != "",
                or_(
                    CsScriptAndQcReview.spu_id == spu_id,
                    CsScriptAndQcReview.spu_code == norm_code,
                    (
                        CsScriptAndQcReview.spu_id.is_(None)
                        & CsScriptAndQcReview.spu_code.is_(None)
                    ),
                ),
            )
            .order_by(
                case(
                    (
                        or_(
                            CsScriptAndQcReview.spu_id == spu_id,
                            CsScriptAndQcReview.spu_code == norm_code,
                        ),
                        0,
                    ),
                    else_=1,
                ),
                CsScriptAndQcReview.updated_at.desc(),
                CsScriptAndQcReview.id.desc(),
            )
        )
    ).all()

    now = datetime.now(SHANGHAI_TZ)
    sku_items: list[CsSkuStockItem] = []
    available_colors: list[str] = []
    available_sizes: list[str] = []
    tag_prices: list[Decimal] = []
    daily_prices: list[Decimal] = []
    channel_totals: dict[str, int] = {ch: 0 for ch in CANONICAL_CHANNELS}
    total_sellable = 0
    latest_inv_calc: datetime | None = None

    for r in sku_rows:
        color = str(r.color_name).strip()
        size = str(r.size_code).strip()
        if color and color not in available_colors:
            available_colors.append(color)
        if size and size not in available_sizes:
            available_sizes.append(size)

        tag_dec = quantize_money(r.tag_orig_price)
        daily_dec = quantize_money(r.daily_sell_price)
        tag_prices.append(tag_dec)
        daily_prices.append(daily_dec)

        welfare_active = bool(
            r.welfare_registered
            and r.welfare_price is not None
            and (r.welfare_valid_until is None or r.welfare_valid_until > now)
        )
        welfare_price_str = (
            str(quantize_money(r.welfare_price))
            if (welfare_active and r.welfare_price is not None)
            else None
        )
        welfare_until_str = (
            to_shanghai_iso(r.welfare_valid_until)
            if (welfare_active and r.welfare_valid_until is not None)
            else None
        )

        inv_entry = inv_by_sku_id.get(int(r.id))
        if inv_entry is not None:
            raw_pool, raw_chan_json, calc_at = inv_entry
            clamped_channels, sku_total = _clamp_channel_inventory(raw_pool, raw_chan_json)
            if latest_inv_calc is None or calc_at > latest_inv_calc:
                latest_inv_calc = calc_at
        else:
            clamped_channels, sku_total = _clamp_channel_inventory(None, None)

        for ch in CANONICAL_CHANNELS:
            channel_totals[ch] += clamped_channels[ch]
        total_sellable += sku_total

        threshold = max(0, int(r.safety_stock_threshold or 0))
        stock_status: CsStockStatus
        if sku_total <= 0:
            stock_status = "OUT_OF_STOCK"
        elif sku_total <= threshold:
            stock_status = "LOW_STOCK"
        else:
            stock_status = "IN_STOCK"

        sku_items.append(
            CsSkuStockItem(
                sku_code=str(r.sku_code),
                skc_color_code=str(r.skc_color_code),
                color_name=color,
                size_code=size,
                tag_orig_price=str(tag_dec),
                daily_sell_price=str(daily_dec),
                welfare_active=welfare_active,
                welfare_price=welfare_price_str,
                welfare_valid_until=welfare_until_str,
                price_freeze_flag=bool(r.price_freeze_flag),
                total_sellable_qty=sku_total,
                channel_sellable=clamped_channels,
                stock_status=stock_status,
            )
        )

    approved_scripts: list[CsApprovedScriptItem] = []
    for srow in script_rows:
        is_specific = srow.spu_id == spu_id or srow.spu_code == norm_code
        entry_type_str = "PRODUCT_QA" if srow.entry_type == "PRODUCT_QA" else "CS_SCRIPT"
        approved_scripts.append(
            CsApprovedScriptItem(
                id=int(srow.id),
                entry_code=str(srow.entry_code),
                entry_type=entry_type_str,
                scope="SPU_SPECIFIC" if is_specific else "GENERAL",
                issue_theme_tag=mask_phone_numbers(str(srow.issue_theme_tag)),
                approved_standard_text=mask_phone_numbers(str(srow.approved_standard_text or "").strip()),
                updated_at=to_shanghai_iso(srow.updated_at),
            )
        )

    fabric_summary = _format_fabric_composition_summary(public_comp)
    wash_text, selling_points, missing_hints = _extract_wash_and_selling(public_care)
    skin_label = _SKIN_CONTACT_LABELS.get(str(spu_row.skin_contact_type), str(spu_row.skin_contact_type))
    origin_label = _ORIGIN_LABELS.get(str(spu_row.origin_type), str(spu_row.origin_type))
    safety_label = _SAFETY_CATEGORY_LABELS.get(str(spu_row.safety_category), str(spu_row.safety_category))
    ship_desc = _SHIP_WINDOW_LABELS.get(
        str(spu_row.default_ship_window), f"{spu_row.default_ship_window}内发货"
    )

    quick_snippets = _build_quick_reply_snippets(
        spu_code=norm_code,
        spu_name=str(spu_row.spu_name),
        fabric_summary=fabric_summary,
        exec_standard=str(spu_row.exec_standard or ""),
        safety_label=safety_label,
        available_colors=available_colors,
        available_sizes=available_sizes,
        size_table=public_size_table,
        wash_text=wash_text,
        ship_window_desc=ship_desc,
        total_sellable_qty=total_sellable,
        promotion_paused=bool(spu_row.promotion_paused),
        skus=sku_items,
        approved_scripts=approved_scripts,
    )

    price_range = CsPriceRange(
        tag_min=str(min(tag_prices)) if tag_prices else None,
        tag_max=str(max(tag_prices)) if tag_prices else None,
        daily_min=str(min(daily_prices)) if daily_prices else None,
        daily_max=str(max(daily_prices)) if daily_prices else None,
    )

    return CsSpuParamCard(
        spu_code=norm_code,
        spu_name=str(spu_row.spu_name),
        standard_title=str(spu_row.standard_title or ""),
        category_path=str(spu_row.category_path),
        skin_contact_type=str(spu_row.skin_contact_type),
        skin_contact_label=skin_label,
        origin_type=str(spu_row.origin_type),
        origin_label=origin_label,
        craft_complexity_tag=str(spu_row.craft_complexity_tag),
        exec_standard=str(spu_row.exec_standard or ""),
        safety_category=str(spu_row.safety_category),
        safety_category_label=safety_label,
        hangtag_img_url=spu_row.hangtag_img_url,
        default_ship_window=str(spu_row.default_ship_window),
        ship_window_desc=ship_desc,
        master_status=str(spu_row.master_status),
        promotion_paused=bool(spu_row.promotion_paused),
        compliance_verified=compliance_verified,
        fabric_composition_json=public_comp,
        fabric_composition_summary=fabric_summary,
        size_table_json=public_size_table,
        available_colors=available_colors,
        available_sizes=available_sizes,
        care_and_selling_json=public_care,
        wash_care_instructions=wash_text,
        selling_points=selling_points,
        missing_experience_fields=missing_hints,
        price_range=price_range,
        total_sellable_qty=total_sellable,
        channel_totals=channel_totals,
        inventory_snapshot_available=bool(inv_by_sku_id),
        inventory_last_calc_at=to_shanghai_iso(latest_inv_calc) if latest_inv_calc else None,
        skus=sku_items,
        approved_scripts=approved_scripts,
        quick_reply_snippets=quick_snippets,
        version=int(spu_row.version),
        updated_at=to_shanghai_iso(spu_row.updated_at),
    )


async def _load_spu_stock_totals(
    session: AsyncSession,
    spu_codes: list[str],
) -> dict[str, int]:
    """Compute clamped non-negative sellable totals per SPU code for search candidate badges."""
    if not spu_codes:
        return {}
    rows = (
        await session.execute(
            select(
                OpsChannelInventorySnap.spu_code,
                OpsChannelInventorySnap.raw_sellable_pool_qty,
                OpsChannelInventorySnap.channel_sellable_json,
            ).where(
                OpsChannelInventorySnap.spu_code.in_(spu_codes),
                OpsChannelInventorySnap.is_deleted.is_(False),
            )
        )
    ).all()
    totals: dict[str, int] = {code: 0 for code in spu_codes}
    for r in rows:
        _, sku_total = _clamp_channel_inventory(
            int(r.raw_sellable_pool_qty),
            dict(r.channel_sellable_json or {}),
        )
        totals[str(r.spu_code)] = totals.get(str(r.spu_code), 0) + sku_total
    return totals


async def search_cs_spu_candidates(
    session: AsyncSession,
    *,
    keyword: str | None,
    limit: int = 10,
) -> list[CsSpuSearchCandidate]:
    """Debounced PAGE-014 SPU search across spu_code, sku_code, platform_item_id, name & title."""
    kw = (keyword or "").strip()
    if not kw:
        return []

    kw_upper = kw.upper()
    ilike_pat = f"%{kw}%"
    prefix_pat = f"{kw}%"
    safe_limit = max(1, min(limit, 20))

    # Resolve any owning SPU codes matched via SKU code or platform_item_id
    sku_matched_codes = set(
        (
            await session.execute(
                select(ProdSkuMaster.spu_code)
                .where(
                    ProdSkuMaster.is_deleted.is_(False),
                    or_(
                        ProdSkuMaster.sku_code == kw_upper,
                        ProdSkuMaster.skc_color_code == kw_upper,
                        ProdSkuMaster.sku_code.ilike(ilike_pat),
                    ),
                )
                .limit(safe_limit)
            )
        )
        .scalars()
        .all()
    )

    platform_matched_codes = set(
        (
            await session.execute(
                select(OpsChannelListing.spu_code)
                .where(
                    OpsChannelListing.is_deleted.is_(False),
                    OpsChannelListing.platform_item_id == kw,
                )
                .limit(safe_limit)
            )
        )
        .scalars()
        .all()
    )

    match_conditions = [
        ProdSpuMaster.spu_code == kw_upper,
        ProdSpuMaster.spu_code.ilike(ilike_pat),
        ProdSpuMaster.spu_name.ilike(ilike_pat),
        ProdSpuMaster.standard_title.ilike(ilike_pat),
    ]
    if sku_matched_codes:
        match_conditions.append(ProdSpuMaster.spu_code.in_(sku_matched_codes))
    if platform_matched_codes:
        match_conditions.append(ProdSpuMaster.spu_code.in_(platform_matched_codes))

    priority_whens: list[tuple[Any, int]] = [(ProdSpuMaster.spu_code == kw_upper, 0)]
    if sku_matched_codes:
        priority_whens.append((ProdSpuMaster.spu_code.in_(sku_matched_codes), 1))
    if platform_matched_codes:
        priority_whens.append((ProdSpuMaster.spu_code.in_(platform_matched_codes), 2))
    priority_whens.append((ProdSpuMaster.spu_code.ilike(prefix_pat), 3))
    priority_rank = case(*priority_whens, else_=4)
    active_rank = case((ProdSpuMaster.master_status == "VALIDATED_ACTIVE", 0), else_=1)

    spu_rows = (
        await session.execute(
            select(
                ProdSpuMaster.spu_code,
                ProdSpuMaster.spu_name,
                ProdSpuMaster.standard_title,
                ProdSpuMaster.category_path,
                ProdSpuMaster.master_status,
                ProdSpuMaster.default_ship_window,
                ProdSpuMaster.promotion_paused,
            )
            .where(
                ProdSpuMaster.is_deleted.is_(False),
                or_(*match_conditions),
            )
            .order_by(priority_rank, active_rank, ProdSpuMaster.updated_at.desc())
            .limit(safe_limit)
        )
    ).all()

    if not spu_rows:
        return []

    codes = [str(r.spu_code) for r in spu_rows]
    totals = await _load_spu_stock_totals(session, codes)

    candidates: list[CsSpuSearchCandidate] = []
    for r in spu_rows:
        code = str(r.spu_code)
        matched_by: CsMatchedBy
        if code == kw_upper:
            matched_by = "EXACT_SPU_CODE"
        elif code in sku_matched_codes:
            matched_by = "SKU_CODE"
        elif code in platform_matched_codes:
            matched_by = "PLATFORM_ITEM_ID"
        else:
            matched_by = "KEYWORD_MATCH"
        qty = totals.get(code, 0)
        candidates.append(
            CsSpuSearchCandidate(
                spu_code=code,
                spu_name=str(r.spu_name),
                standard_title=str(r.standard_title or ""),
                category_path=str(r.category_path),
                master_status=str(r.master_status),
                default_ship_window=str(r.default_ship_window),
                promotion_paused=bool(r.promotion_paused),
                total_sellable_qty=qty,
                has_stock=qty > 0,
                matched_by=matched_by,
            )
        )
    return candidates


async def get_cs_spu_card(
    session: AsyncSession,
    *,
    spu_code: str | None = None,
    keyword: str | None = None,
    channel_code: CsChannelCode | None = None,
    include_general_scripts: bool = True,
    redis_client: Redis | None = None,
) -> CsAssistantResponse:
    """API-032 GET_SPU_CARD: Resolve SPU via multi-key lookup, hit Redis hot cache, or aggregate."""
    started_ns = time.perf_counter_ns()
    clean_spu = (spu_code or "").strip().upper()
    clean_kw = (keyword or "").strip()

    if not clean_spu and not clean_kw:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            "请提供货号(spu_code)或商品检索关键词(keyword)",
        )

    target_spu_code: str
    matched_by: CsMatchedBy
    candidates: list[CsSpuSearchCandidate] = []

    if clean_spu:
        target_spu_code = clean_spu
        matched_by = "EXACT_SPU_CODE"
    else:
        kw_upper = clean_kw.upper()
        # Fast path: if keyword itself hits an exact cached SPU card, skip DB lookup completely!
        direct_cached = await _read_card_from_cache(kw_upper, redis_client=redis_client)
        if direct_cached is not None:
            refreshed = _refresh_cached_card_for_request(
                direct_cached, include_general_scripts=include_general_scripts
            )
            elapsed_ms = int((time.perf_counter_ns() - started_ns) // 1_000_000)
            return CsAssistantResponse(
                action="GET_SPU_CARD",
                api_id="API-032",
                cache_hit=True,
                query_ms=elapsed_ms,
                matched_by="EXACT_SPU_CODE",
                focus_channel=channel_code,
                candidate_spus=[],
                spu_param_card=refreshed,
                operated_at=to_shanghai_iso(datetime.now(SHANGHAI_TZ)),
            )

        candidates = await search_cs_spu_candidates(session, keyword=clean_kw, limit=5)
        if not candidates:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"未检索到匹配的商品款号({clean_kw})，请核对货号、SKU编码或商品简称",
                http_status=status.HTTP_404_NOT_FOUND,
            )
        target_spu_code = candidates[0].spu_code
        matched_by = candidates[0].matched_by

    cached_card = await _read_card_from_cache(target_spu_code, redis_client=redis_client)
    cache_hit = cached_card is not None

    if cached_card is not None:
        card = _refresh_cached_card_for_request(
            cached_card, include_general_scripts=include_general_scripts
        )
    else:
        built_card = await _build_card_from_db(session, target_spu_code)
        if built_card is None:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"商品主数据不存在: {target_spu_code}",
                http_status=status.HTTP_404_NOT_FOUND,
            )
        await _write_card_to_cache(built_card, redis_client=redis_client)
        card = _refresh_cached_card_for_request(
            built_card, include_general_scripts=include_general_scripts
        )

    elapsed_ms = int((time.perf_counter_ns() - started_ns) // 1_000_000)
    return CsAssistantResponse(
        action="GET_SPU_CARD",
        api_id="API-032",
        cache_hit=cache_hit,
        query_ms=elapsed_ms,
        matched_by=matched_by,
        focus_channel=channel_code,
        candidate_spus=candidates,
        spu_param_card=card,
        operated_at=to_shanghai_iso(datetime.now(SHANGHAI_TZ)),
    )
