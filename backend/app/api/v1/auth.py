"""Authentication & RBAC context routes: POST /api/v1/auth/login and API-001 GET /api/v1/auth/me."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import UserContext, get_current_user
from app.schemas.auth import AuthMeData, LoginRequest, LoginResponseData
from app.schemas.common import ApiResponse
from app.services.auth_service import authenticate_user, build_auth_me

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
