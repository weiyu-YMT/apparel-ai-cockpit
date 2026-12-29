"""Pydantic v2 request and response schemas for authentication and API-001 (/api/v1/auth/me)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.core.security import WorkbenchTier


class LoginRequest(BaseModel):
    """Credentials payload for POST /api/v1/auth/login."""

    username: str = Field(..., min_length=1, max_length=64, description="登录账号")
    password: str = Field(..., min_length=1, max_length=128, description="登录密码")


class AuthMeData(BaseModel):
    """Spec 02 API-001 response payload (GET /api/v1/auth/me)."""

    user_id: int = Field(..., description="用户主键ID")
    username: str = Field(..., description="登录账号")
    name: str = Field(..., description="员工真实姓名")
    dept_code: str = Field(..., description="行政归属部门编码")
    dept_name: str = Field(..., description="行政归属部门中文名")
    tier_level: WorkbenchTier = Field(..., description="默认工作台层级 (EMP/MGMT/GM/ADMIN)")
    available_tiers: list[WorkbenchTier] = Field(
        default_factory=list, description="允许切换的工作台层级列表"
    )
    roles: list[str] = Field(default_factory=list, description="绑定的RBAC岗位角色编码列表")
    managed_channels: list[str] = Field(
        default_factory=list, description="负责电商渠道列表 (行级DataScope)"
    )
    perm_codes: list[str] = Field(
        default_factory=list, description="前端按钮与路由权限码列表 (v-perm)"
    )
    mask_cost_price: bool = Field(
        ..., description="是否隐藏采购成本与供应商条款字段 (RULE-036)"
    )


class LoginResponseData(BaseModel):
    """Token issuance payload returned by POST /api/v1/auth/login."""

    access_token: str = Field(..., description="JWT Bearer 访问令牌")
    token_type: str = Field(default="bearer", description="令牌类型")
    expires_in: int = Field(..., description="有效期(秒)")
    user: AuthMeData = Field(..., description="当前登录用户权限与工作台上下文")


class DevAutoLoginRequest(BaseModel):
    """Optional role-selection body for dev-only POST /api/v1/auth/dev-auto-login."""

    username: str | None = Field(
        default=None,
        max_length=64,
        description="可选：指定免密登录的演示账号名（省略时默认 DEV_AUTO_LOGIN_DEFAULT_USER）",
    )


class DevAccountSummary(BaseModel):
    """Lightweight non-sensitive sandbox account item returned by GET /api/v1/auth/dev-accounts."""

    username: str = Field(..., description="登录账号")
    real_name: str = Field(..., description="员工显示名称")
    dept_code: str = Field(..., description="行政部门编码")
    role_codes: list[str] = Field(default_factory=list, description="绑定的RBAC角色编码")
