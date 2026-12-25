"""Visual media package, raw WORM vault & CIELAB/SSIM fidelity routes (API-017/018/019)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.exceptions import BizError, ErrorCode
from app.core.idempotency import idempotent
from app.core.security import UserContext, get_current_user, record_security_audit, require_perms
from app.schemas.common import ApiResponse, PaginatedData
from app.schemas.visual_listing import (
    ManualDesignerQueueResponse,
    VisualAuditDecision,
    VisualColorAuditRequest,
    VisualColorAuditResponse,
    VisualPackageCollectRequest,
    VisualPackageCollectResponse,
    VisualPackageDetail,
    VisualPackageSummary,
    WhiteBgBatchRunRequest,
    WhiteBgBatchRunResponse,
    WhiteBgPipelineRequest,
    WhiteBgPipelineResponse,
)
from app.services.visual_fidelity_service import (
    archive_raw_photo_bytes,
    execute_color_audit_and_benchmark,
    execute_white_bg_pipeline,
    get_archived_raw_preview_bytes,
    get_white_bg_crop_preview_bytes,
    list_manual_designer_queue,
    run_white_bg_batch,
)
from app.services.visual_package_service import (
    collect_visual_packages,
    get_visual_package_detail,
    list_visual_packages,
)

router = APIRouter(prefix="/visual", tags=["visual-packages"])

_RAW_WRITE_PERMS: frozenset[str] = frozenset({"visual:package:write", "visual:white_bg:run"})
_VISUAL_PREVIEW_PERMS: frozenset[str] = frozenset({"visual:package:read", "cs:assistant:use"})


async def _require_visual_preview_perm(
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> UserContext:
    if not (set(user_ctx.perm_codes) & _VISUAL_PREVIEW_PERMS):
        client_ip = request.client.host if request.client else ""
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={"required_any_perm": sorted(_VISUAL_PREVIEW_PERMS)},
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "缺少商品视觉预览图读取权限")
    return user_ctx


async def _require_raw_or_white_bg_perm(
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> UserContext:
    if not (set(user_ctx.perm_codes) & _RAW_WRITE_PERMS):
        client_ip = request.client.host if request.client else ""
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={"required_any_perm": sorted(_RAW_WRITE_PERMS)},
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "缺少实拍原图留档或白底图流水线权限")
    return user_ctx


@router.get("/packages", response_model=ApiResponse[PaginatedData[VisualPackageSummary]])
async def api_list_visual_packages(
    keyword: str | None = Query(default=None, description="按货号或款名模糊检索"),
    package_complete_status: str | None = Query(
        default=None, description="COMPLETE / INCOMPLETE"
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("visual:package:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[VisualPackageSummary]]:
    """Paginated five-slot visual asset packages for PAGE-008."""
    data = await list_visual_packages(
        session,
        keyword=keyword,
        package_complete_status=package_complete_status,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[VisualPackageSummary]](data=data)


@router.get("/packages/{spu_code}/raw-preview")
async def api_get_visual_raw_preview(
    spu_code: str,
    _user_ctx: UserContext = Depends(_require_visual_preview_perm),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Read-only proxy returning latest archived studio raw photo from MinIO `raw-vault`."""
    raw_bytes, ctype = await get_archived_raw_preview_bytes(session, spu_code)
    return Response(
        content=raw_bytes,
        media_type=ctype,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"},
    )


