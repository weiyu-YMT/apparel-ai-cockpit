"""Risk & compliance routes: API-023 price ledger, API-024 promo recalc & API-025 patrol scan."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.exceptions import BizError, ErrorCode
from app.core.idempotency import idempotent
from app.core.security import UserContext, get_current_user, record_security_audit, require_perms
from app.schemas.common import ApiResponse, PaginatedData
from app.schemas.risk_compliance import (
    BannerPatrolItem,
    BannerRegisterRequest,
    PatrolScanRequest,
    PatrolScanResponse,
    PriceLedgerRequest,
    PriceLedgerResponse,
    PriceLedgerRowItem,
    PromoRecalcPatrolRequest,
    PromoRecalcPatrolResponse,
)
from app.services.banner_patrol_service import list_shop_banners, upsert_shop_banner
from app.services.risk_compliance_service import (
    execute_price_ledger_action,
    list_price_ledger,
    run_compliance_patrol_scan,
    run_promo_recalc_patrol,
)

router = APIRouter(prefix="/risk", tags=["risk-compliance"])


@router.get("/price-ledger", response_model=ApiResponse[PaginatedData[PriceLedgerRowItem]])
async def api_list_price_ledger(
    keyword: str | None = Query(default=None, description="按SKU编码/SPU货号/商品名称检索"),
    welfare_registered: bool | None = Query(default=None, description="筛选是否已登记福利款"),
    price_freeze_flag: bool | None = Query(default=None, description="筛选是否处于价格红灯冻结态"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("ops:price:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[PriceLedgerRowItem]]:
    """Paginated four-tier SKU price ledger for PAGE-010 Tab 1 (RULE-036 strips cost price)."""
    data = await list_price_ledger(
        session,
        keyword=keyword,
        welfare_registered=welfare_registered,
        price_freeze_flag=price_freeze_flag,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[PriceLedgerRowItem]](data=data)


@router.post("/price-ledger", response_model=ApiResponse[PriceLedgerResponse])
@idempotent(api_code="API-023", required=True)
async def api_023_price_ledger_action(
    body: PriceLedgerRequest,
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PriceLedgerResponse]:
    """API-023: Update 4-tier prices, register welfare (40305), unfreeze, or patrol (CHK-008/020)."""
    client_ip = request.client.host if request.client else ""
    perms = set(user_ctx.perm_codes)
    if body.action == "PATROL_PRICE_LEDGER":
        allowed = bool(perms & {"ops:price:apply", "ops:price:approve", "ops:patrol:scan"})
    else:
        allowed = bool(perms & {"ops:price:apply", "ops:price:approve"})

    if not allowed:
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={
                "action": body.action,
                "required_any_perm": (
                    ["ops:price:apply", "ops:price:approve", "ops:patrol:scan"]
                    if body.action == "PATROL_PRICE_LEDGER"
                    else ["ops:price:apply", "ops:price:approve"]
                ),
                "actual_roles": list(user_ctx.roles),
                "error_code": int(ErrorCode.RBAC_FORBIDDEN),
            },
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "缺少价格台账维护或巡检权限，操作已拦截")

    result = await execute_price_ledger_action(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[PriceLedgerResponse](data=result)


@router.post("/promo-recalc-patrol", response_model=ApiResponse[PromoRecalcPatrolResponse])
@idempotent(api_code="API-024", required=False)
async def api_024_promo_recalc_patrol(
    body: PromoRecalcPatrolRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("ops:promo:recalc")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PromoRecalcPatrolResponse]:
    """API-024: Pure-Decimal promo/coupon recalculation & end+15min expiry guard (CHK-022)."""
    client_ip = request.client.host if request.client else ""
    result = await run_promo_recalc_patrol(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[PromoRecalcPatrolResponse](data=result)


@router.post("/patrol-scan", response_model=ApiResponse[PatrolScanResponse])
@idempotent(api_code="API-025", required=False)
async def api_025_compliance_patrol_scan(
    body: PatrolScanRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("ops:patrol:scan")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PatrolScanResponse]:
    """API-025: Omnichannel compliance patrol (CHK-017/018/019/021/011) & live handcard precheck."""
    client_ip = request.client.host if request.client else ""
    result = await run_compliance_patrol_scan(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[PatrolScanResponse](data=result)


@router.get("/banners", response_model=ApiResponse[PaginatedData[BannerPatrolItem]])
async def api_list_shop_banners(
    request: Request,
    channel_code: str | None = Query(default=None, description="DOUYIN/TMALL/WECHAT_VIDEO/XIAOHONGSHU"),
    patrol_result: str | None = Query(default=None, description="OK/DEAD_LINK/TARGET_MISMATCH"),
    is_online: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[BannerPatrolItem]]:
    """List registered homepage banner slots & last dead-link patrol results (`REQ-026`)."""
    if not (set(user_ctx.perm_codes) & {"ops:patrol:scan", "visual:banner:patrol"}):
        client_ip = request.client.host if request.client else ""
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={"required_any_perm": ["ops:patrol:scan", "visual:banner:patrol"]},
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "无权查看首页海报死链巡检台账")

    data = await list_shop_banners(
        session,
        channel_code=channel_code,
        patrol_result=patrol_result,
        is_online=is_online,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[BannerPatrolItem]](data=data)


@router.post("/banners", response_model=ApiResponse[BannerPatrolItem])
@idempotent(api_code="API-025-BANNER", required=False)
async def api_upsert_shop_banner(
    body: BannerRegisterRequest,
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[BannerPatrolItem]:
    """Register or update a shop homepage banner jump-link target (`REQ-026`)."""
    client_ip = request.client.host if request.client else ""
    if not (set(user_ctx.perm_codes) & {"ops:patrol:scan", "visual:banner:patrol"}):
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={"required_any_perm": ["ops:patrol:scan", "visual:banner:patrol"]},
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "无权维护首页海报巡检映射配置")

    item = await upsert_shop_banner(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[BannerPatrolItem](data=item)
