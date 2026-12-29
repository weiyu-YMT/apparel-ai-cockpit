"""Authentication & RBAC context routes: POST /api/v1/auth/login and API-001 GET /api/v1/auth/me."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.security import UserContext, get_current_user
from app.schemas.auth import (
    AuthMeData,
    DevAccountSummary,
    DevAutoLoginRequest,
    LoginRequest,
    LoginResponseData,
)
from app.schemas.common import ApiResponse
from app.services.auth_service import (
    authenticate_user,
    build_auth_me,
    dev_auto_login_user,
    list_dev_sandbox_accounts,
)

router = APIRouter(prefix="/auth", tags=["Auth & RBAC"])


@router.post(
    "/login",
    response_model=ApiResponse[LoginResponseData],
    summary="账号密码登录并签发 JWT Bearer 令牌",
)
async def login_endpoint(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[LoginResponseData]:
    """Authenticate local username/password against sys_user and return HS256 JWT + API-001 user."""
    login_data = await authenticate_user(session, payload.username, payload.password)
    return ApiResponse[LoginResponseData](data=login_data)


@router.get(
    "/me",
    response_model=ApiResponse[AuthMeData],
    summary="API-001 获取当前登录用户权限与三层工作台路由信息",
)
async def auth_me_endpoint(
    user_ctx: UserContext = Depends(get_current_user),
) -> ApiResponse[AuthMeData]:
    """Return authenticated user's department, 13-role RBAC set, perm_codes, and mask_cost_price."""
    return ApiResponse[AuthMeData](data=build_auth_me(user_ctx))


@router.post(
    "/dev-auto-login",
    response_model=ApiResponse[LoginResponseData],
    summary="开发环境免密预览登录（生产环境硬禁用 40301）",
)
async def dev_auto_login_endpoint(
    request: Request,
    payload: DevAutoLoginRequest | None = Body(default=None),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> ApiResponse[LoginResponseData]:
    """Issue a real JWT for a sandbox user strictly when DEV_AUTO_LOGIN_ENABLED=true outside prod."""
    client_ip = request.client.host if request.client else ""
    login_data = await dev_auto_login_user(
        session,
        username=payload.username if payload is not None else None,
        client_ip=client_ip,
        settings=settings,
    )
    return ApiResponse[LoginResponseData](data=login_data)


@router.get(
    "/dev-accounts",
    response_model=ApiResponse[list[DevAccountSummary]],
    summary="开发环境免密切角账号列表（生产环境硬禁用 40301）",
)
async def dev_accounts_endpoint(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> ApiResponse[list[DevAccountSummary]]:
    """List lightweight active sandbox accounts for 1-click dev role switching (no secrets)."""
    accounts = await list_dev_sandbox_accounts(session, settings=settings)
    return ApiResponse[list[DevAccountSummary]](data=accounts)
