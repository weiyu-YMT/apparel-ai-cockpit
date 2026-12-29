"""DEV-003 Auth, JWT, 13-role RBAC, API-001 (/api/v1/auth/me), and SoD guard tests."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import create_app_engine, get_db_session
from app.core.exceptions import BizError
from app.core.security import (
    RoleCode,
    UserContext,
    WorkbenchTier,
    assert_gm_only,
    assert_not_self_review,
    build_user_context,
    create_access_token,
    hash_password,
    require_perms,
    require_roles,
    verify_password,
)
from app.main import create_app
from app.models.governance import GovAuditLog, SysUser


@pytest.fixture
async def rolled_back_session() -> AsyncIterator[AsyncSession]:
    """Isolated app_rw_user AsyncSession wrapped in an outer rolled-back transaction."""
    engine = create_app_engine(get_settings())
    try:
        async with engine.connect() as conn:
            tx = await conn.begin()
            try:
                async with AsyncSession(
                    bind=conn,
                    join_transaction_mode="create_savepoint",
                    expire_on_commit=False,
                ) as session:
                    yield session
            finally:
                if tx.is_active:
                    await tx.rollback()
    finally:
        await engine.dispose()


async def _create_test_user(
    session: AsyncSession,
    *,
    role_codes: list[str],
    dept_code: str,
    db_tier: str = "EMPLOYEE",
    password: str | None = "Apparel#2026!",
    managed_channels: list[str] | None = None,
    account_status: str = "ACTIVE",
    real_name: str = "测试用户",
) -> SysUser:
    user = SysUser(
        username=f"u_{uuid.uuid4().hex[:10]}",
        real_name=real_name,
        password_hash=hash_password(password) if password is not None else None,
        dept_code=dept_code,
        tier_level=db_tier,
        role_codes_json=role_codes,
        managed_channels_json=managed_channels or [],
        account_status=account_status,
    )
    session.add(user)
    await session.flush()
    return user


# Complete 13-role + dept-head cost-split matrix (17 scenarios covering all 13 RoleCodes)
THIRTEEN_ROLE_MATRIX: list[tuple[str, str, str, WorkbenchTier, bool, str]] = [
    (RoleCode.ROLE_PROD_SPEC.value, "PROD", "EMPLOYEE", WorkbenchTier.EMP, True, "product:spu:write"),
    (RoleCode.ROLE_DATA_SPEC.value, "OPS", "EMPLOYEE", WorkbenchTier.EMP, True, "ops:inventory:recalc"),
    (RoleCode.ROLE_ASSET_SPEC.value, "VISUAL", "EMPLOYEE", WorkbenchTier.EMP, True, "visual:package:write"),
    (RoleCode.ROLE_DESIGNER.value, "VISUAL", "EMPLOYEE", WorkbenchTier.EMP, True, "visual:white_bg:run"),
    (RoleCode.ROLE_LISTING_SPEC.value, "VISUAL", "EMPLOYEE", WorkbenchTier.EMP, True, "ops:listing:publish"),
    (RoleCode.ROLE_OPS_CHANNEL.value, "OPS", "EMPLOYEE", WorkbenchTier.EMP, True, "ops:listing:draft"),
    (RoleCode.ROLE_PROC_SPEC.value, "PROC", "EMPLOYEE", WorkbenchTier.EMP, False, "proc:cost:view"),
    (RoleCode.ROLE_WAREHOUSE_QC.value, "WAREHOUSE", "EMPLOYEE", WorkbenchTier.EMP, True, "cs:qc_defect:warehouse_sign"),
    (RoleCode.ROLE_CS_SPEC.value, "CS", "EMPLOYEE", WorkbenchTier.EMP, True, "cs:assistant:use"),
    (RoleCode.ROLE_DEPT_HEAD.value, "PROD", "MANAGEMENT", WorkbenchTier.MGMT, False, "supplier:incident:dept_approve"),
    (RoleCode.ROLE_DEPT_HEAD.value, "PROC", "MANAGEMENT", WorkbenchTier.MGMT, False, "proc:po:dept_approve"),
    (RoleCode.ROLE_DEPT_HEAD.value, "VISUAL", "MANAGEMENT", WorkbenchTier.MGMT, True, "cockpit:overview:read"),
    (RoleCode.ROLE_DEPT_HEAD.value, "OPS", "MANAGEMENT", WorkbenchTier.MGMT, True, "ops:price:approve"),
    (RoleCode.ROLE_DEPT_HEAD.value, "CS", "MANAGEMENT", WorkbenchTier.MGMT, True, "cs:script:approve"),
    (
        RoleCode.ROLE_COMPLIANCE.value,
        "COMPLIANCE",
        "MANAGEMENT",
        WorkbenchTier.MGMT,
        True,
        "cockpit:alerts:compliance_review",
    ),
    (RoleCode.ROLE_GM.value, "GM_OFFICE", "GM", WorkbenchTier.GM, False, "reports:ad_roi:lock_target"),
    (RoleCode.ROLE_SYS_ADMIN.value, "IT", "ADMIN", WorkbenchTier.ADMIN, True, "sys:user:manage"),
]


@pytest.mark.unit
def test_role_enum_has_exact_13_roles_and_password_hasher_works() -> None:
    """Verify exact 13 Spec 01 RoleCodes and Argon2id hashing roundtrip."""
    assert len(RoleCode) == 13
    digest = hash_password("Secret#2026")
    assert digest.startswith("$argon2")
    assert verify_password("Secret#2026", digest) is True
    assert verify_password("Wrong#2026", digest) is False
    assert verify_password("Secret#2026", None) is False


@pytest.mark.unit
def test_production_config_rejects_default_placeholder_jwt_secret() -> None:
    """Production APP_ENV refuses default/short JWT_SECRET_KEY or non-empty DATABASE_ADMIN_URL."""
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(
            APP_ENV="production",
            JWT_SECRET_KEY="replace_with_32_byte_random_secret_in_production",
            DATABASE_ADMIN_URL="",
        )
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(APP_ENV="production", JWT_SECRET_KEY="too_short", DATABASE_ADMIN_URL="")
    with pytest.raises(ValueError, match="DATABASE_ADMIN_URL"):
        Settings(
            APP_ENV="production",
            JWT_SECRET_KEY="a" * 40,
            DATABASE_ADMIN_URL="postgresql+asyncpg://postgres:secret@localhost:5432/apparel_cockpit",
        )

    ok_prod = Settings(
        APP_ENV="production",
        JWT_SECRET_KEY="a" * 40,
        DATABASE_ADMIN_URL="",
    )
    assert ok_prod.JWT_ALGORITHM == "HS256"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("role_code", "dept_code", "db_tier", "expected_tier", "expected_mask_cost", "expected_perm"),
    THIRTEEN_ROLE_MATRIX,
)
async def test_api_001_login_and_auth_me_across_all_13_roles(
    rolled_back_session: AsyncSession,
    role_code: str,
    dept_code: str,
    db_tier: str,
    expected_tier: WorkbenchTier,
    expected_mask_cost: bool,
    expected_perm: str,
) -> None:
    """Every one of the 13 roles logs in via Argon2id JWT and resolves exact API-001 context."""
    user = await _create_test_user(
        rolled_back_session,
        role_codes=[role_code],
        dept_code=dept_code,
        db_tier=db_tier,
        managed_channels=["TMALL", "DOUYIN"] if role_code == RoleCode.ROLE_OPS_CHANNEL.value else [],
        real_name=f"测试-{role_code}",
    )

    test_app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield rolled_back_session

    test_app.dependency_overrides[get_db_session] = _override_db
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"username": user.username, "password": "Apparel#2026!"},
        )
        assert login_resp.status_code == 200, login_resp.text
        login_body = login_resp.json()
        assert login_body["code"] == 0
        token = login_body["data"]["access_token"]
        assert login_body["data"]["token_type"] == "bearer"
        assert login_body["data"]["expires_in"] > 0

        me_resp = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert me_resp.status_code == 200, me_resp.text
        me_body = me_resp.json()
        assert me_body["code"] == 0
        assert me_body["trace_id"].startswith("req-")
        data = me_body["data"]
        assert data["user_id"] == user.id
        assert data["username"] == user.username
        assert data["name"] == user.real_name
        assert data["dept_code"] == dept_code
        assert data["tier_level"] == expected_tier.value
        assert expected_tier.value in data["available_tiers"]
        assert data["roles"] == [role_code]
        assert expected_perm in data["perm_codes"]
        assert data["mask_cost_price"] is expected_mask_cost


@pytest.mark.integration
async def test_auth_40101_error_boundaries(rolled_back_session: AsyncSession) -> None:
    """Missing, malformed, expired, wrong-password, SSO-null-password, and disabled users -> 401/40101."""
    active_user = await _create_test_user(
        rolled_back_session,
        role_codes=[RoleCode.ROLE_DESIGNER.value],
        dept_code="VISUAL",
    )
    sso_only_user = await _create_test_user(
        rolled_back_session,
        role_codes=[RoleCode.ROLE_DESIGNER.value],
        dept_code="VISUAL",
        password=None,
    )
    disabled_user = await _create_test_user(
        rolled_back_session,
        role_codes=[RoleCode.ROLE_DESIGNER.value],
        dept_code="VISUAL",
        account_status="DISABLED",
    )

    test_app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield rolled_back_session

    test_app.dependency_overrides[get_db_session] = _override_db
    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Missing Authorization header
        r1 = await client.get("/api/v1/auth/me")
        assert r1.status_code == 401
        assert r1.json()["code"] == 40101

        # 2. Malformed / tampered JWT
        r2 = await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer invalid.jwt.token"})
        assert r2.status_code == 401
        assert r2.json()["code"] == 40101

        # 3. Expired JWT
        expired_token, _ = create_access_token(
            build_user_context(active_user),
            expires_delta=timedelta(seconds=-10),
        )
        r3 = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
        assert r3.status_code == 401
        assert r3.json()["code"] == 40101

        # 4. Valid JWT for a user later DISABLED in DB -> immediately rejected 40101
        disabled_token, _ = create_access_token(build_user_context(disabled_user))
        r4 = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {disabled_token}"})
        assert r4.status_code == 401
        assert r4.json()["code"] == 40101

        # 5. Wrong password / unknown user / SSO-only null password / disabled login -> 40101
        for uname, pwd in (
            (active_user.username, "wrong_pwd"),
            ("no_such_user_xyz", "Apparel#2026!"),
            (sso_only_user.username, "Apparel#2026!"),
            (disabled_user.username, "Apparel#2026!"),
        ):
            rl = await client.post("/api/v1/auth/login", json={"username": uname, "password": pwd})
            assert rl.status_code == 401
            assert rl.json()["code"] == 40101


@pytest.mark.integration
async def test_rbac_40301_writes_gov_audit_log_and_sod_guards_40302_40303(
    rolled_back_session: AsyncSession,
) -> None:
    """TC-001 & TC-004: unauthorized role returns 40301 + gov_audit_log; GM-only 40302; SoD 40303."""
    designer = await _create_test_user(
        rolled_back_session,
        role_codes=[RoleCode.ROLE_DESIGNER.value],
        dept_code="VISUAL",
        real_name="李四",
    )
    gm = await _create_test_user(
        rolled_back_session,
        role_codes=[RoleCode.ROLE_GM.value],
        dept_code="GM_OFFICE",
        db_tier="GM",
        real_name="王总",
    )

    test_app = create_app()

    @test_app.get("/api/v1/_test/gm-only")
    async def gm_only_route(
        user_ctx: UserContext = Depends(require_roles(RoleCode.ROLE_GM)),
    ) -> dict[str, int]:
        return {"user_id": user_ctx.user_id}

    @test_app.get("/api/v1/_test/perm-proc")
    async def perm_proc_route(
        user_ctx: UserContext = Depends(require_perms("proc:po:write")),
    ) -> dict[str, int]:
        return {"user_id": user_ctx.user_id}

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield rolled_back_session

    test_app.dependency_overrides[get_db_session] = _override_db
    designer_token, _ = create_access_token(build_user_context(designer))
    gm_token, _ = create_access_token(build_user_context(gm))

    transport = ASGITransport(app=test_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Designer hits GM-only route -> HTTP 403 / 40301 + RBAC_FORBIDDEN in gov_audit_log
        trace_id = f"req-tc001{uuid.uuid4().hex[:7]}"
        resp = await client.get(
            "/api/v1/_test/gm-only",
            headers={"Authorization": f"Bearer {designer_token}", "X-Request-Id": trace_id},
        )
        assert resp.status_code == 403
        assert resp.json()["code"] == 40301
        assert resp.json()["trace_id"] == trace_id

        audit_row = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(GovAuditLog.trace_id == trace_id)
            )
        ).scalar_one()
        assert audit_row.action_code == "RBAC_FORBIDDEN"
        assert audit_row.module_code == "M00_SECURITY"
        assert audit_row.operator_id == designer.id
        assert audit_row.entity_id == "GET /api/v1/_test/gm-only"

        # Designer hits perm-gated procurement route -> 403 / 40301
        resp_perm = await client.get(
            "/api/v1/_test/perm-proc",
            headers={"Authorization": f"Bearer {designer_token}"},
        )
        assert resp_perm.status_code == 403
        assert resp_perm.json()["code"] == 40301

        # GM passes GM-only route -> 200
        resp_gm = await client.get(
            "/api/v1/_test/gm-only",
            headers={"Authorization": f"Bearer {gm_token}"},
        )
        assert resp_gm.status_code == 200

    # Unit/domain assertions for 40302 (GM-only ROI lock) and 40303 (SoD anti-self-review)
    designer_ctx = build_user_context(designer)
    gm_ctx = build_user_context(gm)

    with pytest.raises(BizError) as gm_exc:
        assert_gm_only(designer_ctx)
    assert gm_exc.value.http_status == 403
    assert gm_exc.value.code == 40302
    assert_gm_only(gm_ctx)  # succeeds

    with pytest.raises(BizError) as sod_exc:
        assert_not_self_review(designer.id, designer_ctx)
    assert sod_exc.value.http_status == 403
    assert sod_exc.value.code == 40303
    assert_not_self_review(designer.id, gm_ctx)  # different reviewer succeeds


@pytest.mark.unit
def test_production_config_rejects_dev_auto_login_enabled() -> None:
    """APP_ENV=production MUST hard-reject DEV_AUTO_LOGIN_ENABLED=True at startup."""
    with pytest.raises(ValueError, match="DEV_AUTO_LOGIN_ENABLED"):
        Settings(
            APP_ENV="production",
            JWT_SECRET_KEY="a" * 40,
            DATABASE_ADMIN_URL="",
            DEV_AUTO_LOGIN_ENABLED=True,
        )


@pytest.mark.integration
async def test_dev_auto_login_strictly_gated_and_mints_real_jwt_with_audit_and_rule036(
    rolled_back_session: AsyncSession,
) -> None:
    """Verify 40301 when disabled, real HS256 JWT + gov_audit_log + RULE-036 + RBAC when enabled."""
    suf = uuid.uuid4().hex[:6]
    gm_uname = f"dev_gm_{suf}"
    des_uname = f"dev_des_{suf}"
    gm_user = SysUser(
        username=gm_uname,
        real_name="免密测试林总",
        password_hash=hash_password("Demo@2026"),
        dept_code="GM_OFFICE",
        tier_level="GM",
        role_codes_json=[RoleCode.ROLE_GM.value],
        managed_channels_json=["DOUYIN", "TMALL"],
        account_status="ACTIVE",
    )
    des_user = SysUser(
        username=des_uname,
        real_name="免密测试许设计师",
        password_hash=hash_password("Demo@2026"),
        dept_code="VISUAL",
        tier_level="EMPLOYEE",
        role_codes_json=[RoleCode.ROLE_DESIGNER.value],
        managed_channels_json=[],
        account_status="ACTIVE",
    )
    rolled_back_session.add_all([gm_user, des_user])
    await rolled_back_session.flush()

    # 1. Disabled (default) -> BOTH endpoints hard-rejected with 403 / 40301
    disabled_app = create_app()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield rolled_back_session

    disabled_settings = Settings(APP_ENV="development", DEV_AUTO_LOGIN_ENABLED=False)
    disabled_app.dependency_overrides[get_db_session] = _override_db
    disabled_app.dependency_overrides[get_settings] = lambda: disabled_settings

    async with AsyncClient(
        transport=ASGITransport(app=disabled_app, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as client:
        r_off_login = await client.post("/api/v1/auth/dev-auto-login", json={})
        assert r_off_login.status_code == 403
        assert r_off_login.json()["code"] == 40301

        r_off_list = await client.get("/api/v1/auth/dev-accounts")
        assert r_off_list.status_code == 403
        assert r_off_list.json()["code"] == 40301

    # 2. Enabled in development -> mints real HS256 JWT, audits DEV_AUTO_LOGIN, preserves RBAC & RULE-036
    enabled_app = create_app()
    enabled_settings = Settings(
        APP_ENV="development",
        DEV_AUTO_LOGIN_ENABLED=True,
        DEV_AUTO_LOGIN_DEFAULT_USER=gm_uname,
    )
    enabled_app.dependency_overrides[get_db_session] = _override_db
    enabled_app.dependency_overrides[get_settings] = lambda: enabled_settings

    async with AsyncClient(
        transport=ASGITransport(app=enabled_app, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as client:
        # 2a. GET /api/v1/auth/dev-accounts returns safe summary (ZERO password_hash or cost fields)
        r_accts = await client.get("/api/v1/auth/dev-accounts")
        assert r_accts.status_code == 200, r_accts.text
        assert "password_hash" not in r_accts.text
        accts = r_accts.json()["data"]
        acct_by_name = {a["username"]: a for a in accts}
        assert gm_uname in acct_by_name
        assert des_uname in acct_by_name
        assert acct_by_name[des_uname]["role_codes"] == [RoleCode.ROLE_DESIGNER.value]

        # 2b. POST /api/v1/auth/dev-auto-login with empty body defaults to configured GM + writes audit log
        trace_id = f"req-devauto{uuid.uuid4().hex[:6]}"
        r_gm = await client.post(
            "/api/v1/auth/dev-auto-login",
            headers={"X-Request-Id": trace_id},
        )
        assert r_gm.status_code == 200, r_gm.text
        gm_body = r_gm.json()["data"]
        assert gm_body["user"]["username"] == gm_uname
        assert gm_body["user"]["mask_cost_price"] is False
        assert "ROLE_GM" in gm_body["user"]["roles"]
        gm_jwt = gm_body["access_token"]

        # Minted token passes real /api/v1/auth/me
        r_me = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {gm_jwt}"},
        )
        assert r_me.status_code == 200
        assert r_me.json()["data"]["username"] == gm_uname

        audit_row = (
            await rolled_back_session.execute(
                select(GovAuditLog).where(
                    GovAuditLog.trace_id == trace_id,
                    GovAuditLog.action_code == "DEV_AUTO_LOGIN",
                )
            )
        ).scalar_one()
        assert audit_row.entity_id == gm_uname
        assert audit_row.operator_id == gm_user.id

        # 2c. Switch to designer -> real JWT with mask_cost_price=True & RBAC enforced on GM cockpit
        r_des = await client.post(
            "/api/v1/auth/dev-auto-login",
            json={"username": des_uname},
        )
        assert r_des.status_code == 200, r_des.text
        des_body = r_des.json()["data"]
        assert des_body["user"]["username"] == des_uname
        assert des_body["user"]["mask_cost_price"] is True
        des_jwt = des_body["access_token"]

        r_cockpit_deny = await client.get(
            "/api/v1/cockpit/dept-overview",
            headers={"Authorization": f"Bearer {des_jwt}"},
        )
        assert r_cockpit_deny.status_code == 403
        assert r_cockpit_deny.json()["code"] == 40301

        # 2d. Unknown explicit username -> 404
        r_missing = await client.post(
            "/api/v1/auth/dev-auto-login",
            json={"username": f"nonexistent_{suf}"},
        )
        assert r_missing.status_code == 404
