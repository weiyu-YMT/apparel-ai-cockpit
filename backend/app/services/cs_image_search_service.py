"""PG16 pgvector HNSW visual feature indexing & CS <=3s local-detail image search (DEV-031 / REQ-054).

Security & Redline Guarantees:
- Runs strictly under least-privilege `app_rw_user` (zero `DELETE` — uses PostgreSQL
  `ON CONFLICT (package_id, slice_key) DO UPDATE` upsert + soft-delete `is_deleted = TRUE`).
- Uses real PostgreSQL 16 `pgvector` HNSW cosine distance (`embedding <=> CAST(:q AS vector(512))`)
  with per-SPU deduplication returning TOP 5 distinct styles within <= 3000ms SLA.
- Strict CS allowlist projection (`RULE-036`): never joins `sup_supplier_profile`, never reads
  `unit_cost_price`, `promo_floor_price`, or `primary_supplier_id`.
- Negative multi-channel inventory is strictly clamped to `0` (`_clamp_channel_inventory`).
- Low-confidence similarity (< 0.6500) or 10s AI timeout / corrupt upload degrades cleanly with
  `low_confidence_warning=True` and explicit `manual_guidance_tip` (never misleading CS).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fastapi import status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.image_embedding_engine import (
    DEFAULT_MANUAL_GUIDANCE_TIP,
    EMBEDDING_DIM,
    EMBEDDING_MODEL_NAME,
    SLICE_TYPE_LABELS,
    IndexedSliceVector,
    QueryExtractCallable,
    extract_multiscale_slice_embeddings_sync,
    extract_query_embedding_with_timeout,
)
from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.security import UserContext
from app.core.storage import StorageManager, get_storage
from app.models.channel import OpsChannelInventorySnap
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.visual import VisAssetPackage
from app.schemas.common import to_shanghai_iso
from app.schemas.cs import (
    CsChannelCode,
    CsImageSearchMatchItem,
    CsImageSearchResponse,
    CsImageSearchStatsResponse,
    CsSalesStatus,
    CsStockStatus,
    CsVisualVectorIndexRequest,
    CsVisualVectorIndexResponse,
)
from app.services.cs_service import CANONICAL_CHANNELS, _clamp_channel_inventory
from app.services.visual_package_service import _resolve_white_bg_preview_path

logger = logging.getLogger(__name__)

MAX_QUERY_IMAGE_BYTES = 10 * 1024 * 1024
_DEFAULT_LOW_CONFIDENCE_THRESHOLD = Decimal("0.6500")
_IMAGE_SEARCH_SLA_MS = 3000
_FOUR_DP = Decimal("0.0001")
_ONE_DP = Decimal("0.1")
_HUNDRED = Decimal("100")

_UPSERT_SLICE_VECTOR_SQL = text(
    """
    INSERT INTO vis_image_vector_index (
        package_id,
        spu_id,
        spu_code,
        slice_key,
        slice_type,
        slice_label,
        source_url,
        source_sha256,
        embedding_model,
        embedding,
        created_by,
        updated_by,
        version,
        is_deleted
    ) VALUES (
        :package_id,
        :spu_id,
        :spu_code,
        :slice_key,
        :slice_type,
        :slice_label,
        :source_url,
        :source_sha256,
        :embedding_model,
        CAST(:embedding AS vector(512)),
        :actor_id,
        :actor_id,
        1,
        FALSE
    )
    ON CONFLICT (package_id, slice_key)
    DO UPDATE SET
        spu_code = EXCLUDED.spu_code,
        slice_type = EXCLUDED.slice_type,
        slice_label = EXCLUDED.slice_label,
        source_url = EXCLUDED.source_url,
        source_sha256 = EXCLUDED.source_sha256,
        embedding_model = EXCLUDED.embedding_model,
        embedding = EXCLUDED.embedding,
        updated_at = CURRENT_TIMESTAMP,
        updated_by = EXCLUDED.updated_by,
        version = vis_image_vector_index.version + 1,
        is_deleted = FALSE
    """
)

_SOFT_DEACTIVATE_STALE_SLICES_SQL = text(
    """
    UPDATE vis_image_vector_index
    SET is_deleted = TRUE,
        updated_at = CURRENT_TIMESTAMP,
        updated_by = :actor_id,
        version = version + 1
    WHERE package_id = :package_id
      AND is_deleted = FALSE
      AND NOT (slice_key = ANY(:active_keys))
    """
)

_PGVECTOR_TOP_SPU_SEARCH_SQL = text(
    """
    WITH ranked_slices AS (
        SELECT
            v.spu_id,
            v.spu_code,
            v.package_id,
            v.slice_type,
            v.slice_label,
            v.source_url,
            (1.0 - (v.embedding <=> CAST(:query_vec AS vector(512)))) AS similarity,
            ROW_NUMBER() OVER (
                PARTITION BY v.spu_id
                ORDER BY (v.embedding <=> CAST(:query_vec AS vector(512))) ASC, v.id ASC
            ) AS rn
        FROM vis_image_vector_index v
        JOIN vis_asset_package p
          ON p.id = v.package_id
         AND p.is_deleted = FALSE
         AND p.is_current = TRUE
        JOIN prod_spu_master s
          ON s.id = v.spu_id
         AND s.is_deleted = FALSE
        WHERE v.is_deleted = FALSE
    )
    SELECT spu_id, spu_code, package_id, slice_type, slice_label, source_url, similarity
    FROM ranked_slices
    WHERE rn = 1
    ORDER BY similarity DESC, spu_id ASC
    LIMIT :top_k
    """
)


def decode_cs_image_base64(raw_b64: str) -> bytes:
    """Decode base64 / DataURL screenshot payload enforcing non-empty <= 10MB limit."""
    cleaned = raw_b64.strip()
    if "," in cleaned and cleaned.lower().startswith("data:"):
        cleaned = cleaned.split(",", 1)[1].strip()
    try:
        data = base64.b64decode(cleaned, validate=True)
    except Exception as exc:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "Base64 图片编码格式非法") from exc
    if not data:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "上传图片内容为空")
    if len(data) > MAX_QUERY_IMAGE_BYTES:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "以图搜款单张截图不得超过 10MB")
    return data


def _extract_bucket_and_key(entry: Any, biz_bucket: str, raw_bucket: str) -> tuple[str | None, str | None, str]:
    if isinstance(entry, dict):
        url_val = str(entry.get("url") or "").strip()
        key_val = entry.get("key")
        bucket_val = str(entry.get("bucket") or "").strip()
        if isinstance(key_val, str) and key_val.strip():
            bkt = bucket_val or (
                raw_bucket if url_val.startswith(f"s3://{raw_bucket}/") else biz_bucket
            )
            return bkt, key_val.strip(), url_val or f"s3://{bkt}/{key_val.strip()}"
    else:
        url_val = str(entry or "").strip()

    for bkt in (biz_bucket, raw_bucket):
        prefix = f"s3://{bkt}/"
        if url_val.startswith(prefix):
            return bkt, url_val[len(prefix) :], url_val
    return None, None, url_val


def _resolve_public_preview_url(
    spu_code: str,
    pkg: VisAssetPackage,
    biz_bucket: str,
) -> str | None:
    wb_urls = dict(pkg.white_bg_urls_json or {})
    wb_preview = _resolve_white_bg_preview_path(spu_code, wb_urls, biz_bucket)
    if wb_preview:
        return wb_preview
    if pkg.raw_sha256_hash and (pkg.raw_archive_urls_json or []):
        return f"/api/v1/visual/packages/{spu_code}/raw-preview"
    for item in (pkg.main_1x1_urls_json or []) + (pkg.main_3x4_urls_json or []):
        url_val = str(item.get("url") if isinstance(item, dict) else item or "").strip()
        if url_val.startswith(("https://", "http://", "/api/")):
            return url_val
    return None


async def _collect_storage_images_for_package(
    pkg: VisAssetPackage,
    storage: StorageManager,
) -> list[tuple[str, str, str, bytes, str | None]]:
    """Fetch available MinIO images from biz-assets & raw-vault (read-only) for multi-scale indexing."""
    biz_bucket = storage._settings.S3_BUCKET_BIZ_ASSETS
    raw_bucket = storage._settings.S3_BUCKET_RAW_VAULT
    candidates: list[tuple[str, str, str, str, str | None]] = []

    # 1. Preferred white-bg master or first crop in biz-assets
    wb_map = dict(pkg.white_bg_urls_json or {})
    wb_entry = wb_map.get("aligned_master") or wb_map.get("tmall_white_bg_800") or next(iter(wb_map.values()), None)
    if wb_entry is not None:
        bkt, key, url = _extract_bucket_and_key(wb_entry, biz_bucket, raw_bucket)
        if bkt and key:
            candidates.append(("white_bg", "WHITE_BG", bkt, key, url))

    # 2. First 1:1 or 3:4 main image in biz-assets
    for idx, entry in enumerate((pkg.main_1x1_urls_json or [])[:1]):
        bkt, key, url = _extract_bucket_and_key(entry, biz_bucket, raw_bucket)
        if bkt and key:
            candidates.append((f"main_1x1_{idx}", "FULL_GARMENT", bkt, key, url))

    # 3. Detail slices (up to 4)
    for idx, entry in enumerate((pkg.detail_slices_json or [])[:4]):
        bkt, key, url = _extract_bucket_and_key(entry, biz_bucket, raw_bucket)
        if bkt and key:
            candidates.append((f"detail_{idx}", "DETAIL_SLICE", bkt, key, url))

    # 4. Fallback: archived studio raw photo from read-only raw-vault if no white-bg/main S3 image exists
    if not candidates and (pkg.raw_archive_urls_json or []):
        raw_entry = pkg.raw_archive_urls_json[-1]
        bkt, key, url = _extract_bucket_and_key(raw_entry, biz_bucket, raw_bucket)
        if bkt and key:
            candidates.append(("raw_studio", "FULL_GARMENT", bkt, key, url))

    loaded: list[tuple[str, str, str, bytes, str | None]] = []
    for base_key, stype, bkt, key, raw_url in candidates:
        try:
            data = (
                await storage.get_raw_vault_object(key)
                if bkt == raw_bucket
                else await storage.get_biz_asset(key)
            )
            if data:
                loaded.append((base_key, stype, raw_url or f"s3://{bkt}/{key}", data, None))
        except Exception as exc:
            logger.warning("Skipping unreachable storage asset (%s/%s) during vector indexing: %s", bkt, key, exc)
    return loaded


def _to_shanghai(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(SHANGHAI_TZ)
    return now.astimezone(SHANGHAI_TZ) if now.tzinfo else now.replace(tzinfo=SHANGHAI_TZ)


async def index_visual_package_vectors(
    session: AsyncSession,
    user_ctx: UserContext,
    req: CsVisualVectorIndexRequest,
    *,
    client_ip: str = "",
    storage: StorageManager | None = None,
    now: datetime | None = None,
) -> CsVisualVectorIndexResponse:
    """Extract multi-scale 512-dim vectors & upsert into PG16 pgvector HNSW (zero DELETE)."""
    current = _to_shanghai(now)
    current_iso = to_shanghai_iso(current)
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
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"商品 SPU 不存在: {norm_spu}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    pkg_stmt = select(VisAssetPackage).where(
        VisAssetPackage.spu_id == spu.id,
        VisAssetPackage.is_deleted.is_(False),
    )
    if req.package_id is not None:
        pkg_stmt = pkg_stmt.where(VisAssetPackage.id == req.package_id)
    else:
        pkg_stmt = pkg_stmt.where(VisAssetPackage.is_current.is_(True))
    pkg = (
        await session.execute(pkg_stmt.order_by(VisAssetPackage.package_version.desc()).limit(1))
    ).scalar_one_or_none()
    if pkg is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"货号 {norm_spu} 尚未建立视觉素材包，无法写入视觉向量索引",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    # Gather source images (direct base64 inputs + optional MinIO assets)
    source_images: list[tuple[str, str, str, bytes, str | None]] = []
    for idx, img_in in enumerate(req.images):
        raw_bytes = decode_cs_image_base64(img_in.image_base64)
        source_images.append(
            (
                f"upload_{idx}_{img_in.slice_type.lower()}"[:44],
                img_in.slice_type,
                (img_in.source_url or f"upload://{norm_spu}/{idx}")[:512],
                raw_bytes,
                img_in.slice_label,
            )
        )

    if req.include_storage_assets:
        mgr = storage if storage is not None else get_storage()
        stored = await _collect_storage_images_for_package(pkg, mgr)
        source_images.extend(stored)

    if not source_images:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"货号 {norm_spu} 暂无可提取特征向量的本地/对象存储图像素材",
        )

    all_slices: list[IndexedSliceVector] = []
    for base_key, stype, src_url, img_bytes, custom_label in source_images:
        extracted = await asyncio.to_thread(
            extract_multiscale_slice_embeddings_sync,
            img_bytes,
            base_slice_key=base_key,
            primary_slice_type=stype,
            source_url=src_url,
            custom_label=custom_label,
        )
        all_slices.extend(extracted)

    # Deduplicate by slice_key while preserving order
    unique_slices: dict[str, IndexedSliceVector] = {}
    for sl in all_slices:
        unique_slices[sl.slice_key] = sl
    active_slices = list(unique_slices.values())
    active_keys = [s.slice_key for s in active_slices]

    for sl in active_slices:
        await session.execute(
            _UPSERT_SLICE_VECTOR_SQL,
            {
                "package_id": pkg.id,
                "spu_id": spu.id,
                "spu_code": norm_spu,
                "slice_key": sl.slice_key,
                "slice_type": sl.slice_type,
                "slice_label": sl.slice_label,
                "source_url": sl.source_url,
                "source_sha256": sl.source_sha256,
                "embedding_model": EMBEDDING_MODEL_NAME,
                "embedding": sl.vector_literal,
                "actor_id": user_ctx.user_id,
            },
        )

    # Soft-deactivate any removed slice keys (ZERO physical DELETE!)
    await session.execute(
        _SOFT_DEACTIVATE_STALE_SLICES_SQL,
        {
            "package_id": pkg.id,
            "active_keys": active_keys,
            "actor_id": user_ctx.user_id,
        },
    )

    # Mirror index metadata summary on vis_asset_package.image_feature_embedding
    pkg.image_feature_embedding = {
        "embedding_model": EMBEDDING_MODEL_NAME,
        "embedding_dim": EMBEDDING_DIM,
        "index_type": "HNSW_COSINE",
        "indexed_slice_count": len(active_slices),
        "slice_keys": active_keys,
        "indexed_at": current_iso,
    }
    pkg.updated_by = user_ctx.user_id

    audit_row = await write_audit_log(
        session,
        module_code="M06_CS_IMAGE_SEARCH",
        action_code="VISUAL_VECTORS_INDEXED",
        entity_type="vis_image_vector_index",
        entity_id=norm_spu,
        before_snapshot={},
        after_snapshot={
            "package_id": pkg.id,
            "spu_code": norm_spu,
            "indexed_slice_count": len(active_slices),
            "slice_keys": active_keys,
            "embedding_dim": EMBEDDING_DIM,
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return CsVisualVectorIndexResponse(
        spu_code=norm_spu,
        package_id=pkg.id,
        embedding_dim=EMBEDDING_DIM,
        embedding_model=EMBEDDING_MODEL_NAME,
        indexed_slice_count=len(active_slices),
        slice_keys=active_keys,
        audit_log_id=audit_row.id,
        operated_at=current_iso,
    )


async def get_image_search_stats(session: AsyncSession) -> CsImageSearchStatsResponse:
    """Return PG16 pgvector HNSW visual index readiness counts."""
    row = (
        await session.execute(
            text(
                """
                SELECT
                    COUNT(DISTINCT v.spu_id) AS spu_cnt,
                    COUNT(*) AS vec_cnt
                FROM vis_image_vector_index v
                JOIN vis_asset_package p
                  ON p.id = v.package_id
                 AND p.is_deleted = FALSE
                 AND p.is_current = TRUE
                JOIN prod_spu_master s
                  ON s.id = v.spu_id
                 AND s.is_deleted = FALSE
                WHERE v.is_deleted = FALSE
                """
            )
        )
    ).one()
    return CsImageSearchStatsResponse(
        indexed_spu_count=int(row.spu_cnt or 0),
        indexed_vector_count=int(row.vec_cnt or 0),
        embedding_dim=EMBEDDING_DIM,
        index_type="HNSW_COSINE",
        sla_ms=_IMAGE_SEARCH_SLA_MS,
    )


async def search_similar_styles_by_image(
    session: AsyncSession,
    *,
    image_bytes: bytes,
    top_k: int = 5,
    channel_code: CsChannelCode | None = None,
    extract_callable: QueryExtractCallable | None = None,
    low_confidence_threshold: Decimal = _DEFAULT_LOW_CONFIDENCE_THRESHOLD,
    now: datetime | None = None,
) -> CsImageSearchResponse:
    """Execute PG16 pgvector HNSW cosine search returning TOP K styles with clamped live stock."""
    _ = channel_code  # Reserved for client-side channel emphasis; all 4 channels always returned
    t0 = time.perf_counter()
    current = _to_shanghai(now)
    current_iso = to_shanghai_iso(current)

    if not image_bytes:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "以图搜款上传的图片为空")
    if len(image_bytes) > MAX_QUERY_IMAGE_BYTES:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "以图搜款单张截图不得超过 10MB")

    threshold = low_confidence_threshold.quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
    stats = await get_image_search_stats(session)

    q_res = await extract_query_embedding_with_timeout(
        image_bytes,
        extract_callable=extract_callable,
    )
    if q_res.degraded_to_manual or not q_res.vector_literal:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return CsImageSearchResponse(
            elapsed_ms=elapsed_ms,
            sla_ms=_IMAGE_SEARCH_SLA_MS,
            within_sla=elapsed_ms <= _IMAGE_SEARCH_SLA_MS,
            low_confidence_threshold=f"{threshold:.4f}",
            low_confidence_warning=True,
            manual_guidance_tip=q_res.manual_guidance_tip or DEFAULT_MANUAL_GUIDANCE_TIP,
            degraded_to_manual=True,
            degraded_reason=q_res.degraded_reason,
            indexed_spu_count=stats.indexed_spu_count,
            top_matches=[],
            operated_at=current_iso,
        )

    rows = (
        await session.execute(
            _PGVECTOR_TOP_SPU_SEARCH_SQL,
            {
                "query_vec": q_res.vector_literal,
                "top_k": max(1, min(20, int(top_k))),
            },
        )
    ).all()

    if not rows:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return CsImageSearchResponse(
            elapsed_ms=elapsed_ms,
            sla_ms=_IMAGE_SEARCH_SLA_MS,
            within_sla=elapsed_ms <= _IMAGE_SEARCH_SLA_MS,
            low_confidence_threshold=f"{threshold:.4f}",
            low_confidence_warning=True,
            manual_guidance_tip=(
                "当前视觉向量库尚无已建索引款式，请先完成商品素材包归集建索，或改用货号/关键词检索。"
            ),
            degraded_to_manual=False,
            indexed_spu_count=stats.indexed_spu_count,
            top_matches=[],
            operated_at=current_iso,
        )

    matched_spu_ids = [int(r.spu_id) for r in rows]
    matched_pkg_ids = [int(r.package_id) for r in rows]

    # Strict CS allowlist projection on ProdSpuMaster (0 supplier/cost columns!)
    spu_rows = (
        await session.execute(
            select(
                ProdSpuMaster.id,
                ProdSpuMaster.spu_code,
                ProdSpuMaster.spu_name,
                ProdSpuMaster.standard_title,
                ProdSpuMaster.category_path,
                ProdSpuMaster.master_status,
                ProdSpuMaster.promotion_paused,
                ProdSpuMaster.default_ship_window,
            ).where(
                ProdSpuMaster.id.in_(matched_spu_ids),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).all()
    spu_by_id = {int(s.id): s for s in spu_rows}

    pkg_rows = (
        await session.execute(
            select(VisAssetPackage).where(
                VisAssetPackage.id.in_(matched_pkg_ids),
                VisAssetPackage.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    pkg_by_id = {int(p.id): p for p in pkg_rows}

    # Strict allowlist SKU + inventory aggregation with negative clamping >= 0
    sku_rows = (
        await session.execute(
            select(
                ProdSkuMaster.id,
                ProdSkuMaster.spu_id,
                ProdSkuMaster.safety_stock_threshold,
            ).where(
                ProdSkuMaster.spu_id.in_(matched_spu_ids),
                ProdSkuMaster.is_deleted.is_(False),
            )
        )
    ).all()
    sku_ids = [int(sk.id) for sk in sku_rows]
    inv_by_sku_id: dict[int, tuple[int, dict[str, Any]]] = {}
    if sku_ids:
        inv_rows = (
            await session.execute(
                select(
                    OpsChannelInventorySnap.sku_id,
                    OpsChannelInventorySnap.raw_sellable_pool_qty,
                    OpsChannelInventorySnap.channel_sellable_json,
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
            )

    spu_channel_stocks: dict[int, dict[str, int]] = {
        sid: {ch: 0 for ch in CANONICAL_CHANNELS} for sid in matched_spu_ids
    }
    spu_total_stock: dict[int, int] = {sid: 0 for sid in matched_spu_ids}
    spu_safety_sum: dict[int, int] = {sid: 0 for sid in matched_spu_ids}

    for sk in sku_rows:
        sid = int(sk.spu_id)
        spu_safety_sum[sid] += max(0, int(sk.safety_stock_threshold or 0))
        inv_entry = inv_by_sku_id.get(int(sk.id))
        if inv_entry is not None:
            raw_pool, chan_json = inv_entry
            clamped_ch, qty_total = _clamp_channel_inventory(raw_pool, chan_json)
            for ch in CANONICAL_CHANNELS:
                spu_channel_stocks[sid][ch] += clamped_ch[ch]
            spu_total_stock[sid] += qty_total

    biz_bucket = get_settings().S3_BUCKET_BIZ_ASSETS
    matches: list[CsImageSearchMatchItem] = []

    for idx, r in enumerate(rows, start=1):
        sid = int(r.spu_id)
        spu = spu_by_id.get(sid)
        if spu is None:
            continue
        pkg = pkg_by_id.get(int(r.package_id))
        raw_sim = r.similarity if r.similarity is not None else 0.0
        clamped_sim = max(0.0, min(1.0, raw_sim))
        sim_dec = Decimal(f"{clamped_sim:.6f}").quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
        sim_pct = (sim_dec * _HUNDRED).quantize(_ONE_DP, rounding=ROUND_HALF_UP)

        total_qty = max(0, spu_total_stock.get(sid, 0))
        ch_map = spu_channel_stocks.get(sid, {ch: 0 for ch in CANONICAL_CHANNELS})
        safety_th = spu_safety_sum.get(sid, 0)
        if total_qty <= 0:
            stock_status: CsStockStatus = "OUT_OF_STOCK"
        elif safety_th > 0 and total_qty <= safety_th:
            stock_status = "LOW_STOCK"
        else:
            stock_status = "IN_STOCK"

        if str(spu.master_status) != "VALIDATED_ACTIVE":
            sales_status: CsSalesStatus = "DRAFT"
        elif bool(spu.promotion_paused):
            sales_status = "PROMO_PAUSED"
        elif total_qty <= 0:
            sales_status = "OUT_OF_STOCK"
        else:
            sales_status = "ON_SALE"

        slice_type = str(r.slice_type or "FULL_GARMENT")
        slice_label = str(r.slice_label or "").strip() or SLICE_TYPE_LABELS.get(slice_type, "全衣主图")
        main_preview = (
            _resolve_public_preview_url(str(spu.spu_code), pkg, biz_bucket)
            if pkg is not None
            else None
        )

        matches.append(
            CsImageSearchMatchItem(
                rank=idx,
                spu_code=str(spu.spu_code),
                spu_name=str(spu.spu_name),
                standard_title=str(spu.standard_title or ""),
                category_name=str(spu.category_path or ""),
                main_image_url=main_preview,
                matched_slice_type=slice_type,
                matched_slice_label=slice_label,
                similarity_score=f"{sim_dec:.4f}",
                similarity_pct=f"{sim_pct:.1f}",
                total_available_stock=total_qty,
                in_stock_qty=total_qty,
                channel_stocks=ch_map,
                stock_status=stock_status,
                sales_status=sales_status,
                master_status=str(spu.master_status),
                promotion_paused=bool(spu.promotion_paused),
                default_ship_window=str(spu.default_ship_window or "48H"),
                is_low_confidence=(sim_dec < threshold),
            )
        )

    top_low_conf = (not matches) or matches[0].is_low_confidence
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    return CsImageSearchResponse(
        elapsed_ms=elapsed_ms,
        sla_ms=_IMAGE_SEARCH_SLA_MS,
        within_sla=elapsed_ms <= _IMAGE_SEARCH_SLA_MS,
        low_confidence_threshold=f"{threshold:.4f}",
        low_confidence_warning=top_low_conf,
        manual_guidance_tip=DEFAULT_MANUAL_GUIDANCE_TIP if top_low_conf else "",
        degraded_to_manual=False,
        indexed_spu_count=stats.indexed_spu_count,
        top_matches=matches,
        operated_at=current_iso,
    )
