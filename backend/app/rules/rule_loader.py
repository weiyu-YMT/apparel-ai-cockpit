"""Rule dictionary loader with Redis Hash `cfg:rules:all_active` caching (Spec 07 Ch6.2)."""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BizError, ErrorCode
from app.core.redis_client import RedisKeys, get_redis
from app.models.governance import CfgCheckRuleDict

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RuleConfig:
    """Immutable snapshot of an active row in `cfg_check_rule_dict`."""

    rule_code: str
    orig_seq_label: str
    item_tier: str
    dept_name: str
    group_name: str
    item_title: str
    pass_standard: str
    error_condition: str
    severity_level: str
    resp_role_label: str
    notify_target_label: str
    default_action_desc: str
    threshold_params: dict[str, Any]
    sla_hours: int
    is_enabled: bool = True

    def to_cache_dict(self) -> dict[str, Any]:
        return {
            "rule_code": self.rule_code,
            "orig_seq_label": self.orig_seq_label,
            "item_tier": self.item_tier,
            "dept_name": self.dept_name,
            "group_name": self.group_name,
            "item_title": self.item_title,
            "pass_standard": self.pass_standard,
            "error_condition": self.error_condition,
            "severity_level": self.severity_level,
            "resp_role_label": self.resp_role_label,
            "notify_target_label": self.notify_target_label,
            "default_action_desc": self.default_action_desc,
            "threshold_params": self.threshold_params,
            "sla_hours": self.sla_hours,
            "is_enabled": self.is_enabled,
        }

    @classmethod
    def from_cache_dict(cls, raw: dict[str, Any]) -> RuleConfig:
        params = raw.get("threshold_params")
        return cls(
            rule_code=str(raw["rule_code"]),
            orig_seq_label=str(raw.get("orig_seq_label", "")),
            item_tier=str(raw["item_tier"]),
            dept_name=str(raw["dept_name"]),
            group_name=str(raw.get("group_name", "")),
            item_title=str(raw["item_title"]),
            pass_standard=str(raw.get("pass_standard", "")),
            error_condition=str(raw.get("error_condition", "")),
            severity_level=str(raw["severity_level"]),
            resp_role_label=str(raw.get("resp_role_label", "")),
            notify_target_label=str(raw.get("notify_target_label", "")),
            default_action_desc=str(raw.get("default_action_desc", "")),
            threshold_params=dict(params) if isinstance(params, dict) else {},
            sla_hours=int(raw.get("sla_hours", 24)),
            is_enabled=bool(raw.get("is_enabled", True)),
        )

    @classmethod
    def from_orm_model(cls, row: CfgCheckRuleDict) -> RuleConfig:
        params = row.threshold_params_json
        return cls(
            rule_code=row.rule_code,
            orig_seq_label=row.orig_seq_label,
            item_tier=row.item_tier,
            dept_name=row.dept_name,
            group_name=row.group_name,
            item_title=row.item_title,
            pass_standard=row.pass_standard,
            error_condition=row.error_condition,
            severity_level=row.severity_level,
            resp_role_label=row.resp_role_label,
            notify_target_label=row.notify_target_label,
            default_action_desc=row.default_action_desc,
            threshold_params=dict(params) if isinstance(params, dict) else {},
            sla_hours=int(row.sla_hours),
            is_enabled=bool(row.is_enabled),
        )

    def get_param(self, key: str, default: Any = None) -> Any:
        return self.threshold_params.get(key, default)

    def get_decimal(self, key: str, default: Decimal) -> Decimal:
        val = self.threshold_params.get(key)
        if val is None:
            return default
        try:
            return Decimal(str(val))
        except (InvalidOperation, ValueError, TypeError):
            return default

    def get_int(self, key: str, default: int) -> int:
        val = self.threshold_params.get(key)
        if val is None:
            return default
        try:
            return int(val)
        except (ValueError, TypeError):
            return default

    def get_bool(self, key: str, default: bool) -> bool:
        val = self.threshold_params.get(key)
        if val is None:
            return default
        if isinstance(val, bool):
            return val
        if isinstance(val, str):
            lowered = val.strip().lower()
            if lowered in ("true", "1", "yes"):
                return True
            if lowered in ("false", "0", "no"):
                return False
        return bool(val)


