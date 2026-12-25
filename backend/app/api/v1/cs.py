"""Customer service AI assistant, Product-CS Q&A, script approval & QC dual-loop routes (API-032)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.exceptions import BizError, ErrorCode
from app.core.idempotency import idempotent
from app.core.security import UserContext, get_current_user, record_security_audit, require_perms
from app.schemas.common import ApiResponse, PaginatedData
from app.schemas.cs import (
    CsAssistantActionRequest,
    CsAssistantResponse,
    CsChannelCode,
    CsComplaintExcelImportResponse,
    CsDefectImportResponse,
    CsDefectReviewListResponse,
    CsImageSearchResponse,
    CsImageSearchStatsResponse,
    CsMonthlyQualityComparisonResponse,
    CsQaScriptItem,
    CsSpuSearchCandidate,
    CsVisualVectorIndexRequest,
    CsVisualVectorIndexResponse,
)
from app.services.cs_image_search_service import (
    MAX_QUERY_IMAGE_BYTES,
    decode_cs_image_base64,
    get_image_search_stats,
    index_visual_package_vectors,
    search_similar_styles_by_image,
)
from app.services.cs_qc_service import (
    build_complaints_template_xlsx,
    build_defects_template_xlsx,
    execute_cs_mode_b_action,
    get_monthly_quality_comparison,
    import_complaints_excel,
    import_defects_excel,
    list_defect_reviews,
    list_qa_and_scripts,
)
from app.services.cs_service import get_cs_spu_card, search_cs_spu_candidates

router = APIRouter(prefix="/cs", tags=["customer-service"])

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


async def _require_any_cs_perm(
    session: AsyncSession,
    request: Request,
    user_ctx: UserContext,
    required_any: set[str],
    *,
    action_label: str,
    denied_msg: str,
) -> None:
    if set(user_ctx.perm_codes) & required_any:
        return
    client_ip = request.client.host if request.client else ""
    await record_security_audit(
        session,
        action_code="RBAC_FORBIDDEN",
        entity_type="api_endpoint",
        entity_id=f"{request.method} {request.url.path}",
        user_ctx=user_ctx,
        detail={
            "action": action_label,
            "required_any_perm": sorted(required_any),
            "actual_roles": list(user_ctx.roles),
            "error_code": int(ErrorCode.RBAC_FORBIDDEN),
        },
        client_ip=client_ip,
    )
    raise BizError(ErrorCode.RBAC_FORBIDDEN, denied_msg)


@router.post("/assistant-and-qc-loop", response_model=ApiResponse[CsAssistantResponse])
@idempotent(api_code="API-032", required=False)
async def api_032_cs_assistant_and_qc_loop(
    body: CsAssistantActionRequest,
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CsAssistantResponse]:
    """API-032: Mode A instant SPU card (`GET_SPU_CARD`) + Mode B Q&A, Script Audit & CHK-036 Dual-Loop."""
    client_ip = request.client.host if request.client else ""

    if body.action == "GET_SPU_CARD":
        await _require_any_cs_perm(
            session,
            request,
            user_ctx,
            {"cs:assistant:use"},
            action_label="GET_SPU_CARD",
            denied_msg="缺少客服参数卡查询权限(cs:assistant:use)，操作已拦截",
        )
        data = await get_cs_spu_card(
            session,
            spu_code=body.spu_code,
            keyword=body.keyword,
            channel_code=body.channel_code,
            include_general_scripts=body.include_general_scripts,
        )
        return ApiResponse[CsAssistantResponse](data=data)

    if body.action == "IMAGE_SEARCH":
        await _require_any_cs_perm(
            session,
            request,
            user_ctx,
            {"cs:assistant:use"},
            action_label="IMAGE_SEARCH",
            denied_msg="缺少客服以图搜款权限(cs:assistant:use)，操作已拦截",
        )
        if not body.image_base64:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "IMAGE_SEARCH 必须传入 image_base64 截图数据")
        img_bytes = decode_cs_image_base64(body.image_base64)
        img_res = await search_similar_styles_by_image(
            session,
            image_bytes=img_bytes,
            top_k=body.top_k,
            channel_code=body.channel_code,
        )
        return ApiResponse[CsAssistantResponse](
            data=CsAssistantResponse(
                action="IMAGE_SEARCH",
                query_ms=img_res.elapsed_ms,
                focus_channel=body.channel_code,
                image_search_result=img_res,
                top_matches=img_res.top_matches,
                degraded_to_manual=img_res.degraded_to_manual,
                operated_at=img_res.operated_at,
            )
        )

    if body.action == "INDEX_VISUAL_VECTORS":
        await _require_any_cs_perm(
            session,
            request,
            user_ctx,
            {"visual:package:write", "visual:white_bg:run", "cs:script:approve"},
            action_label="INDEX_VISUAL_VECTORS",
            denied_msg="缺少视觉向量索引构建权限，操作已拦截",
        )
        if not body.spu_code:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "INDEX_VISUAL_VECTORS 必须指定 spu_code")
        idx_res = await index_visual_package_vectors(
            session,
            user_ctx,
            CsVisualVectorIndexRequest(
                spu_code=body.spu_code,
                images=list(body.index_images_base64),
                include_storage_assets=body.include_storage_assets,
            ),
            client_ip=client_ip,
        )
        return ApiResponse[CsAssistantResponse](
            data=CsAssistantResponse(
                action="INDEX_VISUAL_VECTORS",
                vector_index_result=idx_res,
                audit_log_id=idx_res.audit_log_id,
                operated_at=idx_res.operated_at,
            )
        )

    if body.action in ("QA_ASK", "COMPLAINT_POLISH"):
        req_any = {"cs:assistant:use"}
        denied_msg = "缺少客服协同提问或客诉话术起草权限，操作已拦截"
    elif body.action in ("QA_DRAFT", "QA_PUBLISH"):
        req_any = {"product:spu:write", "cs:script:approve"}
        denied_msg = "仅商品专员、商品/客服主管或总经理可起草并沉淀商品专业问答"
    elif body.action in ("SCRIPT_AUDIT", "CLOSE_DEFECT_LOOP"):
        req_any = {"cs:script:approve"}
        denied_msg = "仅客服主管或总经理有权审核标准话术或关闭 CHK-036 双闭环"
    elif body.action == "IMPORT_DEFECT_TABLE":
        req_any = {"cs:qc_defect:import", "cs:qc_defect:warehouse_sign"}
        denied_msg = "缺少次品表导入与高频品控抓取权限，操作已拦截"
    elif body.action == "SIGN_WAREHOUSE_WARN":
        req_any = {"cs:qc_defect:warehouse_sign"}
        denied_msg = "仅后道仓管(ROLE_WAREHOUSE_QC)有权签收后道重点质检预警单"
    else:
        req_any = {"cs:assistant:use"}
        denied_msg = "缺少必要权限，操作已拦截"

    await _require_any_cs_perm(
        session,
        request,
        user_ctx,
        req_any,
        action_label=body.action,
        denied_msg=denied_msg,
    )
    res = await execute_cs_mode_b_action(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[CsAssistantResponse](data=res)


@router.get("/qa-scripts", response_model=ApiResponse[PaginatedData[CsQaScriptItem]])
async def api_list_cs_qa_scripts(
    entry_type: str | None = Query(default=None, description="PRODUCT_QA / CS_SCRIPT"),
    spu_code: str | None = Query(default=None, description="按 SPU 货号过滤"),
    approval_status: str | None = Query(default=None, description="DRAFT / APPROVED / REJECTED"),
    keyword: str | None = Query(default=None, description="按编号/货号/主题检索"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[CsQaScriptItem]]:
    """Paginated Product-CS Q&A & complaint script approval board (PAGE-014 Mode B Sub-Tabs 1 & 2)."""
    data = await list_qa_and_scripts(
        session,
        entry_type=entry_type,
        spu_code=spu_code,
        approval_status=approval_status,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[CsQaScriptItem]](data=data)


@router.get("/complaints/template")
async def api_download_complaints_template(
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
) -> Response:
    """Download zero-cost `.xlsx` template for weekly complaint PII masking & script polish."""
    xlsx_bytes = build_complaints_template_xlsx()
    return Response(
        content=xlsx_bytes,
        media_type=XLSX_MIME,
        headers={
            "Content-Disposition": 'attachment; filename="cs_weekly_complaints_template.xlsx"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/complaints/import", response_model=ApiResponse[CsComplaintExcelImportResponse])
@idempotent(api_code="API-032-COMPLAINTS-IMPORT", required=False)
async def api_import_cs_complaints(
    request: Request,
    file: UploadFile = File(...),
    spu_code: str | None = Form(default=None),
    user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CsComplaintExcelImportResponse]:
    """Import `.xlsx`/`.csv` weekly complaints (`422/42202`), mask PII & generate 3-part DRAFT scripts."""
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    res = await import_complaints_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "complaints.xlsx",
        spu_code_override=spu_code,
        client_ip=client_ip,
    )
    return ApiResponse[CsComplaintExcelImportResponse](data=res)


@router.get("/defects/template")
async def api_download_defects_template(
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
) -> Response:
    """Download zero-cost `.xlsx` template for 《次品表》 import (`REQ-057` / `CHK-036`)."""
    xlsx_bytes = build_defects_template_xlsx()
    return Response(
        content=xlsx_bytes,
        media_type=XLSX_MIME,
        headers={
            "Content-Disposition": 'attachment; filename="qc_defect_table_template.xlsx"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/defects/import", response_model=ApiResponse[CsDefectImportResponse])
@idempotent(api_code="API-032-DEFECTS-IMPORT", required=False)
async def api_import_cs_defects(
    request: Request,
    file: UploadFile = File(...),
    review_month: str | None = Form(default=None),
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CsDefectImportResponse]:
    """Import `.xlsx`/`.csv` 《次品表》 (`422/42223` missing cols, `422/42202` row errors) & trigger CHK-036."""
    await _require_any_cs_perm(
        session,
        request,
        user_ctx,
        {"cs:qc_defect:import", "cs:qc_defect:warehouse_sign"},
        action_label="IMPORT_DEFECT_EXCEL",
        denied_msg="缺少次品表导入权限，操作已拦截",
    )
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    res = await import_defects_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "defects.xlsx",
        review_month=review_month,
        client_ip=client_ip,
    )
    return ApiResponse[CsDefectImportResponse](data=res)


@router.get("/defects/reviews", response_model=ApiResponse[CsDefectReviewListResponse])
async def api_list_cs_defect_reviews(
    review_month: str | None = Query(default=None, description="复盘月份如 2026-12"),
    spu_code: str | None = Query(default=None, description="按 SPU 货号过滤"),
    approval_status: str | None = Query(
        default=None, description="DRAFT / DUAL_LOOP_OPEN / DUAL_LOOP_CLOSED"
    ),
    warehouse_sign_status: str | None = Query(
        default=None, description="NOT_REQUIRED / UNSIGNED / SIGNED_EXECUTING"
    ),
    keyword: str | None = Query(default=None, description="按编号/货号/缺陷类别检索"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CsDefectReviewListResponse]:
    """Paginated high-freq defect CHK-036 dual-loop board (PAGE-014 Mode B Sub-Tab 3)."""
    data = await list_defect_reviews(
        session,
        review_month=review_month,
        spu_code=spu_code,
        approval_status=approval_status,
        warehouse_sign_status=warehouse_sign_status,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[CsDefectReviewListResponse](data=data)


@router.get(
    "/defects/monthly-comparison",
    response_model=ApiResponse[CsMonthlyQualityComparisonResponse],
)
async def api_get_monthly_quality_comparison(
    review_month: str | None = Query(default=None, description="对比月份 YYYY-MM"),
    spu_code: str | None = Query(default=None, description="可选单款过滤"),
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CsMonthlyQualityComparisonResponse]:
    """Pure-Decimal 《月度次品率改善对比表》 comparing prev vs curr month defect rates (REQ-057)."""
    data = await get_monthly_quality_comparison(
        session,
        review_month=review_month,
        spu_code=spu_code,
    )
    return ApiResponse[CsMonthlyQualityComparisonResponse](data=data)


@router.get("/image-search/stats", response_model=ApiResponse[CsImageSearchStatsResponse])
async def api_get_cs_image_search_stats(
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CsImageSearchStatsResponse]:
    """Return PG16 pgvector HNSW visual search index readiness stats for PAGE-014."""
    stats = await get_image_search_stats(session)
    return ApiResponse[CsImageSearchStatsResponse](data=stats)


@router.post("/image-search", response_model=ApiResponse[CsImageSearchResponse])
async def api_cs_image_search_multipart(
    file: UploadFile = File(...),
    top_k: int = Form(default=5, ge=1, le=20),
    channel_code: CsChannelCode | None = Form(default=None),
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CsImageSearchResponse]:
    """Multipart Ctrl+V screenshot / local detail image search (REQ-054 / <=3s pgvector HNSW TOP5)."""
    file_bytes = await file.read(MAX_QUERY_IMAGE_BYTES + 1)
    data = await search_similar_styles_by_image(
        session,
        image_bytes=file_bytes,
        top_k=top_k,
        channel_code=channel_code,
    )
    return ApiResponse[CsImageSearchResponse](data=data)


@router.post("/image-search/index", response_model=ApiResponse[CsVisualVectorIndexResponse])
@idempotent(api_code="API-032-VECTOR-INDEX", required=False)
async def api_cs_index_visual_vectors(
    body: CsVisualVectorIndexRequest,
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CsVisualVectorIndexResponse]:
    """Explicit sync pgvector HNSW multi-scale indexing for a visual package."""
    await _require_any_cs_perm(
        session,
        request,
        user_ctx,
        {"visual:package:write", "visual:white_bg:run", "cs:script:approve"},
        action_label="INDEX_VISUAL_VECTORS",
        denied_msg="缺少视觉向量索引构建权限，操作已拦截",
    )
    client_ip = request.client.host if request.client else ""
    data = await index_visual_package_vectors(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[CsVisualVectorIndexResponse](data=data)


@router.get("/spu-cards/search", response_model=ApiResponse[list[CsSpuSearchCandidate]])
async def search_cs_spu_cards(
    keyword: str = Query(default="", max_length=128, description="按货号/SKU/商品简称/平台商品ID检索"),
    limit: int = Query(default=10, ge=1, le=20),
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[list[CsSpuSearchCandidate]]:
    """Debounced candidate lookup for PAGE-014 search input (0 cost/supplier fields)."""
    candidates = await search_cs_spu_candidates(session, keyword=keyword, limit=limit)
    return ApiResponse[list[CsSpuSearchCandidate]](data=candidates)


@router.get("/spu-cards/{spu_code}", response_model=ApiResponse[CsAssistantResponse])
async def get_cs_spu_card_by_code(
    spu_code: str,
    channel_code: CsChannelCode | None = Query(default=None, description="可选接待渠道高亮"),
    include_general_scripts: bool = Query(default=True, description="是否包含全店通用已审话术"),
    _user_ctx: UserContext = Depends(require_perms("cs:assistant:use")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CsAssistantResponse]:
    """Direct RESTful GET alias for API-032 GET_SPU_CARD (shares Redis hot cache & strict allowlist)."""
    data = await get_cs_spu_card(
        session,
        spu_code=spu_code,
        channel_code=channel_code,
        include_general_scripts=include_general_scripts,
    )
    return ApiResponse[CsAssistantResponse](data=data)
