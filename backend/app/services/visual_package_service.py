"""Business services for API-017 five-slot visual media package collection (REQ-020 / RULE-018)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.config import get_settings
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import UserContext
from app.core.storage import StorageManager, get_storage
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.visual import VisAssetPackage
from app.rules.rule_loader import RuleConfig, RuleLoader
from app.schemas.common import PaginatedData, to_shanghai_iso
from app.schemas.visual_listing import (
    PackageCompleteStatus,
    VisualAssetMeta,
    VisualPackageCollectRequest,
    VisualPackageCollectResponse,
    VisualPackageCollectResult,
    VisualPackageDetail,
    VisualPackageItemInput,
    VisualPackageSummary,
)
from app.tasks.visual_tasks import VectorIndexDispatcher, dispatch_visual_vector_indexing

_HUNDRED = Decimal("100")
_RATIO_1_1 = Decimal("1")
_RATIO_3_4 = Decimal("0.75")
_TWO_DP = Decimal("0.01")
_FOUR_DP = Decimal("0.0001")
_DEFAULT_CHK032_MAX_DELTA_E = Decimal("2.50")
_DEFAULT_CHK032_MIN_SSIM = Decimal("0.9800")
_IMAGE_EXTS: tuple[str, ...] = (".jpg", ".jpeg", ".png", ".webp")
_CUSTOM_BENCHMARK_KEYS: frozenset[str] = frozenset(
    {"updated_at", "updated_by_name", "color_temp_k", "exposure_ev", "color_family", "min_texture_ssim"}
)


def resolve_chk032_thresholds(
    bench: dict[str, Any] | None,
    chk032_cfg: RuleConfig | None,
) -> tuple[Decimal, Decimal]:
    """Resolve dynamic CHK-032 (max_delta_e, min_texture_ssim) with custom benchmark override.

    An untouched DDL column default (`{"max_delta_e": 2.5}` with no designer customization keys)
    defers to the live `cfg_check_rule_dict(CHK-032)` threshold so dynamic rule updates take
    effect immediately across all uncustomized visual packages.
    """
    rule_de = (
        chk032_cfg.get_decimal("max_delta_e", _DEFAULT_CHK032_MAX_DELTA_E)
        if chk032_cfg
        else _DEFAULT_CHK032_MAX_DELTA_E
    ).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    rule_ssim = (
        chk032_cfg.get_decimal("min_texture_ssim", _DEFAULT_CHK032_MIN_SSIM)
        if chk032_cfg
        else _DEFAULT_CHK032_MIN_SSIM
    ).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)

    if not bench:
        return rule_de, rule_ssim

    is_customized = bool(set(bench.keys()) & _CUSTOM_BENCHMARK_KEYS)
    raw_de = bench.get("max_delta_e")
    eff_de = rule_de
    if raw_de is not None and (is_customized or str(raw_de) not in ("2.5", "2.50")):
        try:
            eff_de = Decimal(str(raw_de)).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            eff_de = rule_de

    raw_ssim = bench.get("min_texture_ssim")
    eff_ssim = rule_ssim
    if raw_ssim is not None:
        try:
            eff_ssim = Decimal(str(raw_ssim)).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            eff_ssim = rule_ssim

    return eff_de, eff_ssim


def _normalize_asset_entry(item: VisualAssetMeta | str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(item, VisualAssetMeta):
        return item.model_dump(exclude_none=True)
    if isinstance(item, str):
        return {"url": item.strip()}
    if isinstance(item, dict):
        return dict(item)
    return {}


def _check_ratio_decimal(width: int, height: int, target: Decimal, max_err_pct: Decimal) -> bool:
    if width <= 0 or height <= 0:
        return False
    actual = Decimal(width) / Decimal(height)
    err = (abs(actual - target) / target) * _HUNDRED
    return err <= max_err_pct


def evaluate_five_slot_package(
    *,
    main_1x1: list[Any],
    main_3x4: list[Any],
    white_bg: dict[str, Any],
    skc_color_imgs: dict[str, Any],
    detail_slices: list[Any],
    required_skc_map: dict[str, str],  # skc_color_code -> color_name
    rule_cfg: RuleConfig | None = None,
) -> dict[str, Any]:
    """Deterministic RULE-018 five-slot completeness check (pure Decimal, zero hardcoded thresholds)."""
    min_1x1_px = rule_cfg.get_int("min_1x1_px", 800) if rule_cfg else 800
    min_3x4_w = rule_cfg.get_int("min_3x4_w", 750) if rule_cfg else 750
    min_3x4_h = rule_cfg.get_int("min_3x4_h", 1000) if rule_cfg else 1000
    max_ratio_err = (
        rule_cfg.get_decimal("max_ratio_err_pct", Decimal("1.0"))
        if rule_cfg
        else Decimal("1.0")
    )

    missing_slots: list[str] = []
    slot_issues: list[str] = []

    # Slot 1: 1:1 square main images (>=800x800, ratio err <=1%)
    valid_1x1 = [_normalize_asset_entry(x) for x in main_1x1 if _normalize_asset_entry(x).get("url")]
    main_1x1_ok = len(valid_1x1) > 0
    if not main_1x1_ok:
        missing_slots.append("缺1:1主图")
    else:
        for idx, meta in enumerate(valid_1x1):
            w, h = meta.get("width"), meta.get("height")
            if (
                isinstance(w, int)
                and isinstance(h, int)
                and (
                    w < min_1x1_px
                    or h < min_1x1_px
                    or not _check_ratio_decimal(w, h, _RATIO_1_1, max_ratio_err)
                )
            ):
                main_1x1_ok = False
                slot_issues.append(
                    f"1:1主图#{idx + 1}尺寸({w}x{h})不满足 >={min_1x1_px}x{min_1x1_px} 且比例误差<={max_ratio_err}%"
                )
        if not main_1x1_ok and "1:1主图比例或像素不达标" not in missing_slots:
            missing_slots.append("1:1主图比例或像素不达标")

    # Slot 2: 3:4 vertical main images (>=750x1000, ratio err <=1%)
    valid_3x4 = [_normalize_asset_entry(x) for x in main_3x4 if _normalize_asset_entry(x).get("url")]
    main_3x4_ok = len(valid_3x4) > 0
    if not main_3x4_ok:
        missing_slots.append("缺3:4竖版主图")
    else:
        for idx, meta in enumerate(valid_3x4):
            w, h = meta.get("width"), meta.get("height")
            if (
                isinstance(w, int)
                and isinstance(h, int)
                and (
                    w < min_3x4_w
                    or h < min_3x4_h
                    or not _check_ratio_decimal(w, h, _RATIO_3_4, max_ratio_err)
                )
            ):
                main_3x4_ok = False
                slot_issues.append(
                    f"3:4主图#{idx + 1}尺寸({w}x{h})不满足 >={min_3x4_w}x{min_3x4_h} 且比例误差<={max_ratio_err}%"
                )
        if not main_3x4_ok and "3:4主图比例或像素不达标" not in missing_slots:
            missing_slots.append("3:4主图比例或像素不达标")

    # Slot 3: Pure white background images
    valid_wb = {
        str(k): _normalize_asset_entry(v)
        for k, v in (white_bg or {}).items()
        if _normalize_asset_entry(v).get("url")
    }
    white_bg_ok = len(valid_wb) > 0
    if not white_bg_ok:
        missing_slots.append("缺纯白底图")

    # Slot 4: Every active SKC color must have a mapped specification color image (TC-018)
    valid_skc = {
        str(k).strip(): _normalize_asset_entry(v)
        for k, v in (skc_color_imgs or {}).items()
        if _normalize_asset_entry(v).get("url")
    }
    missing_skc_colors: list[str] = []
    for skc_code, color_name in required_skc_map.items():
        has_img = (
            skc_code in valid_skc
            or color_name in valid_skc
            or skc_code.upper() in {k.upper() for k in valid_skc}
        )
        if not has_img and color_name not in missing_skc_colors:
            missing_skc_colors.append(color_name)

    skc_colors_ok = bool(required_skc_map) and len(missing_skc_colors) == 0
    if not required_skc_map:
        missing_slots.append("缺在售SKC颜色规格")
    elif missing_skc_colors:
        for col in missing_skc_colors:
            missing_slots.append(f"缺SKU颜色图: {col}")

    # Slot 5: Detail slices (including optional size-chart slice indicator)
    valid_details = [
        _normalize_asset_entry(x) for x in detail_slices if _normalize_asset_entry(x).get("url")
    ]
    detail_slices_ok = len(valid_details) > 0
    has_size_chart = any(
        bool(d.get("is_size_chart")) or ("size" in str(d.get("url", "")).lower())
        for d in valid_details
    )
    if not detail_slices_ok:
        missing_slots.append("缺详情页切片")

    is_complete = (
        main_1x1_ok and main_3x4_ok and white_bg_ok and skc_colors_ok and detail_slices_ok
    )
    return {
        "is_complete": is_complete,
        "package_complete_status": "COMPLETE" if is_complete else "INCOMPLETE",
        "main_1x1_ok": main_1x1_ok,
        "main_3x4_ok": main_3x4_ok,
        "white_bg_ok": white_bg_ok,
        "skc_colors_ok": skc_colors_ok,
        "detail_slices_ok": detail_slices_ok,
        "has_size_chart_slice": has_size_chart,
        "missing_skc_colors": missing_skc_colors,
        "missing_slots": missing_slots,
        "slot_issues": slot_issues,
        "detail_slices_cnt": len(valid_details),
    }


def _scan_minio_prefix_sync(
    storage: StorageManager,
    prefix: str,
    spu_code: str,
    required_skc_map: dict[str, str],
) -> VisualPackageItemInput:
    """List MinIO biz-assets prefix and classify keys into the 5 RULE-018 slots."""
    clean_prefix = prefix.strip().lstrip("/")
    if not clean_prefix.endswith("/"):
        clean_prefix = f"{clean_prefix}/"
    spu_prefix = (
        clean_prefix
        if spu_code.lower() in clean_prefix.lower()
        else f"{clean_prefix}{spu_code}/"
    )
    bucket = storage._settings.S3_BUCKET_BIZ_ASSETS
    resp = storage.default_client.list_objects_v2(Bucket=bucket, Prefix=spu_prefix)
    contents = resp.get("Contents") or []

    main_1x1: list[VisualAssetMeta | str] = []
    main_3x4: list[VisualAssetMeta | str] = []
    white_bg: dict[str, VisualAssetMeta | str] = {}
    skc_imgs: dict[str, VisualAssetMeta | str] = {}
    details: list[VisualAssetMeta | str] = []

    for obj in contents:
        key = str(obj.get("Key", ""))
        lower = key.lower()
        if not any(lower.endswith(ext) for ext in _IMAGE_EXTS):
            continue
        url = f"s3://{bucket}/{key}"
        if "1x1" in lower or "square" in lower:
            main_1x1.append(VisualAssetMeta(url=url, width=800, height=800))
        elif "3x4" in lower or "vertical" in lower:
            main_3x4.append(VisualAssetMeta(url=url, width=750, height=1000))
        elif "white" in lower or "wb" in lower:
            white_bg["800x800"] = VisualAssetMeta(url=url, width=800, height=800, bg_white_ok=True)
        elif "detail" in lower or "slice" in lower or "size" in lower:
            details.append(VisualAssetMeta(url=url, is_size_chart=("size" in lower)))
        else:
            for skc_code, color_name in required_skc_map.items():
                if skc_code.lower() in lower or color_name in key:
                    skc_imgs[skc_code] = VisualAssetMeta(url=url, detected_color=color_name)
                    break

    return VisualPackageItemInput(
        spu_code=spu_code,
        main_1x1_assets=main_1x1,
        main_3x4_assets=main_3x4,
        white_bg_assets=white_bg,
        skc_color_imgs=skc_imgs,
        detail_slices=details,
    )


async def _load_required_skc_maps(
    session: AsyncSession,
    spu_ids: list[int],
) -> dict[int, dict[str, str]]:
    if not spu_ids:
        return {}
    skus = (
        await session.execute(
            select(
                ProdSkuMaster.spu_id,
                ProdSkuMaster.skc_color_code,
                ProdSkuMaster.color_name,
            )
            .where(
                ProdSkuMaster.spu_id.in_(spu_ids),
                ProdSkuMaster.is_deleted.is_(False),
            )
            .order_by(ProdSkuMaster.id.asc())
        )
    ).all()
    maps: dict[int, dict[str, str]] = {sid: {} for sid in spu_ids}
    for r in skus:
        maps[int(r.spu_id)][str(r.skc_color_code).strip()] = str(r.color_name).strip()
    return maps


def _is_biz_asset_s3_entry(entry: Any, biz_bucket: str) -> bool:
    """Return True only when white-bg entry points to a real MinIO biz-assets S3 object."""
    prefix = f"s3://{biz_bucket}/"
    if isinstance(entry, dict):
        key_val = entry.get("key")
        if isinstance(key_val, str) and key_val.strip():
            return True
        url_val = str(entry.get("url") or "")
        return url_val.startswith(prefix)
    return isinstance(entry, str) and entry.startswith(prefix)


def _resolve_white_bg_preview_path(
    spu_code: str,
    wb_urls: dict[str, Any],
    biz_bucket: str,
) -> str | None:
    if not wb_urls:
        return None
    if "aligned_master" in wb_urls and _is_biz_asset_s3_entry(
        wb_urls["aligned_master"], biz_bucket
    ):
        return f"/api/v1/visual/packages/{spu_code}/white-bg-preview/aligned_master"
    for crop_key, entry in wb_urls.items():
        if _is_biz_asset_s3_entry(entry, biz_bucket):
            return f"/api/v1/visual/packages/{spu_code}/white-bg-preview/{crop_key}"
    return None


def _pkg_to_summary(
    pkg: VisAssetPackage,
    spu: ProdSpuMaster,
    required_skc_map: dict[str, str],
    rule_cfg: RuleConfig | None,
    chk032_cfg: RuleConfig | None = None,
) -> VisualPackageSummary:
    ev = evaluate_five_slot_package(
        main_1x1=list(pkg.main_1x1_urls_json or []),
        main_3x4=list(pkg.main_3x4_urls_json or []),
        white_bg=dict(pkg.white_bg_urls_json or {}),
        skc_color_imgs=dict(pkg.skc_color_imgs_json or {}),
        detail_slices=list(pkg.detail_slices_json or []),
        required_skc_map=required_skc_map,
        rule_cfg=rule_cfg,
    )
    comp_status: PackageCompleteStatus = (
        "COMPLETE" if pkg.package_complete_status == "COMPLETE" else "INCOMPLETE"
    )
    bench = dict(pkg.lighting_benchmark_json or {})
    wb_meta = bench.get("white_bg_pipeline_meta")
    meta_dict = wb_meta if isinstance(wb_meta, dict) else {}
    wb_urls = dict(pkg.white_bg_urls_json or {})
    biz_bucket = get_settings().S3_BUCKET_BIZ_ASSETS
    aligned_preview = _resolve_white_bg_preview_path(spu.spu_code, wb_urls, biz_bucket)
    eff_max_de, eff_min_ssim = resolve_chk032_thresholds(bench, chk032_cfg)
    corner_raw = meta_dict.get("bg_corner_rgb")
    corner_rgb = (
        [int(x) for x in corner_raw[:3]]
        if isinstance(corner_raw, list) and len(corner_raw) >= 3
        else None
    )
    return VisualPackageSummary(
        package_id=pkg.id,
        spu_id=pkg.spu_id,
        spu_code=spu.spu_code,
        spu_name=spu.spu_name,
        master_status=spu.master_status,
        package_version=pkg.package_version,
        is_current=pkg.is_current,
        package_complete_status=comp_status,
        is_complete=(comp_status == "COMPLETE"),
        main_1x1_ok=bool(ev["main_1x1_ok"]),
        main_3x4_ok=bool(ev["main_3x4_ok"]),
        white_bg_ok=bool(ev["white_bg_ok"]),
        skc_colors_ok=bool(ev["skc_colors_ok"]),
        detail_slices_ok=bool(ev["detail_slices_ok"]),
        has_size_chart_slice=bool(ev["has_size_chart_slice"]),
        missing_skc_colors=list(ev["missing_skc_colors"]),
        missing_slots=list(ev["missing_slots"]),
        slot_issues=list(ev["slot_issues"]),
        main_1x1_cnt=len(pkg.main_1x1_urls_json or []),
        main_3x4_cnt=len(pkg.main_3x4_urls_json or []),
        white_bg_cnt=len(pkg.white_bg_urls_json or {}),
        skc_color_cnt=len(pkg.skc_color_imgs_json or {}),
        required_skc_cnt=len(required_skc_map),
        detail_slices_cnt=int(ev["detail_slices_cnt"]),
        raw_sha256_hash=pkg.raw_sha256_hash,
        raw_archive_cnt=len(pkg.raw_archive_urls_json or []),
        measured_delta_e=(
            f"{pkg.measured_delta_e:.2f}" if pkg.measured_delta_e is not None else None
        ),
        texture_ssim_score=(
            f"{pkg.texture_ssim_score:.4f}" if pkg.texture_ssim_score is not None else None
        ),
        max_delta_e=f"{eff_max_de:.2f}",
        min_texture_ssim=f"{eff_min_ssim:.4f}",
        color_audit_status=pkg.color_audit_status,
        white_bg_route_mode=pkg.white_bg_route_mode,
        craft_complexity_tag=spu.craft_complexity_tag,
        routing_reason=str(meta_dict.get("routing_reason") or ""),
        ssim_circuit_broken=bool(meta_dict.get("ssim_circuit_broken", False)),
        bg_pure_white_ok=bool(meta_dict.get("bg_pure_white_ok", False)),
        bg_corner_rgb=corner_rgb,
        aligned_master_preview_path=aligned_preview,
        version=pkg.version,
        updated_at=to_shanghai_iso(pkg.updated_at),
    )


async def list_visual_packages(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    package_complete_status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedData[VisualPackageSummary]:
    """Paginated current five-slot visual asset packages for PAGE-008."""
    stmt = (
        select(VisAssetPackage, ProdSpuMaster)
        .join(ProdSpuMaster, VisAssetPackage.spu_id == ProdSpuMaster.id)
        .where(
            VisAssetPackage.is_deleted.is_(False),
            VisAssetPackage.is_current.is_(True),
            ProdSpuMaster.is_deleted.is_(False),
        )
    )
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            ProdSpuMaster.spu_code.ilike(kw) | ProdSpuMaster.spu_name.ilike(kw)
        )
    if package_complete_status is not None:
        st = package_complete_status.strip().upper()
        if st not in ("COMPLETE", "INCOMPLETE"):
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法齐套状态枚举: {package_complete_status}")
        stmt = stmt.where(VisAssetPackage.package_complete_status == st)

    all_rows = (
        await session.execute(stmt.order_by(VisAssetPackage.updated_at.desc(), VisAssetPackage.id.desc()))
    ).all()
    total = len(all_rows)
    page_rows = all_rows[(page - 1) * page_size : page * page_size]

    spu_ids = [int(spu.id) for _, spu in page_rows]
    skc_maps = await _load_required_skc_maps(session, spu_ids)
    rule_cfg = await RuleLoader.get_rule(session, "CHK-025")
    chk032_cfg = await RuleLoader.get_rule(session, "CHK-032")

    records = [
        _pkg_to_summary(pkg, spu, skc_maps.get(spu.id, {}), rule_cfg, chk032_cfg)
        for pkg, spu in page_rows
    ]
    return PaginatedData[VisualPackageSummary](
        total=total,
        page=page,
        page_size=page_size,
        records=records,
    )


async def get_visual_package_detail(
    session: AsyncSession,
    spu_code: str,
) -> VisualPackageDetail:
    """Return current visual package detail + five-slot payload for one SPU."""
    norm_code = spu_code.strip().upper()
    row = (
        await session.execute(
            select(VisAssetPackage, ProdSpuMaster)
            .join(ProdSpuMaster, VisAssetPackage.spu_id == ProdSpuMaster.id)
            .where(
                ProdSpuMaster.spu_code == norm_code,
                ProdSpuMaster.is_deleted.is_(False),
                VisAssetPackage.is_deleted.is_(False),
                VisAssetPackage.is_current.is_(True),
            )
            .order_by(VisAssetPackage.package_version.desc())
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"未找到货号 {norm_code} 对应的视觉素材齐套包",
            http_status=status.HTTP_404_NOT_FOUND,
        )
    pkg, spu = row
    skc_maps = await _load_required_skc_maps(session, [spu.id])
    req_skc = skc_maps.get(spu.id, {})
    rule_cfg = await RuleLoader.get_rule(session, "CHK-025")
    chk032_cfg = await RuleLoader.get_rule(session, "CHK-032")
    base = _pkg_to_summary(pkg, spu, req_skc, rule_cfg, chk032_cfg)
    return VisualPackageDetail(
        **base.model_dump(),
        raw_archive_urls_json=list(pkg.raw_archive_urls_json or []),
        lighting_benchmark_json=dict(pkg.lighting_benchmark_json or {}),
        main_1x1_urls_json=list(pkg.main_1x1_urls_json or []),
        main_3x4_urls_json=list(pkg.main_3x4_urls_json or []),
        white_bg_urls_json=dict(pkg.white_bg_urls_json or {}),
        skc_color_imgs_json=dict(pkg.skc_color_imgs_json or {}),
        detail_slices_json=list(pkg.detail_slices_json or []),
        required_skc_map=req_skc,
    )


async def collect_visual_packages(
    session: AsyncSession,
    user_ctx: UserContext,
    req: VisualPackageCollectRequest,
    *,
    client_ip: str = "",
    storage: StorageManager | None = None,
    vector_index_dispatcher: VectorIndexDispatcher | None = None,
) -> VisualPackageCollectResponse:
    """API-017: Collect & evaluate five-slot media completeness (REQ-020 / RULE-018 / TC-018)."""
    if not req.items and not req.spu_codes:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            "必须传入 items[] 素材明细或 spu_codes[] + storage_prefix 执行素材归集",
        )

    item_inputs: list[VisualPackageItemInput] = list(req.items)
    target_codes = sorted(
        {
            *(it.spu_code.strip().upper() for it in item_inputs),
            *(c.strip().upper() for c in req.spu_codes if c and c.strip()),
        }
    )

    spus = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code.in_(target_codes),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    spu_by_code = {s.spu_code: s for s in spus}
    missing_codes = [c for c in target_codes if c not in spu_by_code]
    if missing_codes:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"以下商品主数据不存在: {', '.join(missing_codes)}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    # API-017 error table: SPU must be VALIDATED_ACTIVE (422 / 42212)
    inactive_codes = [c for c in target_codes if spu_by_code[c].master_status != "VALIDATED_ACTIVE"]
    if inactive_codes:
        raise BizError(
            ErrorCode.SPU_MASTER_NOT_ACTIVE,
            f"关联SPU标准主数据尚未生效(VALIDATED_ACTIVE)，禁止归集素材包: {', '.join(inactive_codes)}",
            data={"inactive_spu_codes": inactive_codes},
        )

    skc_maps = await _load_required_skc_maps(session, [s.id for s in spus])
    rule_cfg = await RuleLoader.get_rule(session, "CHK-025")

    # If spu_codes supplied without explicit items[], scan MinIO biz-assets prefix
    explicit_codes = {it.spu_code.strip().upper() for it in item_inputs}
    for code in target_codes:
        if code in explicit_codes:
            continue
        spu = spu_by_code[code]
        if req.storage_prefix:
            mgr = storage if storage is not None else get_storage()
            scanned = await asyncio.to_thread(
                _scan_minio_prefix_sync,
                mgr,
                req.storage_prefix,
                code,
                skc_maps.get(spu.id, {}),
            )
            item_inputs.append(scanned)
        else:
            item_inputs.append(VisualPackageItemInput(spu_code=code))

    results: list[VisualPackageCollectResult] = []
    complete_cnt = 0
    incomplete_cnt = 0
    last_saved_pkg: VisAssetPackage | None = None

    for item_in in item_inputs:
        code = item_in.spu_code.strip().upper()
        spu = spu_by_code[code]
        req_skc = skc_maps.get(spu.id, {})

        norm_1x1 = [_normalize_asset_entry(x) for x in item_in.main_1x1_assets if _normalize_asset_entry(x).get("url")]
        norm_3x4 = [_normalize_asset_entry(x) for x in item_in.main_3x4_assets if _normalize_asset_entry(x).get("url")]
        norm_wb = {
            str(k).strip(): _normalize_asset_entry(v)
            for k, v in item_in.white_bg_assets.items()
            if _normalize_asset_entry(v).get("url")
        }
        norm_skc = {
            str(k).strip(): _normalize_asset_entry(v)
            for k, v in item_in.skc_color_imgs.items()
            if _normalize_asset_entry(v).get("url")
        }
        norm_details = [
            _normalize_asset_entry(x)
            for x in item_in.detail_slices
            if _normalize_asset_entry(x).get("url")
        ]

        ev = evaluate_five_slot_package(
            main_1x1=norm_1x1,
            main_3x4=norm_3x4,
            white_bg=norm_wb,
            skc_color_imgs=norm_skc,
            detail_slices=norm_details,
            required_skc_map=req_skc,
            rule_cfg=rule_cfg,
        )

        existing_pkgs = list(
            (
                await session.execute(
                    select(VisAssetPackage)
                    .where(
                        VisAssetPackage.spu_id == spu.id,
                        VisAssetPackage.is_deleted.is_(False),
                    )
                    .order_by(VisAssetPackage.package_version.desc())
                )
            )
            .scalars()
            .all()
        )
        current_pkg = next((p for p in existing_pkgs if p.is_current), existing_pkgs[0] if existing_pkgs else None)

        if current_pkg is None or item_in.create_new_version:
            next_pkg_ver = (existing_pkgs[0].package_version + 1) if existing_pkgs else 1
            for prev in existing_pkgs:
                if prev.is_current:
                    prev.is_current = False
                    prev.updated_by = user_ctx.user_id
            pkg_obj = VisAssetPackage(
                spu_id=spu.id,
                spu_code=code,
                package_version=next_pkg_ver,
                is_current=True,
                raw_archive_urls_json=(
                    list(current_pkg.raw_archive_urls_json) if current_pkg else []
                ),
                raw_sha256_hash=current_pkg.raw_sha256_hash if current_pkg else None,
                main_1x1_urls_json=norm_1x1,
                main_3x4_urls_json=norm_3x4,
                white_bg_urls_json=norm_wb,
                skc_color_imgs_json=norm_skc,
                detail_slices_json=norm_details,
                package_complete_status=str(ev["package_complete_status"]),
                created_by=user_ctx.user_id,
                updated_by=user_ctx.user_id,
            )
            session.add(pkg_obj)
            await session.flush()
            saved_pkg = pkg_obj
        else:
            expected_ver = item_in.version if item_in.version is not None else current_pkg.version
            assert_version_match(
                current_pkg,
                expected_ver,
                entity_type="vis_asset_package",
                entity_id=code,
            )
            updated_pkg = await update_with_version(
                session,
                VisAssetPackage,
                entity_id=current_pkg.id,
                expected_version=expected_ver,
                values={
                    "main_1x1_urls_json": norm_1x1,
                    "main_3x4_urls_json": norm_3x4,
                    "white_bg_urls_json": norm_wb,
                    "skc_color_imgs_json": norm_skc,
                    "detail_slices_json": norm_details,
                    "package_complete_status": str(ev["package_complete_status"]),
                },
                updated_by=user_ctx.user_id,
            )
            assert updated_pkg is not None
            saved_pkg = updated_pkg
        last_saved_pkg = saved_pkg

        is_complete = bool(ev["is_complete"])
        if is_complete:
            complete_cnt += 1
        else:
            incomplete_cnt += 1

        results.append(
            VisualPackageCollectResult(
                spu_code=code,
                spu_name=spu.spu_name,
                package_id=saved_pkg.id,
                package_version=saved_pkg.package_version,
                package_complete_status="COMPLETE" if is_complete else "INCOMPLETE",
                is_complete=is_complete,
                main_1x1_ok=bool(ev["main_1x1_ok"]),
                main_3x4_ok=bool(ev["main_3x4_ok"]),
                white_bg_ok=bool(ev["white_bg_ok"]),
                skc_colors_ok=bool(ev["skc_colors_ok"]),
                detail_slices_ok=bool(ev["detail_slices_ok"]),
                has_size_chart_slice=bool(ev["has_size_chart_slice"]),
                missing_skc_colors=list(ev["missing_skc_colors"]),
                missing_slots=list(ev["missing_slots"]),
                slot_issues=list(ev["slot_issues"]),
                detail_slices_cnt=int(ev["detail_slices_cnt"]),
                version=saved_pkg.version,
            )
        )

    audit_row = await write_audit_log(
        session,
        module_code="M03_VISUAL_PACKAGE",
        action_code="VISUAL_PACKAGE_COLLECTED",
        entity_type="vis_asset_package",
        entity_id=",".join(target_codes[:5])[:64],
        before_snapshot={},
        after_snapshot={
            "batch_no": req.batch_no,
            "complete_count": complete_cnt,
            "incomplete_count": incomplete_cnt,
            "results": [r.model_dump() for r in results],
            "sample_pkg": serialize_audit_snapshot(last_saved_pkg) if last_saved_pkg else {},
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    # REQ-054: Auto-dispatch async pgvector HNSW indexing for every COMPLETE package post-commit
    for res_item in results:
        if res_item.is_complete:
            dispatch_visual_vector_indexing(
                res_item.spu_code,
                res_item.package_id,
                user_ctx.user_id,
                dispatcher=vector_index_dispatcher,
            )

    return VisualPackageCollectResponse(
        batch_no=req.batch_no,
        total_count=len(results),
        complete_count=complete_cnt,
        incomplete_count=incomplete_cnt,
        results=results,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(datetime.now(SHANGHAI_TZ)),
    )
