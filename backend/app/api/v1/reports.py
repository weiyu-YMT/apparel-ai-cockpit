"""Business Reports routes for DEV-022: API-005 Sales Summary & API-007 Ad ROI Funnel.

Covers PAGE-002 Tab 1 (Multi-Channel Sales Summary) and Tab 3 (4-Platform Ad ROI Funnel & GM Lock):
- `GET  /api/v1/reports/sales/summary`
- `GET  /api/v1/reports/sales/template`
- `POST /api/v1/reports/sales/upload-summarize`   (API-005)
- `POST /api/v1/reports/sales/import-excel`
- `GET  /api/v1/reports/ad-roi/summary`
- `GET  /api/v1/reports/ad-roi/template`
- `POST /api/v1/reports/ad-roi/analyze-or-confirm` (API-007; GM_CONFIRM_TARGETS -> 403/40302 for non-GM)
- `PUT  /api/v1/reports/ad-roi/targets`            (GM-only alias -> 403/40302 for non-GM)
- `POST /api/v1/reports/ad-roi/import-excel`
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.exceptions import BizError, ErrorCode
from app.core.idempotency import idempotent
from app.core.logging import SHANGHAI_TZ
from app.core.security import UserContext, get_current_user, record_security_audit, require_perms
from app.schemas.common import ApiResponse
from app.schemas.reports import (
    AdRoiAnalyzeOrConfirmRequest,
    AdRoiReportResponse,
    AdRoiTargetsUpdateRequest,
    CompetitorPeriodType,
    CompetitorReportGenerateRequest,
    CompetitorReportResponse,
    ReportPeriodType,
    SalesReportResponse,
    SalesReportUploadRequest,
)
from app.services.competitor_report_service import (
    MAX_COMPETITOR_EXCEL_BYTES,
    build_competitor_template_xlsx,
    generate_competitor_report,
    get_competitor_report_summary,
    import_competitor_excel,
)
from app.services.reports_service import (
    analyze_or_confirm_ad_roi,
    build_ad_roi_template_xlsx,
    build_sales_template_xlsx,
    get_ad_roi_report_summary,
    get_sales_report_summary,
    import_ad_roi_excel,
    import_sales_excel,
    upload_and_summarize_sales,
)

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter(prefix="/reports", tags=["reports"])


async def _require_ad_roi_access(
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> UserContext:
    """Allow users with `reports:ad_roi:analyze` or `reports:ad_roi:lock_target`; else 403/40301.

    Non-GM OPS users pass this gate so GM-only lock operations return exact `403 / 40302`
    (`GM_ONLY_ROI_LOCK`) with a durable security audit record instead of generic `40301`.
    """
    perms = set(user_ctx.perm_codes)
    if "reports:ad_roi:analyze" not in perms and "reports:ad_roi:lock_target" not in perms:
        client_ip = request.client.host if request.client else ""
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={
                "required_any_perms": ["reports:ad_roi:analyze", "reports:ad_roi:lock_target"],
                "actual_roles": list(user_ctx.roles),
                "dept_code": user_ctx.dept_code,
                "error_code": int(ErrorCode.RBAC_FORBIDDEN),
            },
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "缺少投放ROI报表访问权限，操作已拦截")
    return user_ctx


async def _require_competitor_read_access(
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> UserContext:
    perms = set(user_ctx.perm_codes)
    if "reports:competitor:generate" not in perms and "reports:sales:read" not in perms:
        client_ip = request.client.host if request.client else ""
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={
                "required_any_perms": ["reports:competitor:generate", "reports:sales:read"],
                "actual_roles": list(user_ctx.roles),
                "error_code": int(ErrorCode.RBAC_FORBIDDEN),
            },
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "缺少五大竞品分析报表查看权限，操作已拦截")
    return user_ctx


# =====================================================================
# API-005: Multi-Channel Sales Report Routes (PAGE-002 Tab 1)
# =====================================================================


@router.get("/sales/summary", response_model=ApiResponse[SalesReportResponse])
async def get_sales_summary_endpoint(
    period_type: ReportPeriodType = Query(default="DAILY", description="DAILY / WEEKLY / MONTHLY"),
    period_code: str | None = Query(default=None, description="统计周期编码如 2026-12-25 / 2026-W52"),
    channel_code: str | None = Query(default=None, description="可选单渠道筛选"),
    user_ctx: UserContext = Depends(require_perms("reports:sales:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SalesReportResponse]:
    """Read latest or requested period multi-channel sales report (DataScope filtered)."""
    data = await get_sales_report_summary(
        session,
        user_ctx,
        period_type=period_type,
        period_code=period_code,
        channel_code=channel_code,
    )
    return ApiResponse[SalesReportResponse](data=data)


@router.get("/sales/template")
async def download_sales_template_endpoint(
    _user_ctx: UserContext = Depends(require_perms("reports:sales:read")),
) -> Response:
    """Download standard zero-cost `.xlsx` sales report template."""
    xlsx_bytes = build_sales_template_xlsx()
    return Response(
        content=xlsx_bytes,
        media_type=XLSX_MIME,
        headers={
            "Content-Disposition": 'attachment; filename="sales_report_template.xlsx"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/sales/upload-summarize", response_model=ApiResponse[SalesReportResponse])
@idempotent(api_code="API-005", required=False)
async def api_005_sales_upload_summarize(
    body: SalesReportUploadRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("reports:sales:upload")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SalesReportResponse]:
    """API-005: Upload channel sales metrics, compute pure-Decimal completion/gap & 10s AI draft."""
    client_ip = request.client.host if request.client else ""
    data = await upload_and_summarize_sales(
        session,
        user_ctx,
        body,
        client_ip=client_ip,
    )
    return ApiResponse[SalesReportResponse](data=data)


@router.post("/sales/import-excel", response_model=ApiResponse[SalesReportResponse])
@idempotent(api_code="API-005-IMPORT", required=False)
async def api_005_sales_import_excel(
    request: Request,
    file: UploadFile = File(...),
    period_type: ReportPeriodType = Form(default="DAILY"),
    period_code: str = Form(..., min_length=4, max_length=20),
    user_ctx: UserContext = Depends(require_perms("reports:sales:upload")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SalesReportResponse]:
    """Upload `.xlsx`/`.csv` sales sheet returning row-level `ExcelRowError[]` on validation failure."""
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    data = await import_sales_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "sales.xlsx",
        period_type=period_type,
        period_code=period_code,
        client_ip=client_ip,
    )
    return ApiResponse[SalesReportResponse](data=data)


# =====================================================================
# API-007: 4-Platform Ad ROI Funnel & GM Lock Routes (PAGE-002 Tab 3)
# =====================================================================


@router.get("/ad-roi/summary", response_model=ApiResponse[AdRoiReportResponse])
async def get_ad_roi_summary_endpoint(
    period_code: str | None = Query(default=None, description="统计周编码如 2026-W52"),
    platform_code: str | None = Query(default=None, description="可选单投放平台筛选"),
    _user_ctx: UserContext = Depends(_require_ad_roi_access),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[AdRoiReportResponse]:
    """Read latest or requested 4-platform Ad ROI funnel report with live SUM-016 targets."""
    data = await get_ad_roi_report_summary(
        session,
        period_code=period_code,
        platform_code=platform_code,
    )
    return ApiResponse[AdRoiReportResponse](data=data)


@router.get("/ad-roi/template")
async def download_ad_roi_template_endpoint(
    _user_ctx: UserContext = Depends(_require_ad_roi_access),
) -> Response:
    """Download standard zero-cost `.xlsx` 4-platform Ad ROI funnel template."""
    xlsx_bytes = build_ad_roi_template_xlsx()
    return Response(
        content=xlsx_bytes,
        media_type=XLSX_MIME,
        headers={
            "Content-Disposition": 'attachment; filename="ad_roi_report_template.xlsx"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/ad-roi/analyze-or-confirm", response_model=ApiResponse[AdRoiReportResponse])
@idempotent(api_code="API-007", required=False)
async def api_007_ad_roi_analyze_or_confirm(
    body: AdRoiAnalyzeOrConfirmRequest,
    request: Request,
    user_ctx: UserContext = Depends(_require_ad_roi_access),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[AdRoiReportResponse]:
    """API-007: Analyze 4-platform ROI funnel, publish report, or GM-lock SUM-016 targets (40302)."""
    client_ip = request.client.host if request.client else ""
    data = await analyze_or_confirm_ad_roi(
        session,
        user_ctx,
        body,
        client_ip=client_ip,
    )
    return ApiResponse[AdRoiReportResponse](data=data)


@router.put("/ad-roi/targets", response_model=ApiResponse[AdRoiReportResponse])
@idempotent(api_code="API-007-TARGETS", required=False)
async def api_007_ad_roi_lock_targets(
    body: AdRoiTargetsUpdateRequest,
    request: Request,
    user_ctx: UserContext = Depends(_require_ad_roi_access),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[AdRoiReportResponse]:
    """GM-only REST alias to lock SUM-016 4-platform ROI benchmarks (non-GM -> 403 / 40302)."""
    client_ip = request.client.host if request.client else ""
    now_sh = datetime.now(SHANGHAI_TZ)
    default_week = f"{now_sh.isocalendar().year}-W{now_sh.isocalendar().week:02d}"
    resolved_rule_version = body.version if body.version is not None else body.rule_version
    data = await analyze_or_confirm_ad_roi(
        session,
        user_ctx,
        AdRoiAnalyzeOrConfirmRequest(
            action="GM_CONFIRM_TARGETS",
            period_code=(body.period_code or default_week).strip(),
            roi_targets=body.roi_targets,
            rule_version=resolved_rule_version,
        ),
        client_ip=client_ip,
    )
    return ApiResponse[AdRoiReportResponse](data=data)


@router.post("/ad-roi/import-excel", response_model=ApiResponse[AdRoiReportResponse])
@idempotent(api_code="API-007-IMPORT", required=False)
async def api_007_ad_roi_import_excel(
    request: Request,
    file: UploadFile = File(...),
    period_code: str = Form(..., min_length=4, max_length=20),
    user_ctx: UserContext = Depends(_require_ad_roi_access),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[AdRoiReportResponse]:
    """Upload `.xlsx`/`.csv` ad funnel sheet returning row-level `ExcelRowError[]` on errors."""
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    data = await import_ad_roi_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "ad_roi.xlsx",
        period_code=period_code,
        client_ip=client_ip,
    )
    return ApiResponse[AdRoiReportResponse](data=data)


# =====================================================================
# DEV-032 / API-006: 5-Competitor Anti-Hallucination Reports (PAGE-002 Tab 2)
# =====================================================================


@router.get("/competitors/summary", response_model=ApiResponse[CompetitorReportResponse])
async def get_competitor_summary_endpoint(
    period_type: CompetitorPeriodType = Query(default="WEEKLY", description="WEEKLY / MONTHLY"),
    period_code: str | None = Query(default=None, description="统计周期如 2026-W52 / 2026-12"),
    _user_ctx: UserContext = Depends(_require_competitor_read_access),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CompetitorReportResponse]:
    """Read latest or requested period 5-competitor report (missing shops explicitly NOT_COLLECTED)."""
    data = await get_competitor_report_summary(
        session,
        period_type=period_type,
        period_code=period_code,
    )
    return ApiResponse[CompetitorReportResponse](data=data)


@router.get("/competitors/template")
async def download_competitor_template_endpoint(
    _user_ctx: UserContext = Depends(_require_competitor_read_access),
) -> Response:
    """Download zero-cost `.xlsx` template for 5-competitor flagship store monitoring."""
    xlsx_bytes = build_competitor_template_xlsx()
    return Response(
        content=xlsx_bytes,
        media_type=XLSX_MIME,
        headers={
            "Content-Disposition": 'attachment; filename="competitor_monitor_template.xlsx"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/competitors/generate", response_model=ApiResponse[CompetitorReportResponse])
@idempotent(api_code="API-006", required=False)
async def api_006_generate_competitor_report(
    body: CompetitorReportGenerateRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("reports:competitor:generate")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CompetitorReportResponse]:
    """API-006: Generate 5-competitor anti-hallucination weekly/monthly report (REQ-007 / TC-006)."""
    client_ip = request.client.host if request.client else ""
    data = await generate_competitor_report(
        session,
        user_ctx,
        body,
        client_ip=client_ip,
    )
    return ApiResponse[CompetitorReportResponse](data=data)


@router.post("/competitors/import-excel", response_model=ApiResponse[CompetitorReportResponse])
@idempotent(api_code="API-006-IMPORT", required=False)
async def api_006_import_competitor_excel(
    request: Request,
    file: UploadFile = File(...),
    period_type: CompetitorPeriodType = Form(default="WEEKLY"),
    period_code: str = Form(..., min_length=4, max_length=20),
    publish: bool = Form(default=False),
    user_ctx: UserContext = Depends(require_perms("reports:competitor:generate")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CompetitorReportResponse]:
    """Import `.xlsx`/`.csv` competitor monitoring sheet (`422/42202` `ExcelRowError[]`) & generate report."""
    file_bytes = await file.read(MAX_COMPETITOR_EXCEL_BYTES + 1)
    client_ip = request.client.host if request.client else ""
    data = await import_competitor_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "competitors.xlsx",
        period_type=period_type,
        period_code=period_code,
        publish=publish,
        client_ip=client_ip,
    )
    return ApiResponse[CompetitorReportResponse](data=data)