@router.get("/packages/{spu_code}/white-bg-preview/{crop_key}")
async def api_get_visual_white_bg_preview(
    spu_code: str,
    crop_key: str,
    _user_ctx: UserContext = Depends(_require_visual_preview_perm),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Read-only proxy streaming generated pure-white PNG crop from MinIO `biz-assets`."""
    wb_bytes, ctype = await get_white_bg_crop_preview_bytes(session, spu_code, crop_key)
    return Response(
        content=wb_bytes,
        media_type=ctype,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"},
    )


@router.get("/packages/{spu_code}", response_model=ApiResponse[VisualPackageDetail])
async def api_get_visual_package_detail(
    spu_code: str,
    _user_ctx: UserContext = Depends(require_perms("visual:package:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[VisualPackageDetail]:
    """Read current five-slot visual package detail for one SPU."""
    detail = await get_visual_package_detail(session, spu_code)
    return ApiResponse[VisualPackageDetail](data=detail)


@router.post("/packages/collect", response_model=ApiResponse[VisualPackageCollectResponse])
@idempotent(api_code="API-017", required=True)
async def api_017_collect_visual_packages(
    body: VisualPackageCollectRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("visual:package:write")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[VisualPackageCollectResponse]:
    """API-017: Collect & evaluate five-slot media completeness (REQ-020 / RULE-018)."""
    client_ip = request.client.host if request.client else ""
    data = await collect_visual_packages(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[VisualPackageCollectResponse](data=data)


# =====================================================================
# DEV-026: API-018 Raw WORM Vault Archival & API-019 CIELAB/SSIM Audit
# =====================================================================


@router.post("/white-bg/archive-raw", response_model=ApiResponse[WhiteBgPipelineResponse])
@idempotent(api_code="API-018-RAW", required=False)
async def api_018_archive_raw_multipart(
    request: Request,
    spu_code: str = Form(..., min_length=6, max_length=32),
    file: UploadFile = File(...),
    version: int | None = Form(default=None),
    user_ctx: UserContext = Depends(_require_raw_or_white_bg_perm),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[WhiteBgPipelineResponse]:
    """Multipart upload archiving studio raw photo into MinIO WORM `raw-vault` with SHA-256."""
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    data = await archive_raw_photo_bytes(
        session,
        user_ctx,
        spu_code=spu_code,
        files=[(file.filename or "raw.png", file_bytes, file.content_type or "image/png")],
        expected_version=version,
        client_ip=client_ip,
    )
    return ApiResponse[WhiteBgPipelineResponse](data=data)


@router.get("/white-bg/manual-queue", response_model=ApiResponse[ManualDesignerQueueResponse])
async def api_018_list_manual_designer_queue(
    keyword: str | None = Query(default=None, description="按货号或款名模糊检索"),
    craft_tag: str | None = Query(default=None, description="按非常规工艺标签筛选"),
    only_circuit_broken: bool = Query(default=False, description="仅看纹理SSIM熔断项"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("visual:package:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ManualDesignerQueueResponse]:
    """List MANUAL_DESIGNER white-bg queue & 80/20 routing telemetry for PAGE-008."""
    data = await list_manual_designer_queue(
        session,
        keyword=keyword,
        craft_tag=craft_tag,
        only_circuit_broken=only_circuit_broken,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[ManualDesignerQueueResponse](data=data)


@router.post("/white-bg/batch-run", response_model=ApiResponse[WhiteBgBatchRunResponse])
@idempotent(api_code="API-018-BATCH", required=False)
async def api_018_white_bg_batch_run(
    body: WhiteBgBatchRunRequest,
    request: Request,
    user_ctx: UserContext = Depends(_require_raw_or_white_bg_perm),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[WhiteBgBatchRunResponse]:
    """Batch execute API-018 RUN_WHITE_BG across multiple SPUs with 80/20 craft routing."""
    client_ip = request.client.host if request.client else ""
    data = await run_white_bg_batch(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[WhiteBgBatchRunResponse](data=data)


@router.post("/white-bg/pipeline", response_model=ApiResponse[WhiteBgPipelineResponse])
@idempotent(api_code="API-018", required=False)
async def api_018_white_bg_pipeline(
    body: WhiteBgPipelineRequest,
    request: Request,
    user_ctx: UserContext = Depends(_require_raw_or_white_bg_perm),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[WhiteBgPipelineResponse]:
    """API-018: ARCHIVE_RAW (SHA-256 WORM) or RUN_WHITE_BG (42213 gate + craft routing)."""
    client_ip = request.client.host if request.client else ""
    data = await execute_white_bg_pipeline(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[WhiteBgPipelineResponse](data=data)


@router.post("/white-bg/audit-and-benchmark", response_model=ApiResponse[VisualColorAuditResponse])
@idempotent(api_code="API-019", required=False)
async def api_019_audit_and_benchmark(
    body: VisualColorAuditRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("visual:white_bg:audit")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[VisualColorAuditResponse]:
    """API-019: Maintain lighting benchmark & run CIELAB ΔE2000 / Laplacian SSIM fidelity audit."""
    client_ip = request.client.host if request.client else ""
    data = await execute_color_audit_and_benchmark(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[VisualColorAuditResponse](data=data)


@router.post("/white-bg/{package_id}/audit", response_model=ApiResponse[VisualColorAuditResponse])
@idempotent(api_code="API-019-AUDIT", required=False)
async def api_019_audit_by_package_id(
    package_id: int,
    body: VisualColorAuditRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("visual:white_bg:audit")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[VisualColorAuditResponse]:
    """REST alias (`PAGE-008`) for API-019 color fidelity audit on a specific package_id."""
    client_ip = request.client.host if request.client else ""
    merged = body.model_copy(update={"package_id": package_id})
    data = await execute_color_audit_and_benchmark(session, user_ctx, merged, client_ip=client_ip)
    return ApiResponse[VisualColorAuditResponse](data=data)


@router.post(
    "/white-bg/{package_id}/measure-upload",
    response_model=ApiResponse[VisualColorAuditResponse],
)
@idempotent(api_code="API-019-MEASURE", required=False)
async def api_019_measure_upload(
    package_id: int,
    request: Request,
    white_bg_file: UploadFile = File(...),
    raw_file: UploadFile | None = File(default=None),
    audit_decision: VisualAuditDecision = Form(default="AUTO_EVALUATE"),
    audit_comment: str = Form(default=""),
    version: int | None = Form(default=None),
    user_ctx: UserContext = Depends(require_perms("visual:white_bg:audit")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[VisualColorAuditResponse]:
    """Multipart pixel CIELAB ΔE2000 & Laplacian SSIM measurement against `raw-vault` archive."""
    wb_bytes = await white_bg_file.read()
    raw_bytes = await raw_file.read() if raw_file is not None else None
    client_ip = request.client.host if request.client else ""
    data = await execute_color_audit_and_benchmark(
        session,
        user_ctx,
        VisualColorAuditRequest(
            mode="AUDIT_IMAGE",
            package_id=package_id,
            audit_decision=audit_decision,
            audit_comment=audit_comment,
            version=version,
        ),
        raw_bytes_override=raw_bytes,
        white_bg_bytes_override=wb_bytes,
        client_ip=client_ip,
    )
    return ApiResponse[VisualColorAuditResponse](data=data)
