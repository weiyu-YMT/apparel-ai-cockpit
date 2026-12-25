"""Supplier profile routes: API-013 save-and-patrol + paginated list & detail."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.idempotency import idempotent
from app.core.security import UserContext, require_perms
from app.schemas.common import ApiResponse, PaginatedData
from app.schemas.supplier import (
    SupplierProfileItem,
    SupplierSaveAndPatrolRequest,
    SupplierSaveAndPatrolResponse,
)
from app.services.supplier_service import (
    get_supplier_detail,
    list_suppliers,
    save_or_patrol_suppliers,
)

router = APIRouter(prefix="/suppliers", tags=["suppliers"])


@router.get("", response_model=ApiResponse[PaginatedData[SupplierProfileItem]])
async def list_supplier_profiles(
    keyword: str | None = Query(default=None, description="按编码/名称/信用代码搜索"),
    profile_status: str | None = Query(
        default=None, description="DRAFT/INCOMPLETE_WARNING/ACTIVE/PAUSED/ELIMINATED"
    ),
    supplier_type: str | None = Query(default=None, description="NEW/EXISTING"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("supplier:profile:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[SupplierProfileItem]]:
    """Paginated supplier profile ledger for PAGE-006 (RULE-036 strips settlement_terms_json)."""
    data = await list_suppliers(
        session,
        keyword=keyword,
        profile_status=profile_status,
        supplier_type=supplier_type,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[SupplierProfileItem]](data=data)


@router.get("/{supplier_code}", response_model=ApiResponse[SupplierProfileItem])
async def get_supplier_profile_detail(
    supplier_code: str,
    _user_ctx: UserContext = Depends(require_perms("supplier:profile:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SupplierProfileItem]:
    """Read single supplier profile detail (RULE-036 strips settlement_terms_json)."""
    item = await get_supplier_detail(session, supplier_code)
    return ApiResponse[SupplierProfileItem](data=item)


@router.post("/save-and-patrol", response_model=ApiResponse[SupplierSaveAndPatrolResponse])
@idempotent(api_code="API-013", required=True)
async def api_013_save_and_patrol_suppliers(
    body: SupplierSaveAndPatrolRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("supplier:profile:write")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SupplierSaveAndPatrolResponse]:
    """API-013: Save/validate 7-item supplier profile or execute Monday CHK-NEW1 patrol."""
    client_ip = request.client.host if request.client else ""
    data = await save_or_patrol_suppliers(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[SupplierSaveAndPatrolResponse](data=data)
