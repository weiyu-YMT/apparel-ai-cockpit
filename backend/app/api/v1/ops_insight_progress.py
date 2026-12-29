"""Routes for DEV-028: API-028 (3-channel masked review clustering) & API-029 (work progress CHK-013)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.exceptions import BizError, ErrorCode
from app.core.idempotency import idempotent
from app.core.security import UserContext, get_current_user, record_security_audit, require_perms
from app.schemas.common import ApiResponse, PaginatedData
from app.schemas.ops_insight_progress import (
    KnowledgeBaseListResponse,
    KnowledgeEntryItem,
    KnowledgeSopPatrolRequest,
    ReviewClusterRequest,
    ReviewClusterResponse,
    TeamProgressAndKnowledgeRequest,
    TeamProgressAndKnowledgeResponse,
    WorkProgressListResponse,
)
from app.services.ops_insight_progress_service import (
    build_review_template_xlsx,
    import_reviews_excel,
    list_review_insights,
    list_work_progress_reports,
    run_review_cluster_and_benchmark,
    run_team_progress_and_knowledge,
)
from app.services.ops_knowledge_benchmark_service import (
    list_knowledge_base,
    reuse_knowledge_entry,
)

router = APIRouter(tags=["ops-insight-progress"])

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


async def _require_any_perm(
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


@router.get(
    "/ops/reviews/insights",
    response_model=ApiResponse[PaginatedData[ReviewClusterResponse]],
)
async def api_list_review_insights(
    request: Request,
    insight_type: str = Query(
        default="SELF_REVIEW_LOOK",
        description="SELF_REVIEW_LOOK / COMPETITOR_EVAL_BENCH",
    ),
    spu_code: str | None = Query(default=None, description="按 SPU 货号过滤"),
    channel_code: str | None = Query(
        default=None, description="DOUYIN / TMALL / WECHAT_VIDEO / XIAOHONGSHU"
    ),
    period_code: str | None = Query(default=None, description="周期编码如 2026-W52"),
    publish_status: str | None = Query(default=None, description="DRAFT / PUBLISHED"),
    keyword: str | None = Query(default=None, description="按款号 / 商品名 / 竞品品牌检索"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[ReviewClusterResponse]]:
    """List persisted 3-channel masked review insights or competitor benchmarks (PAGE-012)."""
    await _require_any_perm(
        session,
        request,
        user_ctx,
        {"ops:reviews:analyze", "ops:reviews:read"},
        action_label="REVIEWS_LIST",
        denied_msg="缺少爆款评价聚类洞察查看权限，操作已拦截",
    )
    data = await list_review_insights(
        session,
        insight_type=insight_type,
        spu_code=spu_code,
        channel_code=channel_code,
        period_code=period_code,
        publish_status=publish_status,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[ReviewClusterResponse]](data=data)


@router.get("/ops/reviews/template")
async def api_download_review_template(
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Download zero-cost `.xlsx` template for 3-channel hot-style review import."""
    await _require_any_perm(
        session,
        request,
        user_ctx,
        {"ops:reviews:analyze", "ops:reviews:read"},
        action_label="REVIEWS_TEMPLATE",
        denied_msg="缺少评价聚类导入模板下载权限，操作已拦截",
    )
    xlsx_bytes = build_review_template_xlsx()
    return Response(
        content=xlsx_bytes,
        media_type=XLSX_MIME,
        headers={
            "Content-Disposition": 'attachment; filename="hot_style_reviews_template.xlsx"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/ops/reviews/import",
    response_model=ApiResponse[ReviewClusterResponse],
)
@idempotent(api_code="API-028-IMPORT", required=True)
async def api_import_reviews_excel(
    request: Request,
    file: UploadFile = File(...),
    spu_code: str | None = Form(default=None),
    period_code: str | None = Form(default=None),
    publish_now: bool = Form(default=False),
    user_ctx: UserContext = Depends(require_perms("ops:reviews:analyze")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ReviewClusterResponse]:
    """Import `.xlsx` / `.csv` 3-channel reviews (`422/42202`), mask PII & run `SELF_CLUSTER`."""
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    res = await import_reviews_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "reviews.xlsx",
        spu_code_override=spu_code,
        period_code=period_code,
        publish_now=publish_now,
        client_ip=client_ip,
    )
    return ApiResponse[ReviewClusterResponse](data=res)


@router.post(
    "/ops/reviews/cluster-and-benchmark",
    response_model=ApiResponse[ReviewClusterResponse],
)
@idempotent(api_code="API-028", required=True)
async def api_028_reviews_cluster_and_benchmark(
    body: ReviewClusterRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("ops:reviews:analyze")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ReviewClusterResponse]:
    """API-028: 3-channel masked hot-style review clustering & 《卖点-买家需求清单》."""
    client_ip = request.client.host if request.client else ""
    res = await run_review_cluster_and_benchmark(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[ReviewClusterResponse](data=res)


@router.get(
    "/ops/team-progress",
    response_model=ApiResponse[WorkProgressListResponse],
)
async def api_list_team_progress(
    period_type: str | None = Query(default=None, description="WEEKLY / MONTHLY"),
    period_code: str | None = Query(default=None, description="周期如 2026-W52 / 2026-12"),
    channel_code: str | None = Query(
        default=None, description="DOUYIN / TMALL / WECHAT_VIDEO / XIAOHONGSHU / ALL_CHANNELS"
    ),
    status: str | None = Query(
        default=None, description="DRAFT / SUBMITTED / ABNORMAL_UNEXPLAINED / PUBLISHED"
    ),
    keyword: str | None = Query(default=None, description="按标题 / 编号检索"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("ops:knowledge:write")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[WorkProgressListResponse]:
    """List weekly/monthly channel work progress reports & live KPI summary (PAGE-012 Tab 2)."""
    data = await list_work_progress_reports(
        session,
        period_type=period_type,
        period_code=period_code,
        channel_code=channel_code,
        status=status,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[WorkProgressListResponse](data=data)


@router.post(
    "/ops/team-progress-and-knowledge",
    response_model=ApiResponse[TeamProgressAndKnowledgeResponse],
)
@idempotent(api_code="API-029", required=True)
async def api_029_team_progress_and_knowledge(
    body: TeamProgressAndKnowledgeRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("ops:knowledge:write")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[TeamProgressAndKnowledgeResponse]:
    """API-029: Weekly/Monthly channel work progress (`CHK-013`) & Knowledge Base (`CHK-014`)."""
    client_ip = request.client.host if request.client else ""
    res = await run_team_progress_and_knowledge(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[TeamProgressAndKnowledgeResponse](data=res)


# =====================================================================
# DEV-032: Ops Knowledge Base & 30d Uncaptured SOP Patrol (PAGE-012 Tab 3B)
# =====================================================================


@router.get(
    "/ops/knowledge-base",
    response_model=ApiResponse[KnowledgeBaseListResponse],
)
async def api_list_ops_knowledge_base(
    request: Request,
    category: str | None = Query(
        default=None,
        description="SOP_REVIEW / WEEKLY_SELLING_POINT / AI_PROMPT_TEMPLATE",
    ),
    keyword: str | None = Query(default=None, description="按标题/正文/标签/关联规则检索"),
    tag: str | None = Query(default=None, description="按标签过滤"),
    linked_rule_code: str | None = Query(default=None, description="按关联规则编码如 CHK-009 过滤"),
    status: str | None = Query(default=None, description="DRAFT / PUBLISHED"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[KnowledgeBaseListResponse]:
    """Search & list Ops Knowledge Base entries (`REQ-044` / PAGE-012 Tab 3B)."""
    await _require_any_perm(
        session,
        request,
        user_ctx,
        {"ops:knowledge:write", "ops:reviews:read", "ops:reviews:analyze"},
        action_label="KNOWLEDGE_BASE_LIST",
        denied_msg="缺少运营组内知识中台查看权限，操作已拦截",
    )
    data = await list_knowledge_base(
        session,
        category=category,
        keyword=keyword,
        tag=tag,
        linked_rule_code=linked_rule_code,
        status_filter=status,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[KnowledgeBaseListResponse](data=data)


@router.post(
    "/ops/knowledge-base/patrol-sop-gap",
    response_model=ApiResponse[TeamProgressAndKnowledgeResponse],
)
@idempotent(api_code="API-029-SOP-PATROL", required=True)
async def api_patrol_knowledge_sop_gap(
    request: Request,
    body: KnowledgeSopPatrolRequest | None = None,
    user_ctx: UserContext = Depends(require_perms("ops:knowledge:write")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[TeamProgressAndKnowledgeResponse]:
    """Scan 30-day recurring alerts (>=3 hits) lacking published SOPs & trigger `CHK-014`."""
    client_ip = request.client.host if request.client else ""
    req_obj = TeamProgressAndKnowledgeRequest(
        domain="KNOWLEDGE_BASE",
        action="PATROL_SOP_GAP",
        window_days=body.window_days if body else None,
        min_repeat_cnt=body.min_repeat_cnt if body else None,
    )
    res = await run_team_progress_and_knowledge(session, user_ctx, req_obj, client_ip=client_ip)
    return ApiResponse[TeamProgressAndKnowledgeResponse](data=res)


@router.post(
    "/ops/knowledge-base/{record_id}/reuse",
    response_model=ApiResponse[KnowledgeEntryItem],
)
@idempotent(api_code="API-029-REUSE", required=True)
async def api_reuse_knowledge_entry(
    record_id: int,
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[KnowledgeEntryItem]:
    """Increment `reuse_count` when an operator one-click copies/reuses a knowledge entry."""
    await _require_any_perm(
        session,
        request,
        user_ctx,
        {"ops:knowledge:write", "ops:reviews:read", "ops:reviews:analyze"},
        action_label="KNOWLEDGE_BASE_REUSE",
        denied_msg="缺少运营组内知识中台复用权限，操作已拦截",
    )
    client_ip = request.client.host if request.client else ""
    item = await reuse_knowledge_entry(session, user_ctx, record_id, client_ip=client_ip)
    return ApiResponse[KnowledgeEntryItem](data=item)
