"""Authentication and RBAC context assembly services (API-001)."""

from __future__ import annotations

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_log
from app.core.config import Settings, get_settings
from app.core.exceptions import BizError, ErrorCode
from app.core.security import (
    RoleCode,
    UserContext,
    build_user_context,
    create_access_token,
    verify_password,
)
from app.models.governance import SysUser
from app.schemas.auth import AuthMeData, DevAccountSummary, LoginResponseData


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


def _assert_dev_auto_login_allowed(settings: Settings) -> None:
    """Strictly gate dev-only passwordless preview endpoints (403/40301 in prod or disabled)."""
    if settings.APP_ENV.strip().lower() == "production" or not settings.DEV_AUTO_LOGIN_ENABLED:
        raise BizError(
            ErrorCode.RBAC_FORBIDDEN,
            "仅开发环境开启免密预览时允许调用",
        )


async def dev_auto_login_user(
    session: AsyncSession,
    *,
    username: str | None = None,
    client_ip: str = "",
    settings: Settings | None = None,
) -> LoginResponseData:
    """Issue a real HS256 JWT + audit log for a sandbox user strictly when dev auto-login is on."""
    cfg = settings or get_settings()
    _assert_dev_auto_login_allowed(cfg)

    explicit_username = (username or "").strip()
    target_username = explicit_username or cfg.DEV_AUTO_LOGIN_DEFAULT_USER.strip() or "gm"

    user = (
        await session.execute(
            select(SysUser).where(
                SysUser.username == target_username,
                SysUser.is_deleted.is_(False),
                SysUser.account_status == "ACTIVE",
            )
        )
    ).scalar_one_or_none()

    # If caller omitted explicit username and default user is missing, fall back to first active GM
    if user is None and not explicit_username:
        active_users = (
            await session.execute(
                select(SysUser)
                .where(
                    SysUser.is_deleted.is_(False),
                    SysUser.account_status == "ACTIVE",
                )
                .order_by(SysUser.id.asc())
            )
        ).scalars().all()
        user = next(
            (u for u in active_users if RoleCode.ROLE_GM.value in (u.role_codes_json or [])),
            None,
        )

    if user is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"免密预览账号不存在或已停用: {target_username}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    user_ctx = build_user_context(user)
    token, expires_in = create_access_token(user_ctx, settings=cfg)

    await write_audit_log(
        session,
        module_code="M00_SECURITY",
        action_code="DEV_AUTO_LOGIN",
        entity_type="sys_user",
        entity_id=user.username,
        before_snapshot={},
        after_snapshot={
            "user_id": user.id,
            "username": user.username,
            "dept_code": user.dept_code,
            "roles": list(user_ctx.roles),
            "mask_cost_price": user_ctx.mask_cost_price,
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=False,
    )
    await session.commit()

    return LoginResponseData(
        access_token=token,
        token_type="bearer",
        expires_in=expires_in,
        user=build_auth_me(user_ctx),
    )


async def list_dev_sandbox_accounts(
    session: AsyncSession,
    *,
    settings: Settings | None = None,
) -> list[DevAccountSummary]:
    """Return lightweight non-sensitive active sandbox accounts strictly when dev auto-login is on."""
    cfg = settings or get_settings()
    _assert_dev_auto_login_allowed(cfg)

    rows = (
        await session.execute(
            select(
                SysUser.username,
                SysUser.real_name,
                SysUser.dept_code,
                SysUser.role_codes_json,
            )
            .where(
                SysUser.is_deleted.is_(False),
                SysUser.account_status == "ACTIVE",
            )
            .order_by(SysUser.id.asc())
        )
    ).all()

    return [
        DevAccountSummary(
            username=str(row[0]),
            real_name=str(row[1]),
            dept_code=str(row[2]),
            role_codes=[str(r) for r in (row[3] or [])],
        )
        for row in rows
    ]
