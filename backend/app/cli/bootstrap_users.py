"""Official idempotent user bootstrap CLI (`P0-02` / `ACT-02`).

Usage:
    # Production initial GM + SysAdmin bootstrap (reads strong credentials strictly from env)
    BOOTSTRAP_ADMIN_USER=gm_admin \\
    BOOTSTRAP_ADMIN_PASSWORD='<strong-12+-char-password>' \\
    uv run python -m app.cli.bootstrap_users --mode prod-admin

    # Development/Test 13-role sandbox bootstrap (HARD-BLOCKED when APP_ENV == "production")
    uv run python -m app.cli.bootstrap_users --mode demo-sandbox

Security guarantees:
- Connects strictly via `DATABASE_APP_URL` (`app_rw_user`, zero physical `DELETE`).
- `--mode prod-admin` enforces password length >= 12 with upper, lower, digit, and symbol;
  contains zero hardcoded production passwords.
- `--mode demo-sandbox` refuses to execute when `APP_ENV == "production"`.
- Every bootstrap invocation writes an immutable `gov_audit_log` entry (never storing plaintext passwords).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import write_audit_log
from app.core.config import Settings, get_settings
from app.core.database import dispose_db_engine, get_session_factory
from app.core.security import RoleCode, hash_password
from app.models.governance import SysUser

ALL_CHANNELS: tuple[str, ...] = ("DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU")
DEFAULT_DEMO_PASSWORD = "Demo@2026"
MIN_PROD_PASSWORD_LENGTH = 12


@dataclass(frozen=True, slots=True)
class BootstrapAccountSpec:
    """Declarative specification for one RBAC bootstrap account."""

    username: str
    real_name: str
    dept_code: str
    tier_level: str
    roles: tuple[str, ...]
    managed_channels: tuple[str, ...] = ALL_CHANNELS


# Covers all 13 authoritative RBAC roles + all 5 department head seats (17 clean demo accounts)
DEMO_SANDBOX_ACCOUNTS: tuple[BootstrapAccountSpec, ...] = (
    BootstrapAccountSpec(
        "gm",
        "林总 · 总经理",
        "GM_OFFICE",
        "GM",
        (RoleCode.ROLE_GM.value,),
    ),
    BootstrapAccountSpec(
        "sys_admin",
        "陆工 · 系统管理员",
        "IT",
        "ADMIN",
        (RoleCode.ROLE_SYS_ADMIN.value,),
    ),
    BootstrapAccountSpec(
        "compliance",
        "沈专员 · 合规法务",
        "COMPLIANCE",
        "MANAGEMENT",
        (RoleCode.ROLE_COMPLIANCE.value,),
    ),
    BootstrapAccountSpec(
        "prod_head",
        "宋主管 · 商品主管",
        "PROD",
        "MANAGEMENT",
        (RoleCode.ROLE_DEPT_HEAD.value,),
    ),
    BootstrapAccountSpec(
        "ops_head",
        "陈主管 · 运营主管",
        "OPS",
        "MANAGEMENT",
        (RoleCode.ROLE_DEPT_HEAD.value,),
    ),
    BootstrapAccountSpec(
        "visual_head",
        "顾主管 · 视觉主管",
        "VISUAL",
        "MANAGEMENT",
        (RoleCode.ROLE_DEPT_HEAD.value,),
    ),
    BootstrapAccountSpec(
        "proc_head",
        "何主管 · 采购主管",
        "PROC",
        "MANAGEMENT",
        (RoleCode.ROLE_DEPT_HEAD.value,),
    ),
    BootstrapAccountSpec(
        "cs_head",
        "韩主管 · 客服主管",
        "CS",
        "MANAGEMENT",
        (RoleCode.ROLE_DEPT_HEAD.value,),
    ),
    BootstrapAccountSpec(
        "prod_spec",
        "周专员 · 商品专员",
        "PROD",
        "EMPLOYEE",
        (RoleCode.ROLE_PROD_SPEC.value,),
    ),
    BootstrapAccountSpec(
        "data_spec",
        "冯专员 · 数据专员",
        "PROD",
        "EMPLOYEE",
        (RoleCode.ROLE_DATA_SPEC.value,),
    ),
    BootstrapAccountSpec(
        "asset_spec",
        "唐专员 · 素材统筹专员",
        "VISUAL",
        "EMPLOYEE",
        (RoleCode.ROLE_ASSET_SPEC.value,),
    ),
    BootstrapAccountSpec(
        "designer",
        "许设计师 · 视觉设计师",
        "VISUAL",
        "EMPLOYEE",
        (RoleCode.ROLE_DESIGNER.value,),
    ),
    BootstrapAccountSpec(
        "listing_spec",
        "曹专员 · 渠道上架专员",
        "OPS",
        "EMPLOYEE",
        (RoleCode.ROLE_LISTING_SPEC.value,),
    ),
    BootstrapAccountSpec(
        "ops_channel",
        "孙专员 · 渠道运营专员",
        "OPS",
        "EMPLOYEE",
        (RoleCode.ROLE_OPS_CHANNEL.value,),
    ),
    BootstrapAccountSpec(
        "proc_spec",
        "吴专员 · 采购专员",
        "PROC",
        "EMPLOYEE",
        (RoleCode.ROLE_PROC_SPEC.value,),
    ),
    BootstrapAccountSpec(
        "cs_spec",
        "郑客服 · 一线客服",
        "CS",
        "EMPLOYEE",
        (RoleCode.ROLE_CS_SPEC.value,),
    ),
    BootstrapAccountSpec(
        "warehouse_qc",
        "赵仓管 · 后道仓管",
        "WAREHOUSE",
        "EMPLOYEE",
        (RoleCode.ROLE_WAREHOUSE_QC.value,),
    ),
)


def validate_prod_password_strength(password: str) -> None:
    """Enforce strong production admin password policy (>=12 chars + upper/lower/digit/symbol)."""
    if len(password) < MIN_PROD_PASSWORD_LENGTH:
        raise ValueError(
            f"BOOTSTRAP_ADMIN_PASSWORD 长度不得少于 {MIN_PROD_PASSWORD_LENGTH} 位"
        )
    has_upper = any(ch.isupper() for ch in password)
    has_lower = any(ch.islower() for ch in password)
    has_digit = any(ch.isdigit() for ch in password)
    has_symbol = any(not ch.isalnum() and not ch.isspace() for ch in password)
    if not (has_upper and has_lower and has_digit and has_symbol):
        raise ValueError(
            "BOOTSTRAP_ADMIN_PASSWORD 必须同时包含大写字母、小写字母、数字和特殊符号（禁止硬编码弱口令）"
        )


async def _upsert_user(
    session: AsyncSession,
    spec: BootstrapAccountSpec,
    *,
    password_hash: str,
    reset_existing_password: bool = False,
) -> tuple[SysUser, str]:
    """Idempotently create or activate one `SysUser` row (never deletes)."""
    existing = (
        await session.execute(select(SysUser).where(SysUser.username == spec.username))
    ).scalar_one_or_none()
    if existing is None:
        user = SysUser(
            username=spec.username,
            real_name=spec.real_name,
            password_hash=password_hash,
            dept_code=spec.dept_code,
            tier_level=spec.tier_level,
            role_codes_json=list(spec.roles),
            managed_channels_json=list(spec.managed_channels),
            account_status="ACTIVE",
            is_deleted=False,
            created_by=0,
            updated_by=0,
        )
        session.add(user)
        await session.flush()
        return user, "created"

    changed = False
    if existing.account_status != "ACTIVE":
        existing.account_status = "ACTIVE"
        changed = True
    if existing.is_deleted:
        existing.is_deleted = False
        changed = True
    if reset_existing_password or not existing.password_hash:
        existing.password_hash = password_hash
        changed = True
    if existing.role_codes_json != list(spec.roles):
        existing.role_codes_json = list(spec.roles)
        changed = True
    if existing.dept_code != spec.dept_code:
        existing.dept_code = spec.dept_code
        changed = True
    if existing.tier_level != spec.tier_level:
        existing.tier_level = spec.tier_level
        changed = True
    if existing.real_name != spec.real_name:
        existing.real_name = spec.real_name
        changed = True
    if changed:
        existing.version += 1
        existing.updated_by = 0
        await session.flush()
        return existing, "updated"
    return existing, "unchanged"


async def bootstrap_prod_admin(
    session: AsyncSession,
    *,
    username: str | None = None,
    password: str | None = None,
    real_name: str | None = None,
    commit: bool = True,
) -> dict[str, Any]:
    """Idempotently create/activate the initial production GM + SysAdmin account + audit log."""
    eff_user = (username if username is not None else os.environ.get("BOOTSTRAP_ADMIN_USER", "")).strip()
    eff_pass = password if password is not None else os.environ.get("BOOTSTRAP_ADMIN_PASSWORD", "")
    eff_name = (
        real_name
        if real_name is not None
        else os.environ.get("BOOTSTRAP_ADMIN_NAME", "系统初始总经理")
    ).strip() or "系统初始总经理"

    if len(eff_user) < 2 or len(eff_user) > 64:
        raise ValueError("必须通过环境变量 BOOTSTRAP_ADMIN_USER 提供合法管理员账号名（2~64字符）")
    if not eff_pass:
        raise ValueError("必须通过环境变量 BOOTSTRAP_ADMIN_PASSWORD 提供强密码（禁止默认空密码）")
    validate_prod_password_strength(eff_pass)

    spec = BootstrapAccountSpec(
        username=eff_user,
        real_name=eff_name,
        dept_code="GM_OFFICE",
        tier_level="GM",
        roles=(RoleCode.ROLE_GM.value, RoleCode.ROLE_SYS_ADMIN.value),
        managed_channels=ALL_CHANNELS,
    )
    user, action_state = await _upsert_user(
        session,
        spec,
        password_hash=hash_password(eff_pass),
        reset_existing_password=True,
    )
    audit_row = await write_audit_log(
        session,
        module_code="M00_SECURITY",
        action_code="BOOTSTRAP_PROD_ADMIN",
        entity_type="sys_user",
        entity_id=user.username,
        before_snapshot={},
        after_snapshot={
            "user_id": user.id,
            "username": user.username,
            "real_name": user.real_name,
            "dept_code": user.dept_code,
            "tier_level": user.tier_level,
            "roles": list(user.role_codes_json),
            "account_status": user.account_status,
            "result": action_state,
        },
        operator_id=0,
        operator_name_role="CLI(bootstrap_users:prod-admin)",
        flush=True,
    )
    if commit:
        await session.commit()

    return {
        "mode": "prod-admin",
        "result": action_state,
        "user_id": user.id,
        "username": user.username,
        "roles": list(user.role_codes_json),
        "audit_log_id": audit_row.id,
    }


async def bootstrap_demo_sandbox(
    session: AsyncSession,
    *,
    settings: Settings | None = None,
    password: str | None = None,
    commit: bool = True,
) -> dict[str, Any]:
    """Idempotently seed all 13 RBAC role sandbox accounts (STRICTLY blocked in production)."""
    cfg = settings or get_settings()
    if cfg.APP_ENV.strip().lower() == "production":
        raise RuntimeError(
            "安全红线拦截：APP_ENV=production 严禁执行 --mode demo-sandbox 演示账号初始化！"
        )

    eff_pass = password or os.environ.get("DEMO_SANDBOX_PASSWORD") or DEFAULT_DEMO_PASSWORD
    pw_hash = hash_password(eff_pass)

    created: list[str] = []
    updated: list[str] = []
    unchanged: list[str] = []
    for spec in DEMO_SANDBOX_ACCOUNTS:
        _user, state = await _upsert_user(
            session,
            spec,
            password_hash=pw_hash,
            reset_existing_password=False,
        )
        if state == "created":
            created.append(spec.username)
        elif state == "updated":
            updated.append(spec.username)
        else:
            unchanged.append(spec.username)

    audit_row = await write_audit_log(
        session,
        module_code="M00_SECURITY",
        action_code="BOOTSTRAP_DEMO_SANDBOX",
        entity_type="sys_user",
        entity_id="DEMO_SANDBOX_13_ROLES",
        before_snapshot={},
        after_snapshot={
            "app_env": cfg.APP_ENV,
            "total_accounts": len(DEMO_SANDBOX_ACCOUNTS),
            "created": created,
            "updated": updated,
            "unchanged_count": len(unchanged),
        },
        operator_id=0,
        operator_name_role="CLI(bootstrap_users:demo-sandbox)",
        flush=True,
    )
    if commit:
        await session.commit()

    return {
        "mode": "demo-sandbox",
        "total_accounts": len(DEMO_SANDBOX_ACCOUNTS),
        "created": created,
        "updated": updated,
        "unchanged": unchanged,
        "audit_log_id": audit_row.id,
    }


async def _run_cli(mode: str) -> dict[str, Any]:
    factory = get_session_factory()
    try:
        async with factory() as session:
            if mode == "prod-admin":
                return await bootstrap_prod_admin(session, commit=True)
            if mode == "demo-sandbox":
                return await bootstrap_demo_sandbox(session, commit=True)
            raise ValueError(f"Unsupported bootstrap mode: {mode}")
    finally:
        await dispose_db_engine()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli.bootstrap_users",
        description="Idempotent user bootstrap CLI for Apparel AI Cockpit.",
    )
    parser.add_argument(
        "--mode",
        required=True,
        choices=("prod-admin", "demo-sandbox"),
        help="prod-admin: env-injected initial GM+SysAdmin; demo-sandbox: non-prod 13-role sandbox.",
    )
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(_run_cli(args.mode))
    except Exception as exc:
        print(f"[bootstrap_users] ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"[bootstrap_users] SUCCESS: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