class RuleLoader:
    """Reads 60-item & 30-check rules from `cfg_check_rule_dict` with Redis Hash caching."""

    CACHE_KEY = RedisKeys.RULES_ALL_ACTIVE
    CACHE_TTL_SEC = RedisKeys.RULES_CACHE_TTL_SEC

    @classmethod
    def _resolve_redis(cls, redis_client: Redis | None) -> Redis:
        return redis_client if redis_client is not None else get_redis()

    @classmethod
    async def load_all_active(
        cls,
        session: AsyncSession,
        *,
        redis_client: Redis | None = None,
        bypass_cache: bool = False,
    ) -> dict[str, RuleConfig]:
        """Return all active rules keyed by `rule_code`; falls back to PG16 on Redis outage."""
        client: Redis | None = None
        if not bypass_cache:
            try:
                client = cls._resolve_redis(redis_client)
                cached_map = await cast(Awaitable[dict[str, str]], client.hgetall(cls.CACHE_KEY))
                if cached_map:
                    parsed: dict[str, RuleConfig] = {}
                    for code, payload in cached_map.items():
                        parsed[str(code)] = RuleConfig.from_cache_dict(json.loads(payload))
                    if parsed:
                        return parsed
            except Exception as exc:
                logger.warning("RuleLoader Redis read failed, falling back to PostgreSQL: %s", exc)

        stmt = (
            select(CfgCheckRuleDict)
            .where(
                CfgCheckRuleDict.is_enabled.is_(True),
                CfgCheckRuleDict.is_deleted.is_(False),
            )
            .order_by(CfgCheckRuleDict.id.asc())
        )
        rows = (await session.execute(stmt)).scalars().all()
        rules = {row.rule_code: RuleConfig.from_orm_model(row) for row in rows}

        if rules and not bypass_cache:
            try:
                target_client = client if client is not None else cls._resolve_redis(redis_client)
                mapping = {
                    code: json.dumps(rule.to_cache_dict(), ensure_ascii=False, separators=(",", ":"))
                    for code, rule in rules.items()
                }
                pipe = target_client.pipeline(transaction=True)
                pipe.delete(cls.CACHE_KEY)
                pipe.hset(cls.CACHE_KEY, mapping=mapping)
                pipe.expire(cls.CACHE_KEY, cls.CACHE_TTL_SEC)
                await pipe.execute()
            except Exception as exc:
                logger.warning("RuleLoader Redis write failed (continuing with DB result): %s", exc)

        return rules

    @classmethod
    async def list_mgmt_check_rules(
        cls,
        session: AsyncSession,
        *,
        redis_client: Redis | None = None,
        bypass_cache: bool = False,
    ) -> dict[str, RuleConfig]:
        """Return the 30 active `MGMT_CHECK` rules keyed by `rule_code`."""
        all_rules = await cls.load_all_active(
            session,
            redis_client=redis_client,
            bypass_cache=bypass_cache,
        )
        return {
            code: cfg
            for code, cfg in all_rules.items()
            if cfg.item_tier == "MGMT_CHECK" and cfg.severity_level in ("HIGH", "MEDIUM", "LOW")
        }

    @classmethod
    async def get_rule(
        cls,
        session: AsyncSession,
        rule_code: str,
        *,
        redis_client: Redis | None = None,
        require_mgmt_check: bool = False,
        bypass_cache: bool = False,
    ) -> RuleConfig:
        """Fetch a single active rule by `rule_code` or raise HTTP 422 / 40001."""
        rules = await cls.load_all_active(
            session,
            redis_client=redis_client,
            bypass_cache=bypass_cache,
        )
        rule = rules.get(rule_code)
        if rule is None:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"检查规则不存在或已停用: {rule_code}",
            )
        if require_mgmt_check and (
            rule.item_tier != "MGMT_CHECK" or rule.severity_level not in ("HIGH", "MEDIUM", "LOW")
        ):
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"规则 {rule_code} 非管理检查预警规则，无法触发异常工单",
            )
        return rule

    @classmethod
    async def get_threshold_decimal(
        cls,
        session: AsyncSession,
        rule_code: str,
        param_key: str,
        default: Decimal,
        *,
        redis_client: Redis | None = None,
    ) -> Decimal:
        """Read a Decimal threshold parameter from `cfg_check_rule_dict.threshold_params_json`."""
        rule = await cls.get_rule(session, rule_code, redis_client=redis_client)
        return rule.get_decimal(param_key, default)

    @classmethod
    async def get_threshold_int(
        cls,
        session: AsyncSession,
        rule_code: str,
        param_key: str,
        default: int,
        *,
        redis_client: Redis | None = None,
    ) -> int:
        """Read an integer threshold parameter from `cfg_check_rule_dict.threshold_params_json`."""
        rule = await cls.get_rule(session, rule_code, redis_client=redis_client)
        return rule.get_int(param_key, default)

    @classmethod
    async def invalidate_cache(cls, *, redis_client: Redis | None = None) -> bool:
        """Actively invalidate `cfg:rules:all_active` after config mutations (Spec 07 Ch6.2)."""
        try:
            client = cls._resolve_redis(redis_client)
            deleted = await client.delete(cls.CACHE_KEY)
            return bool(deleted)
        except Exception as exc:
            logger.warning("RuleLoader Redis invalidation failed: %s", exc)
            return False
