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
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, cast

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.color_fidelity_engine import (
    MANUAL_COLOR_AUDIT_CHECKLIST,
    MeasureCallable,
    measure_color_fidelity_with_timeout,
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
    VisualColorAuditRequest,
    VisualColorAuditResponse,
    WhiteBgPipelineRequest,
    WhiteBgPipelineResponse,
)

_TWO_DP = Decimal("0.01")
_FOUR_DP = Decimal("0.0001")
_DEFAULT_MAX_DELTA_E = Decimal("2.50")
_DEFAULT_MIN_SSIM = Decimal("0.9800")
_MAX_RAW_FILE_BYTES = 25 * 1024 * 1024
_IRREGULAR_CRAFT_TAGS: frozenset[str] = frozenset({"HOLLOW_LACE", "SHEER", "SEQUIN", "FUR"})
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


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

    route_api: Literal["AI_BATCH", "MANUAL_QUEUE", "PENDING"] = (
        "MANUAL_QUEUE"
        if updated.white_bg_route_mode == "MANUAL_DESIGNER"
        else ("AI_BATCH" if updated.white_bg_route_mode == "AI_BATCH" else "PENDING")
    )
    return WhiteBgPipelineResponse(
        action="ARCHIVE_RAW",
        package_id=updated.id,
        spu_code=spu.spu_code,
        raw_version=updated.package_version,
        raw_sha256=updated.raw_sha256_hash,
        raw_vault_url=latest_url,
        raw_archive_urls_json=existing_entries,
        route_mode=route_api,
        white_bg_route_mode=cast(Literal["PENDING", "AI_BATCH", "MANUAL_DESIGNER"], updated.white_bg_route_mode),
        output_white_bg_urls=dict(updated.white_bg_urls_json or {}),
        color_delta_e=f"{updated.measured_delta_e:.2f}" if updated.measured_delta_e is not None else None,
        texture_ssim=f"{updated.texture_ssim_score:.4f}" if updated.texture_ssim_score is not None else None,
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
    now: datetime | None = None,
) -> WhiteBgPipelineResponse:
    """API-018: ARCHIVE_RAW (JSON base64) or RUN_WHITE_BG (42213 gate + craft routing)."""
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

    # RUN_WHITE_BG: Hard 42213 prerequisite gate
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

    is_irregular = bool(set(req.craft_tags) & _IRREGULAR_CRAFT_TAGS)
    db_route_mode: Literal["AI_BATCH", "MANUAL_DESIGNER"] = (
        "MANUAL_DESIGNER" if is_irregular else "AI_BATCH"
    )
    api_route_mode: Literal["AI_BATCH", "MANUAL_QUEUE"] = (
        "MANUAL_QUEUE" if is_irregular else "AI_BATCH"
    )

    measured_de = pkg.measured_delta_e
    measured_ssim = pkg.texture_ssim_score
    degraded = False
    wb_urls = dict(pkg.white_bg_urls_json or {})

    mgr = storage if storage is not None else get_storage()
    raw_entries = [dict(x) if isinstance(x, dict) else {"url": str(x)} for x in (pkg.raw_archive_urls_json or [])]
    latest_raw_url = str(raw_entries[-1].get("url")) if raw_entries else None

    if req.candidate_white_bg_base64 and not is_irregular:
        cand_bytes = _decode_base64_image(req.candidate_white_bg_base64)
        cand_key = f"white_bg/{spu.spu_code}/v{pkg.package_version}_{hashlib.sha256(cand_bytes).hexdigest()[:12]}.png"
        up_wb = await mgr.put_biz_asset(cand_key, cand_bytes, content_type="image/png")
        wb_urls["800x800"] = {"url": f"s3://{up_wb['bucket']}/{cand_key}", "bg_white_ok": True}

        raw_key = _extract_s3_key(raw_entries[-1], mgr._settings.S3_BUCKET_RAW_VAULT) if raw_entries else None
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

    updated = await update_with_version(
        session,
        VisAssetPackage,
        entity_id=pkg.id,
        expected_version=ver_to_check,
        values={
            "white_bg_route_mode": db_route_mode,
            "white_bg_urls_json": wb_urls,
            "measured_delta_e": measured_de,
            "texture_ssim_score": measured_ssim,
        },
        updated_by=user_ctx.user_id,
    )
    assert updated is not None

    audit_row = await write_audit_log(
        session,
        module_code="M03_VISUAL_FIDELITY",
        action_code="WHITE_BG_PIPELINE_ROUTED",
        entity_type="vis_asset_package",
        entity_id=spu.spu_code,
        before_snapshot=before_snap,
        after_snapshot={
            "white_bg_route_mode": db_route_mode,
            "craft_tags": list(req.craft_tags),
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
        package_id=updated.id,
        spu_code=spu.spu_code,
        raw_version=updated.package_version,
        raw_sha256=updated.raw_sha256_hash,
        raw_vault_url=latest_raw_url,
        raw_archive_urls_json=raw_entries,
        route_mode=api_route_mode,
        white_bg_route_mode=db_route_mode,
        output_white_bg_urls=wb_urls,
        color_delta_e=f"{updated.measured_delta_e:.2f}" if updated.measured_delta_e is not None else None,
        texture_ssim=f"{updated.texture_ssim_score:.4f}" if updated.texture_ssim_score is not None else None,
        degraded_to_manual=degraded,
        version=updated.version,
        audit_log_id=audit_row.id,
        operated_at=current_iso,
    )


async def _load_chk032_thresholds(
    session: AsyncSession,
    pkg: VisAssetPackage,
) -> tuple[Decimal, Decimal]:
    rule = await RuleLoader.get_rule(session, "CHK-032")
    rule_de = rule.get_decimal("max_delta_e", _DEFAULT_MAX_DELTA_E) if rule else _DEFAULT_MAX_DELTA_E
    rule_ssim = rule.get_decimal("min_texture_ssim", _DEFAULT_MIN_SSIM) if rule else _DEFAULT_MIN_SSIM

    bench = dict(pkg.lighting_benchmark_json or {})
    pkg_de = rule_de
    if bench.get("max_delta_e") is not None:
        pkg_de = Decimal(str(bench["max_delta_e"])).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
    pkg_ssim = rule_ssim
    if bench.get("min_texture_ssim") is not None:
        pkg_ssim = Decimal(str(bench["min_texture_ssim"])).quantize(_FOUR_DP, rounding=ROUND_HALF_UP)

    return pkg_de.quantize(_TWO_DP, rounding=ROUND_HALF_UP), pkg_ssim.quantize(_FOUR_DP, rounding=ROUND_HALF_UP)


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
        first_wb = next(iter(pkg.white_bg_urls_json.values()), None)
        wb_key = _extract_s3_key(first_wb, mgr._settings.S3_BUCKET_BIZ_ASSETS)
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
