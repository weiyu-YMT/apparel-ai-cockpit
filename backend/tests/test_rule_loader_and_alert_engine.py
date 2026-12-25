"""Live PG16 + Redis 7.2 tests for RuleLoader (60/30 rules), calc_sla_deadline & AlertEngine."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.database import create_app_engine
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.models.base import Base
from app.models.governance import CfgCheckRuleDict, GovAlertTicket, GovAuditLog
from app.rules.alert_engine import AlertEngine, calc_sla_deadline
from app.rules.rule_loader import RuleLoader

TEMP_CONC_DB_NAME = "test_dev006_alert_conc"


def _replace_db_name(db_url: str, db_name: str) -> str:
    parsed = urlsplit(db_url)
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{db_name}", parsed.query, parsed.fragment))


@pytest.fixture
async def clean_rule_cache() -> AsyncIterator[None]:
    """Ensure `cfg:rules:all_active` is cleaned before and after test so Redis DB 0 stays empty."""
    await close_redis()
    await get_redis().delete(RedisKeys.RULES_ALL_ACTIVE)
    yield
    await get_redis().delete(RedisKeys.RULES_ALL_ACTIVE)
    await close_redis()


@pytest.fixture
async def rolled_back_session() -> AsyncIterator[AsyncSession]:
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


@pytest.mark.unit
def test_calc_sla_deadline_rule002_and_configurable_thresholds() -> None:
    """RULE-002: Red <18:00 -> same-day 22:00+08:00; >=18:00 -> next-day 12:00+08:00; Y=24h, B=72h."""
    morning = datetime(2026, 12, 24, 10, 15, 0, tzinfo=SHANGHAI_TZ)
    just_before_cutoff = datetime(2026, 12, 24, 17, 59, 59, tzinfo=SHANGHAI_TZ)
    exact_cutoff = datetime(2026, 12, 24, 18, 0, 0, tzinfo=SHANGHAI_TZ)
    evening = datetime(2026, 12, 24, 18, 10, 0, tzinfo=SHANGHAI_TZ)

    assert calc_sla_deadline("HIGH", 4, now=morning) == datetime(
        2026, 12, 24, 22, 0, 0, tzinfo=SHANGHAI_TZ
    )
    assert calc_sla_deadline("HIGH", 4, now=just_before_cutoff) == datetime(
        2026, 12, 24, 22, 0, 0, tzinfo=SHANGHAI_TZ
    )
    assert calc_sla_deadline("HIGH", 4, now=exact_cutoff) == datetime(
        2026, 12, 25, 12, 0, 0, tzinfo=SHANGHAI_TZ
    )
    assert calc_sla_deadline("HIGH", 4, now=evening) == datetime(
        2026, 12, 25, 12, 0, 0, tzinfo=SHANGHAI_TZ
    )

    # Configurable override via threshold_params_json (no hardcoded cutoffs)
    custom_params = {
        "red_cutoff_hour": 19,
        "same_day_deadline_hour": 23,
        "next_day_deadline_hour": 10,
    }
    assert calc_sla_deadline("HIGH", 4, now=evening, threshold_params=custom_params) == datetime(
        2026, 12, 24, 23, 0, 0, tzinfo=SHANGHAI_TZ
    )
    after_custom = datetime(2026, 12, 24, 19, 0, 0, tzinfo=SHANGHAI_TZ)
    assert calc_sla_deadline(
        "HIGH", 4, now=after_custom, threshold_params=custom_params
    ) == datetime(2026, 12, 25, 10, 0, 0, tzinfo=SHANGHAI_TZ)

    # Yellow = +24h, Blue = +72h
    assert calc_sla_deadline("MEDIUM", 24, now=morning) == datetime(
        2026, 12, 25, 10, 15, 0, tzinfo=SHANGHAI_TZ
    )
    assert calc_sla_deadline("LOW", 72, now=morning) == datetime(
        2026, 12, 27, 10, 15, 0, tzinfo=SHANGHAI_TZ
    )


@pytest.mark.integration
async def test_rule_loader_caches_60_rules_30_mgmt_checks_and_falls_back_on_redis_error(
    clean_rule_cache: None,
    rolled_back_session: AsyncSession,
) -> None:
    """Verify 60/30 rule loading, typed thresholds, Redis Hash cache TTL, invalidation & fallback."""
    redis_client = get_redis()
    assert await redis_client.exists(RedisKeys.RULES_ALL_ACTIVE) == 0

    all_rules = await RuleLoader.load_all_active(rolled_back_session, redis_client=redis_client)
    assert len(all_rules) == 60

    mgmt_rules = await RuleLoader.list_mgmt_check_rules(
        rolled_back_session, redis_client=redis_client
    )
    assert len(mgmt_rules) == 30
    high_codes = {k for k, v in mgmt_rules.items() if v.severity_level == "HIGH"}
    medium_codes = {k for k, v in mgmt_rules.items() if v.severity_level == "MEDIUM"}
    low_codes = {k for k, v in mgmt_rules.items() if v.severity_level == "LOW"}
    assert high_codes == {"CHK-018", "CHK-020", "CHK-021", "CHK-022", "CHK-032", "CHK-008", "CHK-011"}
    assert len(medium_codes) == 17
    assert len(low_codes) == 6

    # Verify Redis Hash populated with 300s TTL
    ttl = await redis_client.ttl(RedisKeys.RULES_ALL_ACTIVE)
    assert 0 < ttl <= RedisKeys.RULES_CACHE_TTL_SEC

    # Typed threshold getters from cfg_check_rule_dict.threshold_params_json
    max_delta_e = await RuleLoader.get_threshold_decimal(
        rolled_back_session, "CHK-032", "max_delta_e", Decimal("9.99"), redis_client=redis_client
    )
    assert max_delta_e == Decimal("2.50")

    safety_qty = await RuleLoader.get_threshold_int(
        rolled_back_session, "CHK-006", "min_safety_stock_qty", 99, redis_client=redis_client
    )
    assert safety_qty == 15

    # Active invalidation removes Redis Hash
    assert await RuleLoader.invalidate_cache(redis_client=redis_client) is True
    assert await redis_client.exists(RedisKeys.RULES_ALL_ACTIVE) == 0

    # Graceful DB fallback when Redis raises connection error
    class _BrokenRedis:
        async def hgetall(self, _key: str) -> Any:
            raise ConnectionError("redis temporarily unreachable")

        def pipeline(self, *, transaction: bool = True) -> Any:
            raise ConnectionError("redis temporarily unreachable")

    fallback_rule = await RuleLoader.get_rule(
        rolled_back_session,
        "CHK-021",
        redis_client=_BrokenRedis(),  # type: ignore[arg-type]
        require_mgmt_check=True,
    )
    assert fallback_rule.severity_level == "HIGH"
    assert fallback_rule.dept_name == "视觉组"


@pytest.mark.integration
async def test_alert_engine_10_way_concurrent_dedup_and_new_ticket_after_close(
    clean_rule_cache: None,
) -> None:
    """True 10-way multi-connection PG16 UPSERT on `uk_gov_alert_active_dedup` creates 1 row (hit=10)."""
    settings = get_settings()
    maint_url = _replace_db_name(settings.DATABASE_ADMIN_URL, "postgres")
    temp_admin_url = _replace_db_name(settings.DATABASE_ADMIN_URL, TEMP_CONC_DB_NAME)
    temp_app_url = _replace_db_name(settings.DATABASE_APP_URL, TEMP_CONC_DB_NAME)

    maint_engine = create_async_engine(maint_url, isolation_level="AUTOCOMMIT")
    admin_engine = None
    app_engine = None
    try:
        async with maint_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": TEMP_CONC_DB_NAME},
            )
            await conn.execute(text(f"DROP DATABASE IF EXISTS {TEMP_CONC_DB_NAME}"))
            await conn.execute(text(f"CREATE DATABASE {TEMP_CONC_DB_NAME}"))

        # Create exact 3 governance tables (incl. uk_gov_alert_active_dedup) & seed CHK-021
        admin_engine = create_async_engine(temp_admin_url)
        target_tables = [
            CfgCheckRuleDict.__table__,
            GovAlertTicket.__table__,
            GovAuditLog.__table__,
        ]
        async with admin_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=target_tables)
            for grant_sql in (
                "GRANT USAGE ON SCHEMA public TO app_rw_user",
                "GRANT SELECT ON cfg_check_rule_dict TO app_rw_user",
                "GRANT SELECT, INSERT, UPDATE ON gov_alert_ticket TO app_rw_user",
                "GRANT SELECT, INSERT ON gov_audit_log TO app_rw_user",
                "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_rw_user",
            ):
                await conn.execute(text(grant_sql))
            await conn.execute(
                text(
                    "INSERT INTO cfg_check_rule_dict ("
                    "rule_code, orig_seq_label, item_tier, dept_name, group_name, item_title, "
                    "severity_level, resp_role_label, notify_target_label, sla_hours"
                    ") VALUES ("
                    "'CHK-021', '21', 'MGMT_CHECK', '视觉组', '店铺巡店', "
                    "'面料成分描述与吊牌是否一致', 'HIGH', '详情设计', '总经理+合规', 4"
                    ")"
                )
            )

        app_engine = create_async_engine(temp_app_url, pool_size=12, max_overflow=4)
        session_factory = async_sessionmaker(
            bind=app_engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        trigger_time = datetime(2026, 12, 24, 15, 30, 0, tzinfo=SHANGHAI_TZ)

        async def _fire_once(idx: int) -> tuple[str, int, bool]:
            async with session_factory() as sess:
                res = await AlertEngine.trigger_alert(
                    sess,
                    rule_code="CHK-021",
                    target_entity_type="SPU",
                    target_entity_key="SPU-2026AW-088",
                    error_summary=f"天猫详情页成分与吊牌不一致 #{idx}",
                    assignee_user_id=2005,
                    ai_evidence_snapshot={"ocr": "100%纯羊毛", "hangtag": "85%绵羊毛15%桑蚕丝"},
                    now=trigger_time,
                    redis_client=get_redis(),
                )
                await sess.commit()
                return res.ticket_no, res.hit_count, res.is_newly_created

        # 10 concurrent PG16 connections hitting the same (rule_code, target_entity_key)
        outcomes = await asyncio.gather(*[_fire_once(i) for i in range(10)])

        ticket_nos = {o[0] for o in outcomes}
        assert len(ticket_nos) == 1
        first_ticket_no = next(iter(ticket_nos))
        newly_created_flags = [o[2] for o in outcomes]
        assert newly_created_flags.count(True) == 1
        assert newly_created_flags.count(False) == 9
        assert sorted(o[1] for o in outcomes) == list(range(1, 11))

        async with session_factory() as verify_sess:
            row = (
                await verify_sess.execute(
                    select(GovAlertTicket).where(GovAlertTicket.ticket_no == first_ticket_no)
                )
            ).scalar_one()
            assert row.hit_count == 10
            assert row.severity_level == "HIGH"
            assert row.sla_deadline.astimezone(SHANGHAI_TZ) == datetime(
                2026, 12, 24, 22, 0, 0, tzinfo=SHANGHAI_TZ
            )

            # Close the first ticket; subsequent trigger MUST create a brand-new ticket (hit=1)
            await verify_sess.execute(
                update(GovAlertTicket)
                .where(GovAlertTicket.id == row.id)
                .values(ticket_status="CLOSED")
            )
            await verify_sess.commit()

            reopened = await AlertEngine.trigger_alert(
                verify_sess,
                rule_code="CHK-021",
                target_entity_type="SPU",
                target_entity_key="SPU-2026AW-088",
                error_summary="闭环后再次复发成分不一致",
                assignee_user_id=2005,
                now=datetime(2026, 12, 24, 18, 30, 0, tzinfo=SHANGHAI_TZ),
                redis_client=get_redis(),
            )
            await verify_sess.commit()
            assert reopened.is_newly_created is True
            assert reopened.hit_count == 1
            assert reopened.ticket_no != first_ticket_no
            assert reopened.sla_deadline == datetime(2026, 12, 25, 12, 0, 0, tzinfo=SHANGHAI_TZ)

            total_tickets = (
                await verify_sess.execute(select(func.count()).select_from(GovAlertTicket))
            ).scalar_one()
            assert total_tickets == 2
    finally:
        if app_engine is not None:
            await app_engine.dispose()
        if admin_engine is not None:
            await admin_engine.dispose()
        async with maint_engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :db AND pid <> pg_backend_pid()"
                ),
                {"db": TEMP_CONC_DB_NAME},
            )
            await conn.execute(text(f"DROP DATABASE IF EXISTS {TEMP_CONC_DB_NAME}"))
        await maint_engine.dispose()


@pytest.mark.integration
async def test_alert_engine_rule003_entity_aggregation_and_invalid_rule_guard(
    clean_rule_cache: None,
    rolled_back_session: AsyncSession,
) -> None:
    """RULE-003 aggregates multiple active sub-alerts by highest severity (HIGH > MEDIUM > LOW)."""
    spu_key = "SPU-2026AW-AGG-01"
    await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-019",
        target_entity_type="SPU",
        target_entity_key=spu_key,
        error_summary="尺码表缺XL行",
        assignee_user_id=2005,
    )
    await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-025",
        target_entity_type="SPU",
        target_entity_key=spu_key,
        error_summary="SKU藏青色错挂驼色图",
        assignee_user_id=2005,
    )
    await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-021",
        target_entity_type="SPU",
        target_entity_key=spu_key,
        error_summary="详情页成分写100%纯羊毛与吊牌不符",
        assignee_user_id=2005,
    )

    agg = await AlertEngine.aggregate_entity_alerts(
        rolled_back_session,
        target_entity_type="SPU",
        target_entity_key=spu_key,
    )
    assert agg.highest_severity == "HIGH"
    assert agg.active_count == 3
    assert agg.has_high_risk is True
    assert agg.can_release is False
    assert [t.severity_level for t in agg.tickets] == ["HIGH", "MEDIUM", "LOW"]

    # Non-MGMT_CHECK rule (EMP-001) cannot trigger alert ticket
    with pytest.raises(BizError) as exc_info:
        await AlertEngine.trigger_alert(
            rolled_back_session,
            rule_code="EMP-001",
            target_entity_type="SPU",
            target_entity_key=spu_key,
            error_summary="不应触发",
            assignee_user_id=2005,
        )
    assert exc_info.value.code == int(ErrorCode.INVALID_PARAM_OR_ENUM)
