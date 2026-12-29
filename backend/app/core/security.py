"""JWT authentication, 13-role RBAC matrix, permission resolution, and SoD guards (REQ-001)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

import jwt
from fastapi import Depends, Request
from jwt.exceptions import InvalidTokenError
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_log
from app.core.config import Settings, get_settings
from app.core.data_scope import dept_code_to_name
from app.core.database import get_db_session
from app.core.desensitize import can_view_cost, set_active_user_ctx
from app.core.exceptions import BizError, ErrorCode
from app.models.governance import GovAuditLog, SysUser

_password_hasher = PasswordHash.recommended()


class RoleCode(StrEnum):
    """Exact 13 authoritative RBAC roles from Spec 01 §5.1."""

    ROLE_PROD_SPEC = "ROLE_PROD_SPEC"
    ROLE_DATA_SPEC = "ROLE_DATA_SPEC"
    ROLE_ASSET_SPEC = "ROLE_ASSET_SPEC"
    ROLE_DESIGNER = "ROLE_DESIGNER"
    ROLE_LISTING_SPEC = "ROLE_LISTING_SPEC"
    ROLE_OPS_CHANNEL = "ROLE_OPS_CHANNEL"
    ROLE_PROC_SPEC = "ROLE_PROC_SPEC"
    ROLE_WAREHOUSE_QC = "ROLE_WAREHOUSE_QC"
    ROLE_CS_SPEC = "ROLE_CS_SPEC"
    ROLE_DEPT_HEAD = "ROLE_DEPT_HEAD"
    ROLE_COMPLIANCE = "ROLE_COMPLIANCE"
    ROLE_GM = "ROLE_GM"
    ROLE_SYS_ADMIN = "ROLE_SYS_ADMIN"


class WorkbenchTier(StrEnum):
    """Spec 02 API-001 & frontend workbench tiers."""

    EMP = "EMP"
    MGMT = "MGMT"
    GM = "GM"
    ADMIN = "ADMIN"


DB_TIER_TO_API_TIER: dict[str, WorkbenchTier] = {
    "EMPLOYEE": WorkbenchTier.EMP,
    "MANAGEMENT": WorkbenchTier.MGMT,
    "GM": WorkbenchTier.GM,
    "ADMIN": WorkbenchTier.ADMIN,
    # Pass-through if already normalized
    "EMP": WorkbenchTier.EMP,
    "MGMT": WorkbenchTier.MGMT,
}

ROLE_DEFAULT_TIER: dict[RoleCode, WorkbenchTier] = {
    RoleCode.ROLE_PROD_SPEC: WorkbenchTier.EMP,
    RoleCode.ROLE_DATA_SPEC: WorkbenchTier.EMP,
    RoleCode.ROLE_ASSET_SPEC: WorkbenchTier.EMP,
    RoleCode.ROLE_DESIGNER: WorkbenchTier.EMP,
    RoleCode.ROLE_LISTING_SPEC: WorkbenchTier.EMP,
    RoleCode.ROLE_OPS_CHANNEL: WorkbenchTier.EMP,
    RoleCode.ROLE_PROC_SPEC: WorkbenchTier.EMP,
    RoleCode.ROLE_WAREHOUSE_QC: WorkbenchTier.EMP,
    RoleCode.ROLE_CS_SPEC: WorkbenchTier.EMP,
    RoleCode.ROLE_DEPT_HEAD: WorkbenchTier.MGMT,
    RoleCode.ROLE_COMPLIANCE: WorkbenchTier.MGMT,
    RoleCode.ROLE_GM: WorkbenchTier.GM,
    RoleCode.ROLE_SYS_ADMIN: WorkbenchTier.ADMIN,
}

# Authoritative role -> perm_codes mapping aligned with Spec 01 §5.1 & Spec 02 API-001~032
ROLE_BASE_PERMISSIONS: dict[RoleCode, frozenset[str]] = {
    RoleCode.ROLE_PROD_SPEC: frozenset(
        {
            "cockpit:alerts:read",
            "product:spu:read",
            "product:spu:write",
            "product:spu:compliance",
            "product:erp:sync",
            "product:live:read",
            "product:live:submit",
            "product:sample:read",
            "product:sample:write",
            "ops:listing:read",
            "ops:price:read",
            "ops:reviews:read",
            "supplier:profile:read",
            "supplier:profile:write",
            "supplier:incident:create",
            "cs:assistant:use",
        }
    ),
    RoleCode.ROLE_DATA_SPEC: frozenset(
        {
            "cockpit:alerts:read",
            "product:spu:read",
            "product:spu:write",
            "ops:price:read",
            "ops:inventory:read",
            "ops:inventory:recalc",
        }
    ),
    RoleCode.ROLE_ASSET_SPEC: frozenset(
        {
            "cockpit:alerts:read",
            "product:spu:read",
            "visual:package:read",
            "visual:package:write",
            "ops:listing:read",
            "ops:listing:precheck",
        }
    ),
    RoleCode.ROLE_DESIGNER: frozenset(
        {
            "cockpit:alerts:read",
            "product:spu:read",
            "product:sample:read",
            "visual:package:read",
            "visual:package:write",
            "visual:white_bg:run",
            "visual:white_bg:audit",
            "visual:banner:patrol",
            "ops:listing:read",
            "ops:price:read",
            "ops:patrol:scan",
            "ops:reviews:read",
        }
    ),
    RoleCode.ROLE_LISTING_SPEC: frozenset(
        {
            "cockpit:alerts:read",
            "product:spu:read",
            "visual:package:read",
            "ops:listing:read",
            "ops:listing:draft",
            "ops:listing:precheck",
            "ops:listing:publish",
        }
    ),
    RoleCode.ROLE_OPS_CHANNEL: frozenset(
        {
            "cockpit:alerts:read",
            "product:spu:read",
            "product:live:read",
            "product:live:submit",
            "product:sample:read",
            "visual:package:read",
            "ops:listing:read",
            "ops:listing:draft",
            "ops:listing:precheck",
            "ops:price:read",
            "ops:price:apply",
            "ops:promo:recalc",
            "ops:patrol:scan",
            "ops:inventory:read",
            "ops:inventory:recalc",
            "ops:orders:read",
            "ops:orders:urge",
            "ops:reviews:analyze",
            "ops:knowledge:write",
            "reports:sales:read",
            "reports:sales:upload",
            "reports:competitor:generate",
            "reports:ad_roi:analyze",
            "proc:live_tier:collab",
        }
    ),
    RoleCode.ROLE_PROC_SPEC: frozenset(
        {
            "cockpit:alerts:read",
            "product:spu:read",
            "product:live:read",
            "supplier:profile:read",
            "supplier:profile:write",
            "supplier:incident:create",
            "ops:inventory:read",
            "ops:inventory:recalc",
            "ops:inventory:report_abnormal",
            "proc:po:read",
            "proc:po:write",
            "proc:live_tier:collab",
            "proc:inbound:reconcile",
            "proc:cost:view",
            "cs:assistant:use",
        }
    ),
    RoleCode.ROLE_WAREHOUSE_QC: frozenset(
        {
            "cockpit:alerts:read",
            "ops:inventory:read",
            "ops:inventory:report_abnormal",
            "ops:orders:read",
            "ops:orders:urge",
            "proc:po:read",
            "proc:inbound:reconcile",
            "supplier:incident:create",
            "cs:assistant:use",
            "cs:qc_defect:import",
            "cs:qc_defect:warehouse_sign",
        }
    ),
    RoleCode.ROLE_CS_SPEC: frozenset(
        {
            "cockpit:alerts:read",
            "product:spu:read",
            "ops:orders:read",
            "ops:orders:urge",
            "supplier:incident:create",
            "cs:assistant:use",
        }
    ),
    RoleCode.ROLE_DEPT_HEAD: frozenset(
        {
            "cockpit:overview:read",
            "cockpit:alerts:read",
            "cockpit:alerts:supervise",
            "cockpit:alerts:review",
            "product:spu:read",
        }
    ),
    RoleCode.ROLE_COMPLIANCE: frozenset(
        {
            "cockpit:alerts:read",
            "cockpit:alerts:compliance_review",
            "product:spu:read",
            "ops:price:read",
            "ops:patrol:scan",
        }
    ),
    RoleCode.ROLE_GM: frozenset(
        {
            "cockpit:overview:read",
            "cockpit:alerts:read",
            "cockpit:alerts:supervise",
            "cockpit:alerts:review",
            "reports:sales:read",
            "reports:sales:upload",
            "reports:competitor:generate",
            "reports:ad_roi:analyze",
            "reports:ad_roi:lock_target",
            "product:spu:read",
            "product:live:read",
            "product:live:audit",
            "product:sample:read",
            "product:sample:write",
            "visual:package:read",
            "visual:banner:patrol",
            "ops:listing:read",
            "ops:listing:draft",
            "ops:listing:precheck",
            "ops:listing:publish",
            "ops:price:read",
            "ops:price:apply",
            "ops:price:approve",
            "ops:promo:recalc",
            "ops:patrol:scan",
            "supplier:profile:read",
            "supplier:incident:create",
            "supplier:incident:gm_approve",
            "ops:inventory:read",
            "ops:inventory:recalc",
            "ops:inventory:report_abnormal",
            "ops:orders:read",
            "ops:orders:urge",
            "ops:reviews:read",
            "ops:reviews:analyze",
            "ops:knowledge:write",
            "proc:po:read",
            "proc:po:gm_approve",
            "proc:live_tier:collab",
            "proc:cost:view",
            "cs:assistant:use",
            "cs:script:approve",
            "cs:qc_defect:import",
        }
    ),
    RoleCode.ROLE_SYS_ADMIN: frozenset(
        {
            "sys:user:manage",
            "sys:audit:read",
            "sys:health:read",
        }
    ),
}

DEPT_HEAD_EXTRA_PERMISSIONS: dict[str, frozenset[str]] = {
    "PROD": frozenset(
        {
            "product:spu:write",
            "product:spu:compliance",
            "product:erp:sync",
            "product:live:read",
            "product:live:submit",
            "product:live:audit",
            "product:sample:read",
            "product:sample:write",
            "ops:listing:read",
            "ops:price:read",
            "ops:reviews:read",
            "supplier:profile:read",
            "supplier:profile:write",
            "supplier:incident:create",
            "supplier:incident:dept_approve",
            "proc:po:read",
            "proc:cost:view",
            "cs:assistant:use",
        }
    ),
    "VISUAL": frozenset(
        {
            "visual:package:read",
            "visual:package:write",
            "visual:white_bg:run",
            "visual:white_bg:audit",
            "visual:banner:patrol",
            "ops:listing:read",
            "ops:listing:precheck",
            "ops:listing:publish",
            "ops:price:read",
            "ops:patrol:scan",
        }
    ),
    "OPS": frozenset(
        {
            "reports:sales:read",
            "reports:sales:upload",
            "reports:competitor:generate",
            "reports:ad_roi:analyze",
            "product:live:read",
            "visual:package:read",
            "ops:listing:read",
            "ops:listing:draft",
            "ops:listing:precheck",
            "ops:listing:publish",
            "ops:price:read",
            "ops:price:apply",
            "ops:price:approve",
            "ops:promo:recalc",
            "ops:patrol:scan",
            "ops:inventory:read",
            "ops:inventory:recalc",
            "ops:inventory:report_abnormal",
            "ops:orders:read",
            "ops:orders:urge",
            "ops:reviews:analyze",
            "ops:knowledge:write",
            "proc:live_tier:collab",
        }
    ),
    "PROC": frozenset(
        {
            "supplier:profile:read",
            "supplier:profile:write",
            "supplier:incident:create",
            "supplier:incident:dept_approve",
            "proc:po:read",
            "proc:po:dept_approve",
            "proc:live_tier:collab",
            "proc:inbound:reconcile",
            "proc:cost:view",
            "ops:inventory:read",
            "ops:inventory:recalc",
            "ops:inventory:report_abnormal",
            "cs:assistant:use",
        }
    ),
    "CS": frozenset(
        {
            "ops:orders:read",
            "ops:orders:urge",
            "cs:assistant:use",
            "cs:script:approve",
            "cs:qc_defect:import",
        }
    ),
}


@dataclass(frozen=True, slots=True)
class UserContext:
    """Authenticated user security context attached to request & ContextVar."""

    user_id: int
    username: str
    real_name: str
    dept_code: str
    dept_name: str
    tier_level: WorkbenchTier
    available_tiers: tuple[WorkbenchTier, ...]
    roles: tuple[str, ...]
    managed_channels: tuple[str, ...]
    perm_codes: tuple[str, ...]
    can_view_cost: bool
    mask_cost_price: bool


def hash_password(plain_password: str) -> str:
    """Hash plaintext password using Argon2id (pwdlib recommended)."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str | None) -> bool:
    """Verify plaintext password against stored Argon2id hash (returns False if None/invalid)."""
    if not password_hash:
        return False
    try:
        return bool(_password_hasher.verify(plain_password, password_hash))
    except Exception:
        return False


