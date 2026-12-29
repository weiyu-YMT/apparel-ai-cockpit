"""Four-channel listing draft, 12+4 dual precheck & batch publish routes (API-020/021/022 / PAGE-009)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.ecom_adapter import LISTING_XLSX_MIME
from app.core.database import get_db_session
from app.core.idempotency import idempotent
from app.core.security import UserContext, require_perms
from app.schemas.common import ApiResponse
from app.schemas.visual_listing import (
    ListingBatchPublishRequest,
    ListingBatchPublishResponse,
    ListingDetailItem,
    ListingDraftGenerateRequest,
    ListingDraftGenerateResponse,
    ListingListResponse,
    ListingPatchRequest,
    ListingPrecheckRequest,
    ListingPrecheckResponse,
)
from app.services.listing_service import (
    batch_generate_listing_drafts,
    batch_publish_or_patrol_listings,
    download_listing_export_package,
    get_channel_listing_detail,
    list_channel_listings,
    patch_channel_listing,
    run_listing_precheck,
)

router = APIRouter(prefix="/listings", tags=["listings"])


@router.get("", response_model=ApiResponse[ListingListResponse])
async def api_list_channel_listings(
    keyword: str | None = Query(default=None, description="按货号/款名/渠道标题/平台商品ID检索"),
    channel_code: str | None = Query(
        default=None, description="DOUYIN/TMALL/WECHAT_VIDEO/XIAOHONGSHU"
    ),
    listing_status: str | None = Query(
        default=None,
        description="DRAFT/AI_CHECKING/INTERCEPTED/READY_TO_PUBLISH/PUBLISHED/OFFLINE_RECTIFYING",
    ),
    attr_check_status: str | None = Query(default=None, description="PENDING/PASS/INTERCEPTED"),
    visual_precheck_status: str | None = Query(
        default=None, description="PENDING/PASS/INTERCEPTED"
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("ops:listing:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ListingListResponse]:
    """Paginated four-channel listing pipeline with PAGE-009 tab counts."""
    data = await list_channel_listings(
        session,
        keyword=keyword,
        channel_code=channel_code,
        listing_status=listing_status,
        attr_check_status=attr_check_status,
        visual_precheck_status=visual_precheck_status,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[ListingListResponse](data=data)


@router.get("/export-packages/{package_name}")
async def api_download_listing_export_package(
    package_name: str,
    _user_ctx: UserContext = Depends(require_perms("ops:listing:read")),
) -> Response:
    """Download zero-cost multi-channel `.xlsx` pit-mapping upload package from MinIO."""
    valid_name, xlsx_bytes = await download_listing_export_package(package_name)
    return Response(
        content=xlsx_bytes,
        media_type=LISTING_XLSX_MIME,
        headers={
            "Content-Disposition": f'attachment; filename="{valid_name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{listing_id}", response_model=ApiResponse[ListingDetailItem])
async def api_get_channel_listing_detail(
    listing_id: int,
    _user_ctx: UserContext = Depends(require_perms("ops:listing:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ListingDetailItem]:
    """Read single channel listing draft detail with 12-attr grid & 4-visual QA report."""
    detail = await get_channel_listing_detail(session, listing_id)
    return ApiResponse[ListingDetailItem](data=detail)


@router.patch("/{listing_id}", response_model=ApiResponse[ListingDetailItem])
@idempotent(api_code="API-020", required=True)
async def api_patch_channel_listing(
    listing_id: int,
    body: ListingPatchRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("ops:listing:draft")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ListingDetailItem]:
    """Update draft title/pit payload with optimistic lock (40901) & reset precheck to PENDING."""
    client_ip = request.client.host if request.client else ""
    detail = await patch_channel_listing(session, user_ctx, listing_id, body, client_ip=client_ip)
    return ApiResponse[ListingDetailItem](data=detail)


@router.post("/drafts/batch-generate", response_model=ApiResponse[ListingDraftGenerateResponse])
@idempotent(api_code="API-020", required=True)
async def api_020_batch_generate_listing_drafts(
    body: ListingDraftGenerateRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("ops:listing:draft")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ListingDraftGenerateResponse]:
    """API-020: Generate 4-channel listing drafts from active SPU + COMPLETE visual package."""
    client_ip = request.client.host if request.client else ""
    data = await batch_generate_listing_drafts(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[ListingDraftGenerateResponse](data=data)


@router.post("/precheck", response_model=ApiResponse[ListingPrecheckResponse])
@idempotent(api_code="API-021", required=True)
async def api_021_run_listing_precheck(
    body: ListingPrecheckRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("ops:listing:precheck")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ListingPrecheckResponse]:
    """API-021: Execute 12-item attribute check (CHK-003) + 4-item visual AI QA (CHK-025)."""
    client_ip = request.client.host if request.client else ""
    data = await run_listing_precheck(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[ListingPrecheckResponse](data=data)


@router.post("/batch-publish", response_model=ApiResponse[ListingBatchPublishResponse])
@idempotent(api_code="API-022", required=True)
async def api_022_batch_publish_or_patrol(
    body: ListingBatchPublishRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("ops:listing:publish")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ListingBatchPublishResponse]:
    """API-022: Batch publish pit-mapped ready drafts & PATROL_BYPASS unverified links (CHK-027)."""
    client_ip = request.client.host if request.client else ""
    data = await batch_publish_or_patrol_listings(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[ListingBatchPublishResponse](data=data)
