"""Authentication and RBAC context assembly services (API-001)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BizError, ErrorCode
from app.core.security import (
    UserContext,
    build_user_context,
    create_access_token,
    verify_password,
)
from app.models.governance import SysUser
from app.schemas.auth import AuthMeData, LoginResponseData


def build_auth_me(user_ctx: UserContext) -> AuthMeData:
    """Map UserContext into Spec 02 API-001 AuthMeData DTO."""
    return AuthMeData(
        user_id=user_ctx.user_id,
        username=user_ctx.username,
        name=user_ctx.real_name,
        dept_code=user_ctx.dept_code,
        dept_name=user_ctx.dept_name,
        tier_level=user_ctx.tier_level,
        available_tiers=list(user_ctx.available_tiers),
        roles=list(user_ctx.roles),
        managed_channels=list(user_ctx.managed_channels),
        perm_codes=list(user_ctx.perm_codes),
        mask_cost_price=user_ctx.mask_cost_price,
    )


async def authenticate_user(
    session: AsyncSession,
    username: str,
    password: str,
) -> LoginResponseData:
    """Validate username + Argon2id password against live sys_user and mint JWT token."""
    user = (
        await session.execute(
            select(SysUser).where(
                SysUser.username == username.strip(),
                SysUser.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()

    if user is None or user.account_status != "ACTIVE":
        raise BizError(
            ErrorCode.TOKEN_EXPIRED_OR_INVALID,
            "用户名或密码错误，或账号已停用",
        )

    if not verify_password(password, user.password_hash):
        raise BizError(
            ErrorCode.TOKEN_EXPIRED_OR_INVALID,
            "用户名或密码错误，或账号已停用",
        )

    user_ctx = build_user_context(user)
    token, expires_in = create_access_token(user_ctx)
    return LoginResponseData(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=build_auth_me(user_ctx),
    )