def map_db_tier_level(db_tier: str) -> WorkbenchTier:
    """Map PostgreSQL sys_user.tier_level to Spec 02 API-001 short tier enum."""
    return DB_TIER_TO_API_TIER.get(db_tier.upper(), WorkbenchTier.EMP)


def resolve_perm_codes(roles: Sequence[str], dept_code: str) -> tuple[str, ...]:
    """Compute sorted union of frontend/backend perm_codes for a multi-role user."""
    perms: set[str] = set()
    for role_str in roles:
        try:
            role_enum = RoleCode(role_str)
        except ValueError:
            continue
        perms.update(ROLE_BASE_PERMISSIONS.get(role_enum, frozenset()))
        if role_enum is RoleCode.ROLE_DEPT_HEAD:
            perms.update(DEPT_HEAD_EXTRA_PERMISSIONS.get(dept_code, frozenset()))
    return tuple(sorted(perms))


def resolve_available_tiers(
    roles: Sequence[str],
    default_tier: WorkbenchTier,
) -> tuple[WorkbenchTier, ...]:
    """Compute ordered unique workbench tiers accessible to this user (REQ-001 Branch A)."""
    tier_order = (
        WorkbenchTier.GM,
        WorkbenchTier.MGMT,
        WorkbenchTier.EMP,
        WorkbenchTier.ADMIN,
    )
    tiers: set[WorkbenchTier] = {default_tier}
    for role_str in roles:
        try:
            role_enum = RoleCode(role_str)
        except ValueError:
            continue
        role_tier = ROLE_DEFAULT_TIER.get(role_enum)
        if role_tier is not None:
            tiers.add(role_tier)
    # GM can drill down into MGMT and EMP workbenches; MGMT can also inspect EMP views
    if WorkbenchTier.GM in tiers:
        tiers.update({WorkbenchTier.MGMT, WorkbenchTier.EMP})
    elif WorkbenchTier.MGMT in tiers:
        tiers.add(WorkbenchTier.EMP)
    return tuple(t for t in tier_order if t in tiers)


