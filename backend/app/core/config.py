"""Application configuration and SW-001~007 feature switches."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_REPO_ROOT = _BACKEND_ROOT.parent
_ENV_FILES = (
    str(_REPO_ROOT / ".env"),
    str(_BACKEND_ROOT / ".env"),
    "../.env",
    ".env",
)

_CREDENTIAL_URL_RE = re.compile(r"(://[^:\s/@]+:)([^@\s/]+)(@)")


class Settings(BaseSettings):
    """Central settings loaded from environment variables and repo `.env`."""

    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application identity & timezone
    APP_ENV: str = "development"
    APP_NAME: str = "apparel-ai-cockpit-backend"
    APP_VERSION: str = "0.1.0"
    TZ: str = "Asia/Shanghai"

    # Auth / JWT
    JWT_SECRET_KEY: str = "replace_with_32_byte_random_secret_in_production"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 480
    # Dev-only passwordless preview auto-login (HARD-BLOCKED when APP_ENV == "production")
    DEV_AUTO_LOGIN_ENABLED: bool = False
    DEV_AUTO_LOGIN_DEFAULT_USER: str = "gm"

    # 1. PostgreSQL 16 (runtime MUST use DATABASE_APP_URL / app_rw_user)
    DATABASE_ADMIN_URL: str = (
        "postgresql+asyncpg://postgres:dev_admin_password@localhost:5432/apparel_cockpit"
    )
    DATABASE_APP_URL: str = (
        "postgresql+asyncpg://app_rw_user:app_dev_rw_password@localhost:5432/apparel_cockpit"
    )
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_ECHO: bool = False

    # 2. Redis & Celery
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/2"
    IDEMPOTENCY_TTL_SEC: int = 86_400
    IDEMPOTENCY_LOCK_TTL_SEC: int = 30
    IDEMPOTENCY_WAIT_TIMEOUT_SEC: float = 5.0

    # 3. Object Storage (MinIO / S3 dual-bucket isolation, REQ-021)
    # Default runtime client uses least-privilege app_s3_user (read-only on raw-vault, RW/D on biz-assets).
    S3_ENDPOINT_URL: str = "http://localhost:9000"
    S3_ACCESS_KEY: str = "app_s3_user"
    S3_SECRET_KEY: str = "app_s3_dev_password"
    # Dedicated write-once archiver credential for raw-vault (PutObject with IfNoneMatch="*", Delete denied).
    S3_RAW_WRITER_ACCESS_KEY: str = "raw_vault_writer"
    S3_RAW_WRITER_SECRET_KEY: str = "raw_vault_writer_dev_password"
    S3_BUCKET_RAW_VAULT: str = "raw-vault"
    S3_BUCKET_BIZ_ASSETS: str = "biz-assets"
    S3_REGION: str = "us-east-1"

    # 4. Feature switches & rollout toggles (Spec 07 Ch7 SW-001 ~ SW-007)
    INTERCEPT_OBSERVATION_ONLY: bool = False
    ALLOW_PLATFORM_WRITE_API: bool = False
    INVENTORY_CHANNEL_ALLOC_MODE: Literal["SHARED_POOL", "QUOTA_SPLIT", "SHARED_POOL_QUOTA"] = "QUOTA_SPLIT"
    ADAPTER_MODE_ERP: Literal["EXCEL_FALLBACK", "OPEN_API", "DUAL_CHANNEL"] = "EXCEL_FALLBACK"
    ADAPTER_MODE_WMS: Literal["EXCEL_FALLBACK", "OPEN_API", "DUAL_CHANNEL"] = "EXCEL_FALLBACK"
    ADAPTER_MODE_ECOM: Literal["EXCEL_FALLBACK", "OPEN_API", "DUAL_CHANNEL"] = "EXCEL_FALLBACK"

    # 5. AI pre-check timeout circuit breaker (REQ-005: >10s degrades to manual checklist)
    AI_ENGINE_TIMEOUT_SEC: float = 10.0
    LLM_API_BASE_URL: str = "https://api.example.com/v1"
    LLM_API_KEY: str = ""
    OCR_SERVICE_URL: str = ""
    ERP_OPEN_API_BASE_URL: str = ""
    ERP_OPEN_API_KEY: str = ""

    # 6. WeCom alert webhook
    WECOM_WEBHOOK_KEY: str = ""

    # HTTP / CORS / Probe tuning
    CORS_ALLOW_ORIGINS: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:5174",
            "http://127.0.0.1:5174",
        ]
    )
    HEALTH_PROBE_TIMEOUT_SEC: float = 4.0

    @model_validator(mode="after")
    def _validate_production_secrets(self) -> Settings:
        if self.APP_ENV.strip().lower() == "production":
            if (
                not self.JWT_SECRET_KEY
                or self.JWT_SECRET_KEY == "replace_with_32_byte_random_secret_in_production"
                or len(self.JWT_SECRET_KEY) < 32
            ):
                raise ValueError(
                    "JWT_SECRET_KEY must be set to a strong >=32-byte random secret in production"
                )
            if self.DATABASE_ADMIN_URL.strip() != "":
                raise ValueError(
                    "DATABASE_ADMIN_URL must be empty in production runtime (least-privilege app_rw_user only)"
                )
            if self.DEV_AUTO_LOGIN_ENABLED:
                raise ValueError(
                    "DEV_AUTO_LOGIN_ENABLED must be false in production runtime"
                )
        return self

    @property
    def hard_intercept_enabled(self) -> bool:
        """Inverse of INTERCEPT_OBSERVATION_ONLY (Spec 07 SW-002 / SW-007)."""
        return not self.INTERCEPT_OBSERVATION_ONLY

    def sanitize_text(self, text: str) -> str:
        """Redact passwords, secrets, and URL credentials from diagnostic/error messages."""
        sanitized = _CREDENTIAL_URL_RE.sub(r"\1***\3", text)
        for secret in (
            self.JWT_SECRET_KEY,
            self.S3_SECRET_KEY,
            self.S3_RAW_WRITER_SECRET_KEY,
            self.LLM_API_KEY,
            self.ERP_OPEN_API_KEY,
            self.WECOM_WEBHOOK_KEY,
        ):
            if secret and len(secret) >= 4:
                sanitized = sanitized.replace(secret, "***")
        return sanitized


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings singleton."""
    return Settings()
