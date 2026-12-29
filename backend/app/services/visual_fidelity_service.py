"""Business service for DEV-026: API-018 raw WORM vault archive & API-019 CIELAB/SSIM color audit.

Enforces:
- REQ-021 / Redline #2: Real SHA-256 + MinIO `raw-vault` WORM write-once archival via
  `raw_vault_writer` (ContentMD5 + IfNoneMatch="*"); NEVER overwrites or deletes raw originals.
- REQ-022 / TC-019: Hard `422 / 42213` prerequisite gate when `raw_sha256_hash` is empty;
  irregular craft tags (`HOLLOW_LACE`/`SHEER`/`SEQUIN`/`FUR`) auto-route to `MANUAL_DESIGNER`
  (`route_mode="MANUAL_QUEUE"`).
- REQ-023 / Redline #3 / CHK-032: Real deterministic 9-grid CIELAB ΔE2000 & inner-15% Laplacian
  SSIM computation under 10s circuit breaker; dynamic thresholds from `cfg_check_rule_dict(CHK-032)`
  (`max_delta_e=2.50`, `min_texture_ssim=0.9800`); `PASS` blocked with `422 / 42214` on breach;
  `REJECT_RED_ALERT` / `FORCE_PASS_VIOLATION` triggers `CHK-032` HIGH alert direct to GM.
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Callable
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal, cast

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.color_fidelity_engine import (
    MANUAL_COLOR_AUDIT_CHECKLIST,
    MeasureCallable,
    measure_color_fidelity_with_timeout,
)
from app.ai_engine.white_bg_pipeline import (
    MANUAL_WHITE_BG_CHECKLIST,
    STANDARD_CROP_SPEC_BY_KEY,
    PipelineCallable,
    run_white_bg_pipeline_with_timeout,
)
from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import UserContext
from app.core.storage import RawVaultImmutableError, StorageManager, get_storage
from app.models.product import ProdSpuMaster
from app.models.visual import VisAssetPackage
from app.rules.alert_engine import AlertEngine
from app.rules.rule_loader import RuleLoader
from app.schemas.common import to_shanghai_iso
from app.schemas.visual_listing import (
    ManualDesignerQueueItem,
    ManualDesignerQueueResponse,
    VisualColorAuditRequest,
    VisualColorAuditResponse,
    WhiteBgBatchItemResult,
    WhiteBgBatchRunRequest,
    WhiteBgBatchRunResponse,
    WhiteBgCropItem,
    WhiteBgPipelineRequest,
    WhiteBgPipelineResponse,
)
from app.services.visual_package_service import (
    _load_required_skc_maps,
    evaluate_five_slot_package,
    resolve_chk032_thresholds,
)
from app.tasks.visual_tasks import VectorIndexDispatcher, dispatch_visual_vector_indexing

_TWO_DP = Decimal("0.01")
_FOUR_DP = Decimal("0.0001")
_DEFAULT_MAX_DELTA_E = Decimal("2.50")
_DEFAULT_MIN_SSIM = Decimal("0.9800")
_MAX_RAW_FILE_BYTES = 25 * 1024 * 1024
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_CRAFT_TO_DB_MAP: dict[str, str] = {
    "REGULAR": "REGULAR",
    "HOLLOW_LACE": "HOLLOW_LACE",
    "SHEER": "SHEER_MESH",
    "SHEER_MESH": "SHEER_MESH",
    "SEQUIN": "SEQUIN_REFLECT",
    "SEQUIN_REFLECT": "SEQUIN_REFLECT",
    "FUR": "FUR_COMPLEX",
    "FUR_COMPLEX": "FUR_COMPLEX",
}
_CRAFT_LABEL_ZH: dict[str, str] = {
    "REGULAR": "常规工艺款",
    "HOLLOW_LACE": "镂空蕾丝",
    "SHEER_MESH": "透明薄纱",
    "SEQUIN_REFLECT": "强反光亮片/珠片",
    "FUR_COMPLEX": "复杂毛领/皮草",
}

AsyncWhiteBgDispatcher = Callable[[dict[str, Any]], str]


def _normalize_craft_tag_to_db(tag: str) -> str:
    return _CRAFT_TO_DB_MAP.get(tag.strip().upper(), tag.strip().upper())


def _resolve_craft_routing(
    spu: ProdSpuMaster,
    req_craft_tags: list[str],
) -> tuple[bool, str, str]:
    """Dual-source craft routing (Step 1): inspects BOTH prod_spu_master & request craft_tags."""
    spu_tag = _normalize_craft_tag_to_db(spu.craft_complexity_tag or "REGULAR")
    if spu_tag != "REGULAR":
        zh = _CRAFT_LABEL_ZH.get(spu_tag, spu_tag)
        return (
            True,
            spu_tag,
            f"商品主数据工艺标签为非常规款[{zh}]，依据 REQ-022 严禁自动抠图并100%分流至人工设计师精修队列",
        )
    for raw_tag in req_craft_tags:
        norm = _normalize_craft_tag_to_db(raw_tag)
        if norm != "REGULAR":
            zh = _CRAFT_LABEL_ZH.get(norm, norm)
            return (
                True,
                norm,
                f"提交工艺标签命中非常规款[{zh}]，依据 REQ-022 严禁自动抠图并100%分流至人工设计师精修队列",
            )
    return (False, "REGULAR", "常规工艺款，进入 4 步锁纹理零重绘 AI 白底图流水线")


def _default_dispatch_white_bg_celery_task(task_kwargs: dict[str, Any]) -> str:
    from app.tasks.visual_tasks import run_white_bg_pipeline_task

    async_res = run_white_bg_pipeline_task.apply_async(
        kwargs=task_kwargs,
        queue="queue_ai_patrol",
        routing_key="queue_ai_patrol",
    )
    return str(async_res.id)


def _preview_path_for_crop(spu_code: str, crop_key: str) -> str:
    return f"/api/v1/visual/packages/{spu_code}/white-bg-preview/{crop_key}"


def _parse_exposure_ev(req_ev: Decimal | None, bench: dict[str, Any]) -> Decimal:
    if req_ev is not None:
        return req_ev.quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    raw_bench_ev = bench.get("exposure_ev")
    if raw_bench_ev is not None:
        try:
            return Decimal(str(raw_bench_ev)).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            return Decimal("0.00")
    return Decimal("0.00")


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _sanitize_filename(filename: str) -> str:
    base = (filename or "raw.png").strip().split("/")[-1].split("\\")[-1]
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    return (cleaned or "raw.png")[:64]


def _decode_base64_image(raw_b64: str) -> bytes:
    cleaned = raw_b64.strip()
    if "," in cleaned and cleaned.lower().startswith("data:"):
        cleaned = cleaned.split(",", 1)[1].strip()
    try:
        data = base64.b64decode(cleaned, validate=True)
    except Exception as exc:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "Base64 图像编码格式非法") from exc
    if not data:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "上传图像内容为空")
    if len(data) > _MAX_RAW_FILE_BYTES:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "单张实拍原图不得超过 25MB")
    return data


def _extract_s3_key(url_or_entry: Any, expected_bucket: str) -> str | None:
    if isinstance(url_or_entry, dict):
        if isinstance(url_or_entry.get("key"), str) and url_or_entry["key"].strip():
            return str(url_or_entry["key"]).strip()
        raw_url = str(url_or_entry.get("url") or "")
    else:
        raw_url = str(url_or_entry or "")
    prefix = f"s3://{expected_bucket}/"
    if raw_url.startswith(prefix):
        return raw_url[len(prefix) :]
    return None


async def _load_or_create_current_pkg(
    session: AsyncSession,
    spu_code: str,
    *,
    actor_id: int,
    create_if_missing: bool,
) -> tuple[ProdSpuMaster, VisAssetPackage]:
    norm_spu = spu_code.strip().upper()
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

    pkg = (
        await session.execute(
            select(VisAssetPackage)
            .where(
                VisAssetPackage.spu_id == spu.id,
                VisAssetPackage.is_deleted.is_(False),
                VisAssetPackage.is_current.is_(True),
            )
            .order_by(VisAssetPackage.package_version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if pkg is None:
        if not create_if_missing:
            raise BizError(
                ErrorCode.RAW_PHOTO_REQUIRED_BEFORE_WHITE_BG,
                f"货号 {norm_spu} 尚未归档实拍原图(未建视觉素材包)，禁止执行白底图处理或色差审核",
            )
        if spu.master_status != "VALIDATED_ACTIVE":
            raise BizError(
                ErrorCode.SPU_MASTER_NOT_ACTIVE,
                f"关联SPU {norm_spu} 标准主数据尚未生效(VALIDATED_ACTIVE)，禁止归档原图素材包",
                data={"inactive_spu_codes": [norm_spu]},
            )
        pkg = VisAssetPackage(
            spu_id=spu.id,
            spu_code=norm_spu,
            package_version=1,
            is_current=True,
            created_by=actor_id,
            updated_by=actor_id,
        )
        session.add(pkg)
        await session.flush()

    return spu, pkg


async def _upload_raw_bytes_to_vault(
    storage: StorageManager,
    *,
    spu_code: str,
    filename: str,
    file_bytes: bytes,
    content_type: str,
    archived_at_iso: str,
) -> tuple[str, str, dict[str, Any]]:
    """Write-once WORM upload into MinIO `raw-vault` (content-addressed; idempotent on exact hash)."""
    if not file_bytes:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "上传的实拍原图内容为空")
    if len(file_bytes) > _MAX_RAW_FILE_BYTES:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "单张实拍原图不得超过 25MB")

    sha256_hex = hashlib.sha256(file_bytes).hexdigest()
    safe_name = _sanitize_filename(filename)
    key = f"raw/{spu_code}/{sha256_hex[:16]}_{safe_name}"
    bucket = storage._settings.S3_BUCKET_RAW_VAULT
    vault_url = f"s3://{bucket}/{key}"
    version_id: str | None = None

    try:
        up = await storage.put_raw_vault_object(
            key,
            file_bytes,
            content_type=content_type or "image/png",
            metadata={"spu_code": spu_code, "original_filename": safe_name},
        )
        version_id = up.version_id
    except RawVaultImmutableError as exc:
        # If exact same content-addressed object already exists (412), verify immutable SHA match!
        if exc.s3_status_code == 412:
            existing_bytes = await storage.get_raw_vault_object(key)
            if hashlib.sha256(existing_bytes).hexdigest() != sha256_hex:
                raise
        else:
            raise

    entry = {
        "url": vault_url,
        "bucket": bucket,
        "key": key,
        "filename": safe_name,
        "content_type": content_type or "image/png",
        "sha256": sha256_hex,
        "size_bytes": len(file_bytes),
        "version_id": version_id,
        "archived_at": archived_at_iso,
        "immutable_worm": True,
    }
    return sha256_hex, vault_url, entry


async def archive_raw_photo_bytes(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    spu_code: str,
    files: list[tuple[str, bytes, str]],
    expected_version: int | None = None,
    client_ip: str = "",
    storage: StorageManager | None = None,
    now: datetime | None = None,
) -> WhiteBgPipelineResponse:
    """REQ-021 / API-018 ARCHIVE_RAW: SHA-256 + WORM archival into MinIO `raw-vault`."""
    current = _to_shanghai(now)
    current_iso = to_shanghai_iso(current)
    if not files:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "ARCHIVE_RAW 至少须上传 1 张实拍原图")

    spu, pkg = await _load_or_create_current_pkg(
        session,
        spu_code,
        actor_id=user_ctx.user_id,
        create_if_missing=True,
    )
    ver_to_check = expected_version if expected_version is not None else pkg.version
    assert_version_match(pkg, ver_to_check, entity_type="vis_asset_package", entity_id=spu.spu_code)

    mgr = storage if storage is not None else get_storage()
    before_snap = serialize_audit_snapshot(pkg)
    existing_entries = [dict(x) if isinstance(x, dict) else {"url": str(x)} for x in (pkg.raw_archive_urls_json or [])]
    seen_hashes = {str(e.get("sha256") or "") for e in existing_entries if e.get("sha256")}

    latest_sha = pkg.raw_sha256_hash
    latest_url: str | None = str(existing_entries[-1].get("url")) if existing_entries else None

    for fname, fbytes, ctype in files:
        sha_hex, v_url, entry = await _upload_raw_bytes_to_vault(
            mgr,
            spu_code=spu.spu_code,
            filename=fname,
            file_bytes=fbytes,
            content_type=ctype,
            archived_at_iso=current_iso,
        )
        if sha_hex not in seen_hashes:
            existing_entries.append(entry)
            seen_hashes.add(sha_hex)
        latest_sha = sha_hex
        latest_url = v_url

    updated = await update_with_version(
        session,
        VisAssetPackage,
        entity_id=pkg.id,
        expected_version=ver_to_check,
        values={
            "raw_archive_urls_json": existing_entries,
            "raw_sha256_hash": latest_sha,
        },
        updated_by=user_ctx.user_id,
    )
    assert updated is not None

    audit_row = await write_audit_log(
        session,
        module_code="M03_VISUAL_FIDELITY",
        action_code="RAW_PHOTO_ARCHIVED_WORM",
        entity_type="vis_asset_package",
        entity_id=spu.spu_code,
        before_snapshot=before_snap,
        after_snapshot={
            "package_id": updated.id,
            "raw_sha256_hash": latest_sha,
            "raw_vault_url": latest_url,
            "raw_archive_count": len(existing_entries),
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    max_de, min_ssim = await _load_chk032_thresholds(session, updated)
    route_api: Literal["AI_BATCH", "MANUAL_QUEUE", "PENDING"] = (
        "MANUAL_QUEUE"
        if updated.white_bg_route_mode == "MANUAL_DESIGNER"
        else ("AI_BATCH" if updated.white_bg_route_mode == "AI_BATCH" else "PENDING")
    )
    return WhiteBgPipelineResponse(
        action="ARCHIVE_RAW",
        pipeline_status="ARCHIVED",
        package_id=updated.id,
        spu_code=spu.spu_code,
        raw_version=updated.package_version,
        raw_sha256=updated.raw_sha256_hash,
        raw_vault_url=latest_url,
        raw_archive_urls_json=existing_entries,
        craft_complexity_tag=spu.craft_complexity_tag,
        route_mode=route_api,
        white_bg_route_mode=cast(Literal["PENDING", "AI_BATCH", "MANUAL_DESIGNER"], updated.white_bg_route_mode),
        output_white_bg_urls=dict(updated.white_bg_urls_json or {}),
        color_delta_e=f"{updated.measured_delta_e:.2f}" if updated.measured_delta_e is not None else None,
        texture_ssim=f"{updated.texture_ssim_score:.4f}" if updated.texture_ssim_score is not None else None,
        max_delta_e=str(max_de),
        min_texture_ssim=str(min_ssim),
        version=updated.version,
        audit_log_id=audit_row.id,
        operated_at=current_iso,
    )


async def execute_white_bg_pipeline(
    session: AsyncSession,
    user_ctx: UserContext,
    req: WhiteBgPipelineRequest,
    *,
    client_ip: str = "",
    storage: StorageManager | None = None,
    measure_callable: MeasureCallable | None = None,
    pipeline_callable: PipelineCallable | None = None,
    async_dispatcher: AsyncWhiteBgDispatcher | None = None,
    vector_index_dispatcher: VectorIndexDispatcher | None = None,
    now: datetime | None = None,
) -> WhiteBgPipelineResponse:
    """API-018: ARCHIVE_RAW (SHA-256 WORM) or RUN_WHITE_BG (4-step locked-texture pipeline)."""
    current = _to_shanghai(now)
    current_iso = to_shanghai_iso(current)

    if req.action == "ARCHIVE_RAW":
        if not req.raw_files:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "ARCHIVE_RAW 必须提供至少 1 张实拍原图(raw_files)")
        decoded = [
            (rf.filename, _decode_base64_image(rf.content_base64), rf.content_type)
            for rf in req.raw_files
        ]
        return await archive_raw_photo_bytes(
            session,
            user_ctx,
            spu_code=req.spu_code,
            files=decoded,
            expected_version=req.version,
            client_ip=client_ip,
            storage=storage,
            now=current,
        )

    # Validate explicit crop_keys before any DB writes
    requested_crop_keys: tuple[str, ...] | None = None
    if req.crop_keys:
        invalid_keys = [k for k in req.crop_keys if k not in STANDARD_CROP_SPEC_BY_KEY]
        if invalid_keys:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"不支持的白底图尺寸规格: {', '.join(invalid_keys)}",
                data={"allowed_crop_keys": list(STANDARD_CROP_SPEC_BY_KEY.keys())},
            )
        requested_crop_keys = tuple(req.crop_keys)

    # Step 1a: Hard 42213 raw-archive prerequisite gate
    spu, pkg = await _load_or_create_current_pkg(
        session,
        req.spu_code,
        actor_id=user_ctx.user_id,
        create_if_missing=False,
    )
    if not pkg.raw_sha256_hash or not (pkg.raw_archive_urls_json or []):
        raise BizError(
            ErrorCode.RAW_PHOTO_REQUIRED_BEFORE_WHITE_BG,
            "未归档实拍原图禁止执行白底图处理(原28条红线)",
        )

    ver_to_check = req.version if req.version is not None else pkg.version
    assert_version_match(pkg, ver_to_check, entity_type="vis_asset_package", entity_id=spu.spu_code)
    before_snap = serialize_audit_snapshot(pkg)

    max_de, min_ssim = await _load_chk032_thresholds(session, pkg)
    raw_entries = [
        dict(x) if isinstance(x, dict) else {"url": str(x)}
        for x in (pkg.raw_archive_urls_json or [])
    ]
    latest_raw_url = str(raw_entries[-1].get("url")) if raw_entries else None
    bench = dict(pkg.lighting_benchmark_json or {})

    # Step 1b: Dual-source craft complexity routing (20% non-regular -> 100% MANUAL_DESIGNER)
    is_irregular, effective_craft_tag, routing_reason = _resolve_craft_routing(
        spu, list(req.craft_tags)
    )
    if is_irregular:
        bench["white_bg_pipeline_meta"] = {
            "pipeline_status": "ROUTED_MANUAL",
            "craft_complexity_tag": effective_craft_tag,
            "routing_reason": routing_reason,
            "ssim_circuit_broken": False,
            "degraded_to_manual": False,
            "bg_pure_white_ok": False,
            "bg_corner_rgb": None,
            "updated_at": current_iso,
        }
        updated = await update_with_version(
            session,
            VisAssetPackage,
            entity_id=pkg.id,
            expected_version=ver_to_check,
            values={
                "white_bg_route_mode": "MANUAL_DESIGNER",
                "lighting_benchmark_json": bench,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None
        audit_row = await write_audit_log(
            session,
            module_code="M03_VISUAL_FIDELITY",
            action_code="WHITE_BG_ROUTED_MANUAL",
            entity_type="vis_asset_package",
            entity_id=spu.spu_code,
            before_snapshot=before_snap,
            after_snapshot={
                "white_bg_route_mode": "MANUAL_DESIGNER",
                "craft_complexity_tag": effective_craft_tag,
                "routing_reason": routing_reason,
                "craft_tags": list(req.craft_tags),
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return WhiteBgPipelineResponse(
            action="RUN_WHITE_BG",
            pipeline_status="ROUTED_MANUAL",
            package_id=updated.id,
            spu_code=spu.spu_code,
            raw_version=updated.package_version,
            raw_sha256=updated.raw_sha256_hash,
            raw_vault_url=latest_raw_url,
            raw_archive_urls_json=raw_entries,
            craft_complexity_tag=effective_craft_tag,
            route_mode="MANUAL_QUEUE",
            white_bg_route_mode="MANUAL_DESIGNER",
            routing_reason=routing_reason,
            output_white_bg_urls=dict(updated.white_bg_urls_json or {}),
            color_delta_e=(
                f"{updated.measured_delta_e:.2f}" if updated.measured_delta_e is not None else None
            ),
            texture_ssim=(
                f"{updated.texture_ssim_score:.4f}"
                if updated.texture_ssim_score is not None
                else None
            ),
            max_delta_e=str(max_de),
            min_texture_ssim=str(min_ssim),
            ssim_circuit_broken=False,
            degraded_to_manual=False,
            manual_checklist=list(MANUAL_WHITE_BG_CHECKLIST),
            version=updated.version,
            audit_log_id=audit_row.id,
            operated_at=current_iso,
        )

    # Async dispatch mode for regular craft (Celery queue_ai_patrol)
    if req.async_mode and not req.candidate_white_bg_base64:
        dispatcher = async_dispatcher or _default_dispatch_white_bg_celery_task
        task_kwargs: dict[str, Any] = {
            "spu_code": spu.spu_code,
            "actor_user_id": user_ctx.user_id,
            "craft_tags": list(req.craft_tags),
            "exposure_ev": str(req.exposure_ev) if req.exposure_ev is not None else None,
            "crop_keys": list(requested_crop_keys) if requested_crop_keys else None,
            "version": None,
        }
        task_id = dispatcher(task_kwargs)
        queued_reason = "已投递至 Celery 异步视觉队列 queue_ai_patrol 执行 4 步锁纹理白底图流水线"
        bench["white_bg_pipeline_meta"] = {
            "pipeline_status": "QUEUED_ASYNC",
            "craft_complexity_tag": effective_craft_tag,
            "routing_reason": queued_reason,
            "async_task_id": task_id,
            "ssim_circuit_broken": False,
            "degraded_to_manual": False,
            "updated_at": current_iso,
        }
        updated = await update_with_version(
            session,
            VisAssetPackage,
            entity_id=pkg.id,
            expected_version=ver_to_check,
            values={
                "white_bg_route_mode": "AI_BATCH",
                "lighting_benchmark_json": bench,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None
        audit_row = await write_audit_log(
            session,
            module_code="M03_VISUAL_FIDELITY",
            action_code="WHITE_BG_PIPELINE_QUEUED",
            entity_type="vis_asset_package",
            entity_id=spu.spu_code,
            before_snapshot=before_snap,
            after_snapshot={
                "white_bg_route_mode": "AI_BATCH",
                "async_task_id": task_id,
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return WhiteBgPipelineResponse(
            action="RUN_WHITE_BG",
            pipeline_status="QUEUED_ASYNC",
            package_id=updated.id,
            spu_code=spu.spu_code,
            raw_version=updated.package_version,
            raw_sha256=updated.raw_sha256_hash,
            raw_vault_url=latest_raw_url,
            raw_archive_urls_json=raw_entries,
            craft_complexity_tag=effective_craft_tag,
            route_mode="AI_BATCH",
            white_bg_route_mode="AI_BATCH",
            routing_reason=queued_reason,
            output_white_bg_urls=dict(updated.white_bg_urls_json or {}),
            max_delta_e=str(max_de),
            min_texture_ssim=str(min_ssim),
            async_task_id=task_id,
            version=updated.version,
            audit_log_id=audit_row.id,
            operated_at=current_iso,
        )

    mgr = storage if storage is not None else get_storage()
    wb_urls = dict(pkg.white_bg_urls_json or {})
    raw_key = _extract_s3_key(raw_entries[-1], mgr._settings.S3_BUCKET_RAW_VAULT) if raw_entries else None

    # Compat path: manual candidate white-bg base64 submitted directly on API-018
    if req.candidate_white_bg_base64:
        cand_bytes = _decode_base64_image(req.candidate_white_bg_base64)
        cand_key = (
            f"white-bg/{spu.spu_code}/v{pkg.package_version}_"
            f"{hashlib.sha256(cand_bytes).hexdigest()[:12]}_candidate.png"
        )
        measured_de = pkg.measured_delta_e
        measured_ssim = pkg.texture_ssim_score
        degraded = False
        ssim_broken = False
        route_db: Literal["AI_BATCH", "MANUAL_DESIGNER"] = "AI_BATCH"
        route_api_val: Literal["AI_BATCH", "MANUAL_QUEUE"] = "AI_BATCH"
        p_status: Literal["COMPLETED", "DEGRADED_MANUAL"] = "COMPLETED"
        reason_text = "常规款手动候选白底图已完成量化复核并入库 biz-assets"
        checklist: list[str] = []

        if raw_key:
            raw_bytes = await mgr.get_raw_vault_object(raw_key)
            m = await measure_color_fidelity_with_timeout(
                raw_bytes,
                cand_bytes,
                measure_callable=measure_callable,
            )
            measured_de = m.measured_delta_e
            measured_ssim = m.texture_ssim_score
            degraded = m.degraded_to_manual
            if degraded:
                route_db = "MANUAL_DESIGNER"
                route_api_val = "MANUAL_QUEUE"
                p_status = "DEGRADED_MANUAL"
                reason_text = m.degraded_reason
                checklist = list(m.manual_checklist)
            elif measured_ssim is not None and measured_ssim < min_ssim:
                ssim_broken = True
                degraded = True
                route_db = "MANUAL_DESIGNER"
                route_api_val = "MANUAL_QUEUE"
                p_status = "DEGRADED_MANUAL"
                reason_text = (
                    f"高频面料纹理 SSIM={measured_ssim:.4f} 低于门禁阈值 {min_ssim}，"
                    "已自动中止输出并熔断转入人工设计师精修队列"
                )
                checklist = list(MANUAL_WHITE_BG_CHECKLIST)

        if not degraded:
            up_wb = await mgr.put_biz_asset(cand_key, cand_bytes, content_type="image/png")
            wb_urls["aligned_master"] = {
                "url": f"s3://{up_wb['bucket']}/{cand_key}",
                "key": cand_key,
                "bg_white_ok": True,
                "is_aligned_master": True,
            }

        bench["white_bg_pipeline_meta"] = {
            "pipeline_status": p_status,
            "craft_complexity_tag": effective_craft_tag,
            "routing_reason": reason_text,
            "ssim_circuit_broken": ssim_broken,
            "degraded_to_manual": degraded,
            "bg_pure_white_ok": not degraded,
            "bg_corner_rgb": [255, 255, 255] if not degraded else None,
            "updated_at": current_iso,
        }
        updated = await update_with_version(
            session,
            VisAssetPackage,
            entity_id=pkg.id,
            expected_version=ver_to_check,
            values={
                "white_bg_route_mode": route_db,
                "white_bg_urls_json": wb_urls,
                "measured_delta_e": measured_de,
                "texture_ssim_score": measured_ssim,
                "lighting_benchmark_json": bench,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None
        audit_row = await write_audit_log(
            session,
            module_code="M03_VISUAL_FIDELITY",
            action_code="WHITE_BG_SSIM_CIRCUIT_BROKEN" if ssim_broken else "WHITE_BG_PIPELINE_ROUTED",
            entity_type="vis_asset_package",
            entity_id=spu.spu_code,
            before_snapshot=before_snap,
            after_snapshot={
                "white_bg_route_mode": route_db,
                "ssim_circuit_broken": ssim_broken,
                "measured_delta_e": str(measured_de) if measured_de is not None else None,
                "texture_ssim_score": str(measured_ssim) if measured_ssim is not None else None,
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return WhiteBgPipelineResponse(
            action="RUN_WHITE_BG",
            pipeline_status=p_status,
            package_id=updated.id,
            spu_code=spu.spu_code,
            raw_version=updated.package_version,
            raw_sha256=updated.raw_sha256_hash,
            raw_vault_url=latest_raw_url,
            raw_archive_urls_json=raw_entries,
            craft_complexity_tag=effective_craft_tag,
            route_mode=route_api_val,
            white_bg_route_mode=route_db,
            routing_reason=reason_text,
            output_white_bg_urls=wb_urls,
            aligned_master_preview_path=(
                _preview_path_for_crop(spu.spu_code, "aligned_master") if not degraded else None
            ),
            bg_corner_rgb=[255, 255, 255] if not degraded else None,
            bg_pure_white_ok=not degraded,
            color_delta_e=(
                f"{updated.measured_delta_e:.2f}" if updated.measured_delta_e is not None else None
            ),
            texture_ssim=(
                f"{updated.texture_ssim_score:.4f}"
                if updated.texture_ssim_score is not None
                else None
            ),
            max_delta_e=str(max_de),
            min_texture_ssim=str(min_ssim),
            delta_e_exceeded=(measured_de is not None and measured_de > max_de),
            ssim_circuit_broken=ssim_broken,
            degraded_to_manual=degraded,
            manual_checklist=checklist,
            version=updated.version,
            audit_log_id=audit_row.id,
            operated_at=current_iso,
        )

    # =====================================================================
    # Step 2~4: Deterministic Locked-Texture Zero-Repaint AI White-BG Pipeline
    # =====================================================================
    if not raw_key:
        raise BizError(
            ErrorCode.RAW_PHOTO_REQUIRED_BEFORE_WHITE_BG,
            f"货号 {spu.spu_code} 原图归档索引缺失，无法从 raw-vault 读取实拍原图",
        )
    raw_bytes = await mgr.get_raw_vault_object(raw_key)
    eff_exposure_ev = _parse_exposure_ev(req.exposure_ev, bench)

    pipe_out = await run_white_bg_pipeline_with_timeout(
        raw_bytes,
        exposure_ev=eff_exposure_ev,
        crop_keys=requested_crop_keys,
        measure_callable=measure_callable,
        pipeline_callable=pipeline_callable,
    )

    # Case A: Timeout / corrupt decode / low edge confidence -> graceful degradation to MANUAL_DESIGNER
    if pipe_out.degraded_to_manual or pipe_out.aligned_master_bytes is None:
        degraded_reason = (
            pipe_out.degraded_reason
            or "AI白底图流水线异常降级，已自动转入人工设计师精修队列"
        )
        bench["white_bg_pipeline_meta"] = {
            "pipeline_status": "DEGRADED_MANUAL",
            "craft_complexity_tag": effective_craft_tag,
            "routing_reason": degraded_reason,
            "ssim_circuit_broken": False,
            "degraded_to_manual": True,
            "bg_pure_white_ok": False,
            "bg_corner_rgb": None,
            "updated_at": current_iso,
        }
        updated = await update_with_version(
            session,
            VisAssetPackage,
            entity_id=pkg.id,
            expected_version=ver_to_check,
            values={
                "white_bg_route_mode": "MANUAL_DESIGNER",
                "lighting_benchmark_json": bench,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None
        audit_row = await write_audit_log(
            session,
            module_code="M03_VISUAL_FIDELITY",
            action_code="WHITE_BG_PIPELINE_DEGRADED",
            entity_type="vis_asset_package",
            entity_id=spu.spu_code,
            before_snapshot=before_snap,
            after_snapshot={
                "white_bg_route_mode": "MANUAL_DESIGNER",
                "degraded_to_manual": True,
                "routing_reason": degraded_reason,
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return WhiteBgPipelineResponse(
            action="RUN_WHITE_BG",
            pipeline_status="DEGRADED_MANUAL",
            package_id=updated.id,
            spu_code=spu.spu_code,
            raw_version=updated.package_version,
            raw_sha256=updated.raw_sha256_hash,
            raw_vault_url=latest_raw_url,
            raw_archive_urls_json=raw_entries,
            craft_complexity_tag=effective_craft_tag,
            route_mode="MANUAL_QUEUE",
            white_bg_route_mode="MANUAL_DESIGNER",
            routing_reason=degraded_reason,
            output_white_bg_urls=wb_urls,
            color_delta_e=(
                f"{updated.measured_delta_e:.2f}" if updated.measured_delta_e is not None else None
            ),
            texture_ssim=(
                f"{updated.texture_ssim_score:.4f}"
                if updated.texture_ssim_score is not None
                else None
            ),
            max_delta_e=str(max_de),
            min_texture_ssim=str(min_ssim),
            ssim_circuit_broken=False,
            degraded_to_manual=True,
            manual_checklist=list(pipe_out.manual_checklist or MANUAL_WHITE_BG_CHECKLIST),
            version=updated.version,
            audit_log_id=audit_row.id,
            operated_at=current_iso,
        )

    # Case B: Dual Quantitative Gate — SSIM < min_texture_ssim -> ABORT & circuit-break to MANUAL_DESIGNER
    measured_de = pipe_out.measured_delta_e
    measured_ssim = pipe_out.texture_ssim_score
    de_exceeded = measured_de is not None and measured_de > max_de
    ssim_broken = measured_ssim is not None and measured_ssim < min_ssim

    if ssim_broken:
        assert measured_ssim is not None
        cb_reason = (
            f"高频面料纹理 SSIM={measured_ssim:.4f} 低于门禁阈值 {min_ssim}（疑似纹理受损/边缘异常），"
            "已自动中止 AI 成品输出并熔断转入人工设计师精修队列"
        )
        bench["white_bg_pipeline_meta"] = {
            "pipeline_status": "DEGRADED_MANUAL",
            "craft_complexity_tag": effective_craft_tag,
            "routing_reason": cb_reason,
            "ssim_circuit_broken": True,
            "degraded_to_manual": True,
            "bg_pure_white_ok": pipe_out.bg_pure_white_ok,
            "bg_corner_rgb": list(pipe_out.bg_corner_rgb) if pipe_out.bg_corner_rgb else None,
            "updated_at": current_iso,
        }
        updated = await update_with_version(
            session,
            VisAssetPackage,
            entity_id=pkg.id,
            expected_version=ver_to_check,
            values={
                "white_bg_route_mode": "MANUAL_DESIGNER",
                "measured_delta_e": measured_de,
                "texture_ssim_score": measured_ssim,
                "lighting_benchmark_json": bench,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None
        audit_row = await write_audit_log(
            session,
            module_code="M03_VISUAL_FIDELITY",
            action_code="WHITE_BG_SSIM_CIRCUIT_BROKEN",
            entity_type="vis_asset_package",
            entity_id=spu.spu_code,
            before_snapshot=before_snap,
            after_snapshot={
                "white_bg_route_mode": "MANUAL_DESIGNER",
                "ssim_circuit_broken": True,
                "measured_delta_e": str(measured_de) if measured_de is not None else None,
                "texture_ssim_score": str(measured_ssim),
                "min_texture_ssim": str(min_ssim),
                "routing_reason": cb_reason,
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return WhiteBgPipelineResponse(
            action="RUN_WHITE_BG",
            pipeline_status="DEGRADED_MANUAL",
            package_id=updated.id,
            spu_code=spu.spu_code,
            raw_version=updated.package_version,
            raw_sha256=updated.raw_sha256_hash,
            raw_vault_url=latest_raw_url,
            raw_archive_urls_json=raw_entries,
            craft_complexity_tag=effective_craft_tag,
            route_mode="MANUAL_QUEUE",
            white_bg_route_mode="MANUAL_DESIGNER",
            routing_reason=cb_reason,
            output_white_bg_urls=wb_urls,
            bg_corner_rgb=list(pipe_out.bg_corner_rgb) if pipe_out.bg_corner_rgb else None,
            bg_pure_white_ok=pipe_out.bg_pure_white_ok,
            color_delta_e=f"{measured_de:.2f}" if measured_de is not None else None,
            texture_ssim=f"{measured_ssim:.4f}",
            max_delta_e=str(max_de),
            min_texture_ssim=str(min_ssim),
            delta_e_exceeded=de_exceeded,
            ssim_circuit_broken=True,
            degraded_to_manual=True,
            manual_checklist=list(MANUAL_WHITE_BG_CHECKLIST),
            version=updated.version,
            audit_log_id=audit_row.id,
            operated_at=current_iso,
        )

    # Case C: Gate Passed -> Upload aligned_master + multi-platform crops to MinIO `biz-assets`
    sha_prefix = (pkg.raw_sha256_hash or "")[:12]
    master_key = f"white-bg/{spu.spu_code}/v{pkg.package_version}_{sha_prefix}_aligned_master.png"
    up_master = await mgr.put_biz_asset(
        master_key,
        pipe_out.aligned_master_bytes,
        content_type="image/png",
    )
    master_corner = list(pipe_out.bg_corner_rgb) if pipe_out.bg_corner_rgb else [255, 255, 255]
    new_wb_urls: dict[str, Any] = {
        "aligned_master": {
            "url": f"s3://{up_master['bucket']}/{master_key}",
            "key": master_key,
            "label": "原比例锁纹理白底母版",
            "platform_hint": "API-019 原图叠影色差/纹理比对母版",
            "width": pipe_out.aligned_master_width,
            "height": pipe_out.aligned_master_height,
            "bg_white_ok": pipe_out.bg_pure_white_ok,
            "bg_corner_rgb": master_corner,
            "size_bytes": up_master["size_bytes"],
            "is_aligned_master": True,
        }
    }

    generated_crop_items: list[WhiteBgCropItem] = []
    for crop in pipe_out.crops:
        crop_s3_key = f"white-bg/{spu.spu_code}/v{pkg.package_version}_{sha_prefix}_{crop.crop_key}.png"
        up_crop = await mgr.put_biz_asset(
            crop_s3_key,
            crop.png_bytes,
            content_type="image/png",
        )
        crop_url = f"s3://{up_crop['bucket']}/{crop_s3_key}"
        crop_corner = list(crop.bg_corner_rgb)
        new_wb_urls[crop.crop_key] = {
            "url": crop_url,
            "key": crop_s3_key,
            "label": crop.label,
            "platform_hint": crop.platform_hint,
            "width": crop.width,
            "height": crop.height,
            "bg_white_ok": crop.bg_pure_white_ok,
            "bg_corner_rgb": crop_corner,
            "size_bytes": crop.size_bytes,
        }
        generated_crop_items.append(
            WhiteBgCropItem(
                crop_key=crop.crop_key,
                label=crop.label,
                platform_hint=crop.platform_hint,
                width=crop.width,
                height=crop.height,
                url=crop_url,
                preview_path=_preview_path_for_crop(spu.spu_code, crop.crop_key),
                bg_corner_rgb=crop_corner,
                bg_pure_white_ok=crop.bg_pure_white_ok,
                size_bytes=crop.size_bytes,
            )
        )

    # Re-evaluate 5-slot completeness so white_bg slot completion is immediately reflected
    skc_maps = await _load_required_skc_maps(session, [spu.id])
    chk025_cfg = await RuleLoader.get_rule(session, "CHK-025")
    slot_eval = evaluate_five_slot_package(
        main_1x1=list(pkg.main_1x1_urls_json or []),
        main_3x4=list(pkg.main_3x4_urls_json or []),
        white_bg=new_wb_urls,
        skc_color_imgs=dict(pkg.skc_color_imgs_json or {}),
        detail_slices=list(pkg.detail_slices_json or []),
        required_skc_map=skc_maps.get(spu.id, {}),
        rule_cfg=chk025_cfg,
    )

    ok_reason = (
        f"常规款 4 步锁纹理白底图生成完成（纯白角点 RGB(255,255,255)，"
        f"ΔE={measured_de:.2f}，SSIM={measured_ssim:.4f}，输出 {len(generated_crop_items)} 组平台规格图）"
        if measured_de is not None and measured_ssim is not None
        else f"常规款 4 步锁纹理白底图生成完成（输出 {len(generated_crop_items)} 组平台规格图）"
    )
    bench["white_bg_pipeline_meta"] = {
        "pipeline_status": "COMPLETED",
        "craft_complexity_tag": effective_craft_tag,
        "routing_reason": ok_reason,
        "ssim_circuit_broken": False,
        "degraded_to_manual": False,
        "bg_pure_white_ok": pipe_out.bg_pure_white_ok,
        "bg_corner_rgb": master_corner,
        "fg_coverage_ratio": str(pipe_out.fg_coverage_ratio),
        "exposure_ev_applied": str(eff_exposure_ev),
        "crop_count": len(generated_crop_items),
        "updated_at": current_iso,
    }

    # P1-03: Never auto-approve or retain stale APPROVED when ΔE2000 exceeds max_delta_e
    update_vals: dict[str, Any] = {
        "white_bg_route_mode": "AI_BATCH",
        "white_bg_urls_json": new_wb_urls,
        "measured_delta_e": measured_de,
        "texture_ssim_score": measured_ssim,
        "lighting_benchmark_json": bench,
        "package_complete_status": str(slot_eval["package_complete_status"]),
    }
    if de_exceeded:
        update_vals["color_audit_status"] = "UNAUDITED"

    updated = await update_with_version(
        session,
        VisAssetPackage,
        entity_id=pkg.id,
        expected_version=ver_to_check,
        values=update_vals,
        updated_by=user_ctx.user_id,
    )
    assert updated is not None

    audit_row = await write_audit_log(
        session,
        module_code="M03_VISUAL_FIDELITY",
        action_code="WHITE_BG_PIPELINE_COMPLETED",
        entity_type="vis_asset_package",
        entity_id=spu.spu_code,
        before_snapshot=before_snap,
        after_snapshot={
            "white_bg_route_mode": "AI_BATCH",
            "craft_complexity_tag": effective_craft_tag,
            "measured_delta_e": str(measured_de) if measured_de is not None else None,
            "texture_ssim_score": str(measured_ssim) if measured_ssim is not None else None,
            "bg_corner_rgb": master_corner,
            "bg_pure_white_ok": pipe_out.bg_pure_white_ok,
            "generated_crop_keys": [c.crop_key for c in generated_crop_items],
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    # REQ-054: If white-bg completion brought package to COMPLETE, dispatch async pgvector indexing
    if updated.package_complete_status == "COMPLETE":
        dispatch_visual_vector_indexing(
            spu.spu_code,
            updated.id,
            user_ctx.user_id,
            dispatcher=vector_index_dispatcher,
        )

    return WhiteBgPipelineResponse(
        action="RUN_WHITE_BG",
        pipeline_status="COMPLETED",
        package_id=updated.id,
        spu_code=spu.spu_code,
        raw_version=updated.package_version,
        raw_sha256=updated.raw_sha256_hash,
        raw_vault_url=latest_raw_url,
        raw_archive_urls_json=raw_entries,
        craft_complexity_tag=effective_craft_tag,
        route_mode="AI_BATCH",
        white_bg_route_mode="AI_BATCH",
        routing_reason=ok_reason,
        output_white_bg_urls=new_wb_urls,
        aligned_master_preview_path=_preview_path_for_crop(spu.spu_code, "aligned_master"),
        generated_crops=generated_crop_items,
        bg_corner_rgb=master_corner,
        bg_pure_white_ok=pipe_out.bg_pure_white_ok,
        color_delta_e=f"{measured_de:.2f}" if measured_de is not None else None,
        texture_ssim=f"{measured_ssim:.4f}" if measured_ssim is not None else None,
        max_delta_e=str(max_de),
        min_texture_ssim=str(min_ssim),
        delta_e_exceeded=de_exceeded,
        ssim_circuit_broken=False,
        degraded_to_manual=False,
        version=updated.version,
        audit_log_id=audit_row.id,
        operated_at=current_iso,
    )


async def run_white_bg_batch(
    session: AsyncSession,
    user_ctx: UserContext,
    req: WhiteBgBatchRunRequest,
    *,
    client_ip: str = "",
    storage: StorageManager | None = None,
    measure_callable: MeasureCallable | None = None,
    pipeline_callable: PipelineCallable | None = None,
    async_dispatcher: AsyncWhiteBgDispatcher | None = None,
    now: datetime | None = None,
) -> WhiteBgBatchRunResponse:
    """Batch execute API-018 RUN_WHITE_BG across multiple SPUs with per-SPU fault isolation."""
    current = _to_shanghai(now)
    seen: set[str] = set()
    ordered_codes: list[str] = []
    for raw_c in req.spu_codes:
        c = raw_c.strip().upper()
        if c and c not in seen:
            seen.add(c)
            ordered_codes.append(c)

    overrides_upper = {k.strip().upper(): v for k, v in req.craft_tag_overrides.items()}
    results: list[WhiteBgBatchItemResult] = []
    ai_done = 0
    routed_manual = 0
    degraded_manual = 0
    queued_async = 0
    blocked = 0

    for code in ordered_codes:
        item_req = WhiteBgPipelineRequest(
            action="RUN_WHITE_BG",
            spu_code=code,
            craft_tags=list(overrides_upper.get(code, [])),
            exposure_ev=req.exposure_ev,
            crop_keys=list(req.crop_keys) if req.crop_keys else None,
            async_mode=req.async_mode,
        )
        try:
            res = await execute_white_bg_pipeline(
                session,
                user_ctx,
                item_req,
                client_ip=client_ip,
                storage=storage,
                measure_callable=measure_callable,
                pipeline_callable=pipeline_callable,
                async_dispatcher=async_dispatcher,
                now=current,
            )
            if res.pipeline_status == "COMPLETED":
                ai_done += 1
            elif res.pipeline_status == "ROUTED_MANUAL":
                routed_manual += 1
            elif res.pipeline_status == "DEGRADED_MANUAL":
                degraded_manual += 1
            elif res.pipeline_status == "QUEUED_ASYNC":
                queued_async += 1

            results.append(
                WhiteBgBatchItemResult(
                    spu_code=code,
                    ok=True,
                    pipeline_status=res.pipeline_status,
                    route_mode=res.route_mode,
                    white_bg_route_mode=res.white_bg_route_mode,
                    craft_complexity_tag=res.craft_complexity_tag,
                    routing_reason=res.routing_reason,
                    color_delta_e=res.color_delta_e,
                    texture_ssim=res.texture_ssim,
                    ssim_circuit_broken=res.ssim_circuit_broken,
                    bg_pure_white_ok=res.bg_pure_white_ok,
                    generated_crop_count=len(res.generated_crops),
                    async_task_id=res.async_task_id,
                    version=res.version,
                )
            )
        except BizError as exc:
            blocked += 1
            results.append(
                WhiteBgBatchItemResult(
                    spu_code=code,
                    ok=False,
                    error_code=int(exc.code),
                    error_msg=exc.message,
                )
            )

    return WhiteBgBatchRunResponse(
        total_count=len(results),
        ai_completed_count=ai_done,
        routed_manual_count=routed_manual,
        degraded_manual_count=degraded_manual,
        queued_async_count=queued_async,
        blocked_count=blocked,
        results=results,
        operated_at=to_shanghai_iso(current),
    )


async def list_manual_designer_queue(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    craft_tag: str | None = None,
    only_circuit_broken: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> ManualDesignerQueueResponse:
    """List current packages routed to MANUAL_DESIGNER + 80/20 routing telemetry for PAGE-008."""
    all_current = (
        await session.execute(
            select(VisAssetPackage, ProdSpuMaster)
            .join(ProdSpuMaster, VisAssetPackage.spu_id == ProdSpuMaster.id)
            .where(
                VisAssetPackage.is_deleted.is_(False),
                VisAssetPackage.is_current.is_(True),
                ProdSpuMaster.is_deleted.is_(False),
            )
            .order_by(VisAssetPackage.updated_at.desc(), VisAssetPackage.id.desc())
        )
    ).all()

    chk032_rule = await RuleLoader.get_rule(session, "CHK-032")

    regular_cnt = 0
    non_regular_cnt = 0
    ai_batch_cnt = 0
    manual_cnt = 0
    cb_cnt = 0
    filtered_items: list[ManualDesignerQueueItem] = []

    kw_lower = keyword.strip().lower() if keyword and keyword.strip() else None
    norm_filter_tag = _normalize_craft_tag_to_db(craft_tag) if craft_tag and craft_tag.strip() else None

    for pkg, spu in all_current:
        bench = dict(pkg.lighting_benchmark_json or {})
        meta = bench.get("white_bg_pipeline_meta")
        meta_dict = meta if isinstance(meta, dict) else {}
        eff_tag = str(meta_dict.get("craft_complexity_tag") or spu.craft_complexity_tag or "REGULAR")
        is_cb = bool(meta_dict.get("ssim_circuit_broken", False))
        is_deg = bool(meta_dict.get("degraded_to_manual", False))

        if eff_tag == "REGULAR":
            regular_cnt += 1
        else:
            non_regular_cnt += 1
        if pkg.white_bg_route_mode == "AI_BATCH":
            ai_batch_cnt += 1
        if pkg.white_bg_route_mode == "MANUAL_DESIGNER":
            manual_cnt += 1
            if is_cb:
                cb_cnt += 1

        if pkg.white_bg_route_mode != "MANUAL_DESIGNER":
            continue
        if kw_lower and kw_lower not in spu.spu_code.lower() and kw_lower not in spu.spu_name.lower():
            continue
        if norm_filter_tag and eff_tag != norm_filter_tag:
            continue
        if only_circuit_broken and not is_cb:
            continue

        reason = str(meta_dict.get("routing_reason") or "")
        if not reason:
            zh = _CRAFT_LABEL_ZH.get(eff_tag, eff_tag)
            reason = f"非常规工艺款[{zh}]或异常降级，已转人工设计师精修队列"

        eff_max_de, eff_min_ssim = resolve_chk032_thresholds(bench, chk032_rule)
        filtered_items.append(
            ManualDesignerQueueItem(
                package_id=pkg.id,
                spu_id=pkg.spu_id,
                spu_code=spu.spu_code,
                spu_name=spu.spu_name,
                craft_complexity_tag=eff_tag,
                white_bg_route_mode=pkg.white_bg_route_mode,
                routing_reason=reason,
                ssim_circuit_broken=is_cb,
                degraded_to_manual=is_deg,
                measured_delta_e=(
                    f"{pkg.measured_delta_e:.2f}" if pkg.measured_delta_e is not None else None
                ),
                texture_ssim_score=(
                    f"{pkg.texture_ssim_score:.4f}" if pkg.texture_ssim_score is not None else None
                ),
                max_delta_e=f"{eff_max_de:.2f}",
                min_texture_ssim=f"{eff_min_ssim:.4f}",
                raw_sha256_hash=pkg.raw_sha256_hash,
                raw_preview_path=(
                    f"/api/v1/visual/packages/{spu.spu_code}/raw-preview"
                    if pkg.raw_sha256_hash
                    else None
                ),
                color_audit_status=pkg.color_audit_status,
                version=pkg.version,
                updated_at=to_shanghai_iso(pkg.updated_at),
            )
        )

    total = len(filtered_items)
    page_items = filtered_items[(page - 1) * page_size : page * page_size]
    return ManualDesignerQueueResponse(
        total=total,
        page=page,
        page_size=page_size,
        regular_craft_count=regular_cnt,
        non_regular_craft_count=non_regular_cnt,
        ai_batch_count=ai_batch_cnt,
        manual_designer_count=manual_cnt,
        ssim_circuit_broken_count=cb_cnt,
        records=page_items,
    )


async def _load_chk032_thresholds(
    session: AsyncSession,
    pkg: VisAssetPackage,
) -> tuple[Decimal, Decimal]:
    rule = await RuleLoader.get_rule(session, "CHK-032")
    return resolve_chk032_thresholds(dict(pkg.lighting_benchmark_json or {}), rule)


async def execute_color_audit_and_benchmark(
    session: AsyncSession,
    user_ctx: UserContext,
    req: VisualColorAuditRequest,
    *,
    raw_bytes_override: bytes | None = None,
    white_bg_bytes_override: bytes | None = None,
    client_ip: str = "",
    storage: StorageManager | None = None,
    measure_callable: MeasureCallable | None = None,
    now: datetime | None = None,
) -> VisualColorAuditResponse:
    """API-019: Configure lighting benchmark OR run CIELAB ΔE2000 & Laplacian SSIM audit."""
    current = _to_shanghai(now)
    current_iso = to_shanghai_iso(current)

    pkg: VisAssetPackage | None = None
    if req.package_id is not None:
        pkg = (
            await session.execute(
                select(VisAssetPackage).where(
                    VisAssetPackage.id == req.package_id,
                    VisAssetPackage.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
    elif req.spu_code:
        pkg = (
            await session.execute(
                select(VisAssetPackage)
                .where(
                    VisAssetPackage.spu_code == req.spu_code.strip().upper(),
                    VisAssetPackage.is_deleted.is_(False),
                    VisAssetPackage.is_current.is_(True),
                )
                .order_by(VisAssetPackage.package_version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    if pkg is None:
        raise BizError(
            ErrorCode.RAW_PHOTO_REQUIRED_BEFORE_WHITE_BG
            if req.mode == "AUDIT_IMAGE"
            else ErrorCode.INVALID_PARAM_OR_ENUM,
            "未找到目标视觉素材包（请先归档实拍原图建立素材包）",
            http_status=422
            if req.mode == "AUDIT_IMAGE"
            else status.HTTP_404_NOT_FOUND,
        )

    ver_to_check = req.version if req.version is not None else pkg.version
    assert_version_match(pkg, ver_to_check, entity_type="vis_asset_package", entity_id=pkg.spu_code)
    before_snap = serialize_audit_snapshot(pkg)

    # ------------------------------------------------------------------
    # Mode 1: SET_BENCHMARK
    # ------------------------------------------------------------------
    if req.mode == "SET_BENCHMARK":
        cur_max_de, cur_min_ssim = await _load_chk032_thresholds(session, pkg)
        bench = dict(pkg.lighting_benchmark_json or {})
        new_max_de = (
            req.max_delta_e.quantize(_TWO_DP, rounding=ROUND_HALF_UP)
            if req.max_delta_e is not None
            else cur_max_de
        )
        new_min_ssim = (
            req.min_texture_ssim.quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
            if req.min_texture_ssim is not None
            else cur_min_ssim
        )
        bench["max_delta_e"] = str(new_max_de)
        bench["min_texture_ssim"] = str(new_min_ssim)
        if req.color_temp_k is not None:
            bench["color_temp_k"] = req.color_temp_k
        if req.exposure_ev is not None:
            bench["exposure_ev"] = str(req.exposure_ev.quantize(_TWO_DP, rounding=ROUND_HALF_UP))
        if req.color_family is not None:
            bench["color_family"] = req.color_family.strip()
        bench["updated_by_name"] = user_ctx.real_name
        bench["updated_at"] = current_iso

        updated = await update_with_version(
            session,
            VisAssetPackage,
            entity_id=pkg.id,
            expected_version=ver_to_check,
            values={"lighting_benchmark_json": bench},
            updated_by=user_ctx.user_id,
        )
        assert updated is not None
        audit_row = await write_audit_log(
            session,
            module_code="M03_VISUAL_FIDELITY",
            action_code="LIGHTING_BENCHMARK_UPDATED",
            entity_type="vis_asset_package",
            entity_id=pkg.spu_code,
            before_snapshot=before_snap,
            after_snapshot={"lighting_benchmark_json": bench},
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        de_val = updated.measured_delta_e
        ssim_val = updated.texture_ssim_score
        de_exc = de_val is not None and de_val > new_max_de
        ssim_low = ssim_val is not None and ssim_val < new_min_ssim
        return VisualColorAuditResponse(
            mode="SET_BENCHMARK",
            package_id=updated.id,
            spu_code=updated.spu_code,
            color_audit_status=cast(
                Literal["UNAUDITED", "APPROVED", "REJECTED_RED_ALERT"], updated.color_audit_status
            ),
            lighting_benchmark_json=bench,
            max_delta_e=str(new_max_de),
            min_texture_ssim=str(new_min_ssim),
            delta_e_measured=f"{de_val:.2f}" if de_val is not None else None,
            texture_ssim_score=f"{ssim_val:.4f}" if ssim_val is not None else None,
            delta_e_exceeded=de_exc,
            ssim_below_min=ssim_low,
            fast_pass_locked=(de_exc or ssim_low),
            version=updated.version,
            audit_log_id=audit_row.id,
            operated_at=current_iso,
        )

    # ------------------------------------------------------------------
    # Mode 2: AUDIT_IMAGE — Hard 42213 Raw Archive Prerequisite Gate!
    # ------------------------------------------------------------------
    if not pkg.raw_sha256_hash:
        raise BizError(
            ErrorCode.RAW_PHOTO_REQUIRED_BEFORE_WHITE_BG,
            "未归档实拍原图禁止执行白底图色差与纹理保真审核(42213)",
        )

    max_de, min_ssim = await _load_chk032_thresholds(session, pkg)
    mgr = storage if storage is not None else get_storage()

    # Resolve image bytes for real pixel CIEDE2000 & Laplacian SSIM measurement
    raw_bytes = raw_bytes_override
    if raw_bytes is None and req.raw_image_base64:
        raw_bytes = _decode_base64_image(req.raw_image_base64)
    if raw_bytes is None and (pkg.raw_archive_urls_json or []):
        last_raw = pkg.raw_archive_urls_json[-1]
        raw_key = _extract_s3_key(last_raw, mgr._settings.S3_BUCKET_RAW_VAULT)
        if raw_key:
            try:
                raw_bytes = await mgr.get_raw_vault_object(raw_key)
            except Exception:
                raw_bytes = None

    wb_bytes = white_bg_bytes_override
    if wb_bytes is None and req.white_bg_image_base64:
        wb_bytes = _decode_base64_image(req.white_bg_image_base64)
    if wb_bytes is None and (pkg.white_bg_urls_json or {}):
        wb_map = dict(pkg.white_bg_urls_json or {})
        preferred_wb = wb_map.get("aligned_master") or next(iter(wb_map.values()), None)
        wb_key = _extract_s3_key(preferred_wb, mgr._settings.S3_BUCKET_BIZ_ASSETS)
        if wb_key:
            try:
                wb_bytes = await mgr.get_biz_asset(wb_key)
            except Exception:
                wb_bytes = None

    measured_de: Decimal | None = (
        req.measured_delta_e.quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        if req.measured_delta_e is not None
        else pkg.measured_delta_e
    )
    measured_ssim: Decimal | None = (
        req.texture_ssim_score.quantize(_FOUR_DP, rounding=ROUND_HALF_UP)
        if req.texture_ssim_score is not None
        else pkg.texture_ssim_score
    )
    degraded = False
    manual_checklist: list[str] = []

    if raw_bytes is not None and wb_bytes is not None:
        m = await measure_color_fidelity_with_timeout(
            raw_bytes,
            wb_bytes,
            measure_callable=measure_callable,
        )
        if m.degraded_to_manual:
            degraded = True
            manual_checklist = list(m.manual_checklist)
        else:
            measured_de = m.measured_delta_e
            measured_ssim = m.texture_ssim_score
    elif measured_de is None and measured_ssim is None:
        degraded = True
        manual_checklist = list(MANUAL_COLOR_AUDIT_CHECKLIST)

    de_exceeded = measured_de is not None and measured_de > max_de
    ssim_below = measured_ssim is not None and measured_ssim < min_ssim
    breached = de_exceeded or ssim_below

    # Decision enforcement
    next_audit_status: Literal["UNAUDITED", "APPROVED", "REJECTED_RED_ALERT"] = cast(
        Literal["UNAUDITED", "APPROVED", "REJECTED_RED_ALERT"], pkg.color_audit_status
    )
    alert_ticket_no: str | None = None

    if req.audit_decision == "PASS":
        if breached:
            raise BizError(
                ErrorCode.DELTA_E_EXCEEDED_WITHOUT_APPROVAL,
                (
                    f"实测色差 ΔE={measured_de}(上限{max_de}) 或面料纹理 SSIM={measured_ssim}"
                    f"(下限{min_ssim}) 超出保真基准，禁止直接标记 PASS 放行"
                ),
                data={
                    "delta_e_measured": str(measured_de) if measured_de is not None else None,
                    "max_delta_e": str(max_de),
                    "texture_ssim_score": str(measured_ssim) if measured_ssim is not None else None,
                    "min_texture_ssim": str(min_ssim),
                },
            )
        next_audit_status = "APPROVED"
    elif req.audit_decision in ("REJECT_RED_ALERT", "FORCE_PASS_VIOLATION") or (
        req.audit_decision == "AUTO_EVALUATE" and breached
    ):
        next_audit_status = "REJECTED_RED_ALERT"
        reasons: list[str] = []
        if de_exceeded:
            reasons.append(f"CIELAB ΔE2000={measured_de} 超过基准上限 {max_de}")
        if ssim_below:
            reasons.append(f"高频纹理 SSIM={measured_ssim} 低于基准下限 {min_ssim}（疑似纹理重绘/失真）")
        if req.audit_comment.strip():
            reasons.append(f"审核备注：{req.audit_comment.strip()}")
        if not reasons:
            reasons.append("资深设计师人工色差/纹理保真审核退回重做")

        tkt = await AlertEngine.trigger_alert(
            session,
            rule_code="CHK-032",
            target_entity_type="VISUAL_PACKAGE",
            target_entity_key=pkg.spu_code,
            error_summary=f"白底图保真红灯 {pkg.spu_code}：{'；'.join(reasons)}",
            assignee_user_id=int(pkg.updated_by or pkg.created_by) or user_ctx.user_id,
            ai_evidence_snapshot={
                "package_id": pkg.id,
                "spu_code": pkg.spu_code,
                "raw_sha256_hash": pkg.raw_sha256_hash,
                "measured_delta_e": str(measured_de) if measured_de is not None else None,
                "max_delta_e": str(max_de),
                "texture_ssim_score": str(measured_ssim) if measured_ssim is not None else None,
                "min_texture_ssim": str(min_ssim),
                "audit_decision": req.audit_decision,
                "audit_comment": req.audit_comment.strip(),
            },
            actor_user_id=user_ctx.user_id,
            now=current,
        )
        alert_ticket_no = tkt.ticket_no
    else:
        next_audit_status = "UNAUDITED"

    updated = await update_with_version(
        session,
        VisAssetPackage,
        entity_id=pkg.id,
        expected_version=ver_to_check,
        values={
            "measured_delta_e": measured_de,
            "texture_ssim_score": measured_ssim,
            "color_audit_status": next_audit_status,
        },
        updated_by=user_ctx.user_id,
    )
    assert updated is not None

    audit_row = await write_audit_log(
        session,
        module_code="M03_VISUAL_FIDELITY",
        action_code=f"COLOR_AUDIT_{req.audit_decision}",
        entity_type="vis_asset_package",
        entity_id=pkg.spu_code,
        before_snapshot=before_snap,
        after_snapshot={
            "measured_delta_e": str(measured_de) if measured_de is not None else None,
            "texture_ssim_score": str(measured_ssim) if measured_ssim is not None else None,
            "color_audit_status": next_audit_status,
            "degraded_to_manual": degraded,
            "alert_ticket_no": alert_ticket_no,
            "audit_comment": req.audit_comment.strip(),
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return VisualColorAuditResponse(
        mode="AUDIT_IMAGE",
        package_id=updated.id,
        spu_code=updated.spu_code,
        color_audit_status=next_audit_status,
        lighting_benchmark_json=dict(updated.lighting_benchmark_json or {}),
        max_delta_e=str(max_de),
        min_texture_ssim=str(min_ssim),
        delta_e_measured=f"{measured_de:.2f}" if measured_de is not None else None,
        texture_ssim_score=f"{measured_ssim:.4f}" if measured_ssim is not None else None,
        delta_e_exceeded=de_exceeded,
        ssim_below_min=ssim_below,
        fast_pass_locked=breached,
        degraded_to_manual=degraded,
        manual_checklist=manual_checklist,
        alert_ticket_no=alert_ticket_no,
        version=updated.version,
        audit_log_id=audit_row.id,
        operated_at=current_iso,
    )


async def get_archived_raw_preview_bytes(
    session: AsyncSession,
    spu_code: str,
    *,
    storage: StorageManager | None = None,
) -> tuple[bytes, str]:
    """Read-only retrieval of latest archived studio raw photo from MinIO `raw-vault`."""
    _spu, pkg = await _load_or_create_current_pkg(
        session,
        spu_code,
        actor_id=0,
        create_if_missing=False,
    )
    entries = list(pkg.raw_archive_urls_json or [])
    if not entries:
        raise BizError(ErrorCode.RAW_PHOTO_REQUIRED_BEFORE_WHITE_BG, f"{spu_code} 尚未归档实拍原图")
    mgr = storage if storage is not None else get_storage()
    last = entries[-1]
    key = _extract_s3_key(last, mgr._settings.S3_BUCKET_RAW_VAULT)
    if not key:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "原图归档键格式非法", http_status=404)
    ctype = str(last.get("content_type") or "image/png") if isinstance(last, dict) else "image/png"
    data = await mgr.get_raw_vault_object(key)
    return data, ctype


async def get_white_bg_crop_preview_bytes(
    session: AsyncSession,
    spu_code: str,
    crop_key: str,
    *,
    storage: StorageManager | None = None,
) -> tuple[bytes, str]:
    """Read-only proxy streaming generated pure-white PNG crop from MinIO `biz-assets`."""
    _spu, pkg = await _load_or_create_current_pkg(
        session,
        spu_code,
        actor_id=0,
        create_if_missing=False,
    )
    wb_map = dict(pkg.white_bg_urls_json or {})
    entry = wb_map.get(crop_key)
    if entry is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"货号 {spu_code} 尚未生成白底图规格: {crop_key}",
            http_status=status.HTTP_404_NOT_FOUND,
        )
    mgr = storage if storage is not None else get_storage()
    s3_key = _extract_s3_key(entry, mgr._settings.S3_BUCKET_BIZ_ASSETS)
    if not s3_key:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"白底图对象键格式非法: {crop_key}",
            http_status=status.HTTP_404_NOT_FOUND,
        )
    data = await mgr.get_biz_asset(s3_key)
    return data, "image/png"
