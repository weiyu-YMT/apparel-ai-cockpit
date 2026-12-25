"""Product master SSOT & compliance validation routes: API-009, detail/list, batch import & API-010."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.erp_adapter import ERP_XLSX_MIME
from app.core.database import get_db_session
from app.core.idempotency import idempotent
from app.core.security import UserContext, require_perms
from app.schemas.common import ApiResponse, PaginatedData
from app.schemas.erp import ErpSyncAndCheckRequest, ErpSyncAndCheckResponse
from app.schemas.product import (
    ComplianceValidateRequest,
    ComplianceValidateResponse,
    SpuBatchImportResponse,
    SpuDetailItem,
    SpuSaveValidateRequest,
    SpuSaveValidateResponse,
    SpuSummaryItem,
)
from app.services.erp_sync_service import download_erp_package, execute_erp_sync_and_check
from app.services.product_service import (
    batch_import_spus_from_excel,
    get_spu_detail,
    list_spus,
    save_and_validate_spu,
    validate_spu_compliance,
)

router = APIRouter(prefix="/products", tags=["products"])


@router.get("/spu", response_model=ApiResponse[PaginatedData[SpuSummaryItem]])
async def list_product_spus(
    keyword: str | None = Query(default=None, description="按货号/内部款名/标准标题搜索"),
    master_status: str | None = Query(default=None, description="DRAFT/VALIDATED_ACTIVE/ARCHIVED"),
    erp_sync_status: str | None = Query(
        default=None, description="UNSYNCED/PENDING_CONFIRM/SYNCED/DIFF_ABNORMAL"
    ),
    promotion_paused: bool | None = Query(default=None, description="是否暂停推广/直播"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("product:spu:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[SpuSummaryItem]]:
    """Paginated SPU list for PAGE-004."""
    data = await list_spus(
        session,
        keyword=keyword,
        master_status=master_status,
        erp_sync_status=erp_sync_status,
        promotion_paused=promotion_paused,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[SpuSummaryItem]](data=data)


@router.get("/spu/{spu_code}", response_model=ApiResponse[SpuDetailItem])
async def get_product_spu_detail(
    spu_code: str,
    user_ctx: UserContext = Depends(require_perms("product:spu:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SpuDetailItem]:
    """Read SPU + SKU detail with strict RULE-036 physical cost stripping (TC-001)."""
    item = await get_spu_detail(session, user_ctx, spu_code)
    return ApiResponse[SpuDetailItem](data=item)


@router.post("/spu/save-validate", response_model=ApiResponse[SpuSaveValidateResponse])
@idempotent(api_code="API-009", required=True)
async def api_009_save_validate_spu(
    body: SpuSaveValidateRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("product:spu:write")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SpuSaveValidateResponse]:
    """API-009: Create or edit SPU/SKU master data with uniqueness 40902 & RULE-009 linkage."""
    client_ip = request.client.host if request.client else ""
    data = await save_and_validate_spu(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[SpuSaveValidateResponse](data=data)


@router.post("/spu/batch-import", response_model=ApiResponse[SpuBatchImportResponse])
@idempotent(api_code="API-009-IMPORT", required=True)
async def api_009_batch_import_spus(
    request: Request,
    file: UploadFile = File(...),
    user_ctx: UserContext = Depends(require_perms("product:spu:write")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SpuBatchImportResponse]:
    """Batch import SPU/SKU rows from `.xlsx` template returning Spec 07 Ch4 row/column errors."""
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    data = await batch_import_spus_from_excel(session, user_ctx, file_bytes, client_ip=client_ip)
    return ApiResponse[SpuBatchImportResponse](data=data)


@router.post("/{spu_code}/compliance-validate", response_model=ApiResponse[ComplianceValidateResponse])
@idempotent(api_code="API-010", required=True)
async def api_010_validate_spu_compliance(
    spu_code: str,
    body: ComplianceValidateRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("product:spu:compliance")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ComplianceValidateResponse]:
    """API-010: Execution standard, GB 18401, 100.0% fiber sum, title anti-fraud & 10s OCR check."""
    client_ip = request.client.host if request.client else ""
    data = await validate_spu_compliance(
        session,
        user_ctx,
        spu_code=spu_code,
        req=body,
        client_ip=client_ip,
    )
    return ApiResponse[ComplianceValidateResponse](data=data)


@router.post("/erp-sync-and-check", response_model=ApiResponse[ErpSyncAndCheckResponse])
@idempotent(api_code="API-011", required=True)
async def api_011_erp_sync_and_check(
    body: ErpSyncAndCheckRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("product:erp:sync")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ErpSyncAndCheckResponse]:
    """API-011: Dual-channel ERP sync, manual receipt confirm, and published-SPU CHK-055 patrol."""
    client_ip = request.client.host if request.client else ""
    data = await execute_erp_sync_and_check(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[ErpSyncAndCheckResponse](data=data)


@router.get("/erp-packages/{package_name}")
async def download_erp_export_package(
    package_name: str,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("product:erp:sync")),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Download generated `.xlsx` ERP fallback package from MinIO `biz-assets` (RULE-036 guarded)."""
    client_ip = request.client.host if request.client else ""
    valid_name, xlsx_bytes = await download_erp_package(
        session,
        user_ctx,
        package_name,
        client_ip=client_ip,
    )
    return Response(
        content=xlsx_bytes,
        media_type=ERP_XLSX_MIME,
        headers={"Content-Disposition": f'attachment; filename="{valid_name}"'},
    )
