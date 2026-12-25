"""Sample garment routes: API-015 inbound/ledger/detail & API-016 loan-and-patrol."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.idempotency import idempotent
from app.core.security import UserContext, require_perms
from app.schemas.common import ApiResponse
from app.schemas.sample import (
    SampleCreateRequest,
    SampleCreateResponse,
    SampleGarmentDetail,
    SampleLedgerPage,
    SampleLoanAndPatrolRequest,
    SampleLoanAndPatrolResponse,
)
from app.services.sample_service import (
    create_sample_garment,
    execute_sample_loan_or_patrol,
    get_sample_detail,
    list_sample_garments,
)

router = APIRouter(prefix="/samples", tags=["samples"])


@router.get("", response_model=ApiResponse[SampleLedgerPage])
async def api_015_list_samples(
    sample_status: str | None = Query(default=None, description="9类样衣状态枚举筛选"),
    storage_zone: str | None = Query(default=None, description="存放库位区"),
    holder_user_id: int | None = Query(default=None, ge=1, description="当前持有人 ID"),
    keyword: str | None = Query(default=None, description="按样衣唯一码或款名检索"),
    overdue_only: bool = Query(default=False, description="仅看逾期未归还样衣"),
    abnormal_only: bool = Query(default=False, description="仅看找不到/损坏/丢失异常样衣"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("product:sample:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SampleLedgerPage]:
    """API-015 paginated sample garment status ledger & summary cards (PAGE-007)."""
    data = await list_sample_garments(
        session,
        sample_status=sample_status,
        storage_zone=storage_zone,
        holder_user_id=holder_user_id,
        keyword=keyword,
        overdue_only=overdue_only,
        abnormal_only=abnormal_only,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[SampleLedgerPage](data=data)


@router.get("/{sample_code}", response_model=ApiResponse[SampleGarmentDetail])
async def get_sample_garment_detail(
    sample_code: str,
    _user_ctx: UserContext = Depends(require_perms("product:sample:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SampleGarmentDetail]:
    """Fetch single sample garment detail and append-only loan timeline."""
    data = await get_sample_detail(session, sample_code)
    return ApiResponse[SampleGarmentDetail](data=data)


@router.post("", response_model=ApiResponse[SampleCreateResponse])
@idempotent(api_code="API-015", required=True)
async def api_015_create_sample(
    body: SampleCreateRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("product:sample:write")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SampleCreateResponse]:
    """API-015: Register inbound sample garment with unique code, QR label & INBOUND log."""
    client_ip = request.client.host if request.client else ""
    data = await create_sample_garment(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[SampleCreateResponse](data=data)


@router.post("/loan-and-patrol", response_model=ApiResponse[SampleLoanAndPatrolResponse])
@idempotent(api_code="API-016", required=True)
async def api_016_sample_loan_and_patrol(
    body: SampleLoanAndPatrolRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("product:sample:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SampleLoanAndPatrolResponse]:
    """API-016: Race-free sample borrow (40905), return, abnormal follow-up & CHK-NEW2 patrol."""
    client_ip = request.client.host if request.client else ""
    data = await execute_sample_loan_or_patrol(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[SampleLoanAndPatrolResponse](data=data)