def build_user_context(user: SysUser) -> UserContext:
    """Construct immutable UserContext from a persisted SysUser ORM entity."""
    roles_tuple = tuple(str(r) for r in (user.role_codes_json or []))
    channels_tuple = tuple(str(c) for c in (user.managed_channels_json or []))
    api_tier = map_db_tier_level(user.tier_level)
    available_tiers = resolve_available_tiers(roles_tuple, api_tier)
    perm_codes = resolve_perm_codes(roles_tuple, user.dept_code)

    # Create temporary holder to evaluate RULE-036 can_view_cost cleanly
    class _ProbeCtx:
        roles = roles_tuple
        dept_code = user.dept_code

    cost_visible = can_view_cost(_ProbeCtx())
    return UserContext(
        user_id=user.id,
        username=user.username,
        real_name=user.real_name,
        dept_code=user.dept_code,
        dept_name=dept_code_to_name(user.dept_code),
        tier_level=api_tier,
        available_tiers=available_tiers,
        roles=roles_tuple,
        managed_channels=channels_tuple,
        perm_codes=perm_codes,
        can_view_cost=cost_visible,
        mask_cost_price=not cost_visible,
    )


def create_access_token(
    user_ctx: UserContext,
    *,
    settings: Settings | None = None,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """Sign an HS256 JWT access token carrying user identity & role claims."""
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    expire_delta = expires_delta or timedelta(minutes=cfg.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    expires_at = now + expire_delta
    payload: dict[str, Any] = {
        "sub": str(user_ctx.user_id),
        "username": user_ctx.username,
        "dept_code": user_ctx.dept_code,
        "roles": list(user_ctx.roles),
        "tier_level": user_ctx.tier_level.value,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": uuid.uuid4().hex,
    }
    token = jwt.encode(payload, cfg.JWT_SECRET_KEY, algorithm=cfg.JWT_ALGORITHM)
    return str(token), int(expire_delta.total_seconds())


def decode_access_token(
    token: str,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Decode and validate JWT signature & expiration; raises BizError(40101) on any failure."""
    cfg = settings or get_settings()
    try:
        decoded = jwt.decode(
            token,
            cfg.JWT_SECRET_KEY,
            algorithms=[cfg.JWT_ALGORITHM],
            options={"require": ["sub", "exp", "iat"]},
        )
    except InvalidTokenError as exc:
        raise BizError(
            ErrorCode.TOKEN_EXPIRED_OR_INVALID,
            "登录态无效或已过期，请重新登录",
        ) from exc
    if not isinstance(decoded, dict) or not str(decoded.get("sub", "")).isdigit():
        raise BizError(
            ErrorCode.TOKEN_EXPIRED_OR_INVALID,
            "令牌主体格式无效，请重新登录",
        )
    return decoded


def _extract_bearer_token(request: Request) -> str:
    auth_header = request.headers.get("Authorization", "").strip()
    if not auth_header:
        raise BizError(
            ErrorCode.TOKEN_EXPIRED_OR_INVALID,
            "缺少身份认证令牌，请先登录",
        )
    parts = auth_header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise BizError(
            ErrorCode.TOKEN_EXPIRED_OR_INVALID,
            "认证请求头格式非法，需使用 Bearer <token>",
        )
    return parts[1].strip()


async def record_security_audit(
    session: AsyncSession,
    *,
    action_code: str,
    entity_type: str,
    entity_id: str,
    user_ctx: UserContext,
    detail: dict[str, Any],
    client_ip: str = "",
) -> GovAuditLog:
    """Append an immutable security/RBAC audit record to `gov_audit_log` (TC-001 / REQ-001).

    Delegates row construction to `audit.write_audit_log(..., flush=False)` and commits
    explicitly so denied requests persist the audit trail in production while staying
    transparently inside outer savepoints in rolled-back pytest sessions.
    """
    audit_row = await write_audit_log(
        session,
        module_code="M00_SECURITY",
        action_code=action_code,
        entity_type=entity_type,
        entity_id=entity_id,
        before_snapshot={},
        after_snapshot=detail,
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=False,
    )
    await session.commit()
    return audit_row


async def get_current_user(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> UserContext:
    """FastAPI dependency: authenticate Bearer JWT, verify live active SysUser, bind context."""
    token = _extract_bearer_token(request)
    payload = decode_access_token(token)
    user_id = int(payload["sub"])

    user = (
        await session.execute(
            select(SysUser).where(
                SysUser.id == user_id,
                SysUser.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()

    if user is None or user.account_status != "ACTIVE":
        raise BizError(
            ErrorCode.TOKEN_EXPIRED_OR_INVALID,
            "账号不存在或已停用，请重新登录",
        )

    user_ctx = build_user_context(user)
    set_active_user_ctx(user_ctx)
    request.state.user_ctx = user_ctx
    return user_ctx


def require_roles(
    *allowed_roles: RoleCode | str,
) -> Callable[..., Coroutine[Any, Any, UserContext]]:
    """FastAPI dependency enforcing RBAC role membership; logs RBAC_FORBIDDEN & raises 40301."""
    allowed_set = {str(r.value if isinstance(r, RoleCode) else r) for r in allowed_roles}

    async def _dependency(
        request: Request,
        user_ctx: UserContext = Depends(get_current_user),
        session: AsyncSession = Depends(get_db_session),
    ) -> UserContext:
        if not (set(user_ctx.roles) & allowed_set):
            client_ip = request.client.host if request.client else ""
            await record_security_audit(
                session,
                action_code="RBAC_FORBIDDEN",
                entity_type="api_endpoint",
                entity_id=f"{request.method} {request.url.path}",
                user_ctx=user_ctx,
                detail={
                    "required_roles": sorted(allowed_set),
                    "actual_roles": list(user_ctx.roles),
                    "dept_code": user_ctx.dept_code,
                    "error_code": int(ErrorCode.RBAC_FORBIDDEN),
                },
                client_ip=client_ip,
            )
            raise BizError(
                ErrorCode.RBAC_FORBIDDEN,
                "当前岗位角色无权访问该接口",
            )
        return user_ctx

    return _dependency


def require_perms(
    *required_perms: str,
) -> Callable[..., Coroutine[Any, Any, UserContext]]:
    """FastAPI dependency enforcing fine-grained perm_codes; logs RBAC_FORBIDDEN & raises 40301."""
    required_set = set(required_perms)

    async def _dependency(
        request: Request,
        user_ctx: UserContext = Depends(get_current_user),
        session: AsyncSession = Depends(get_db_session),
    ) -> UserContext:
        if not required_set.issubset(set(user_ctx.perm_codes)):
            client_ip = request.client.host if request.client else ""
            await record_security_audit(
                session,
                action_code="RBAC_FORBIDDEN",
                entity_type="api_endpoint",
                entity_id=f"{request.method} {request.url.path}",
                user_ctx=user_ctx,
                detail={
                    "required_perms": sorted(required_set),
                    "actual_roles": list(user_ctx.roles),
                    "dept_code": user_ctx.dept_code,
                    "error_code": int(ErrorCode.RBAC_FORBIDDEN),
                },
                client_ip=client_ip,
            )
            raise BizError(
                ErrorCode.RBAC_FORBIDDEN,
                "缺少必要功能权限，操作已拦截",
            )
        return user_ctx

    return _dependency


def assert_gm_only(
    user_ctx: UserContext,
    *,
    message: str = "仅总经理(ROLE_GM)可执行该操作",
) -> None:
    """Enforce GM-only authority (e.g., locking ROI targets -> HTTP 403 / 40302)."""
    if RoleCode.ROLE_GM.value not in user_ctx.roles:
        raise BizError(ErrorCode.GM_ONLY_ROI_LOCK, message)


def assert_not_self_review(
    submitter_user_id: int,
    reviewer_ctx: UserContext,
    *,
    message: str = "职责分离限制：提交人本人禁止自审自关",
) -> None:
    """Enforce RULE-001 Separation of Duties (anti-self-review -> HTTP 403 / 40303)."""
    if submitter_user_id == reviewer_ctx.user_id:
        raise BizError(ErrorCode.SOD_SELF_REVIEW_FORBIDDEN, message)
