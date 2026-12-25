"""Tests for WeComNotifier (timeout/redaction/skip) and JOB-010 SLA overdue 2h cooldown."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.wecom_notifier import WeComNotifier, is_webhook_key_configured
from app.core.config import get_settings
from app.core.database import create_app_engine
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.models.governance import GovAlertTicket
from app.rules.alert_engine import AlertEngine
from app.tasks.alert_tasks import SLA_ESCALATION_LOCK_NAME, run_sla_escalation_job


@pytest.fixture
async def clean_escalation_redis() -> AsyncIterator[list[str]]:
    await close_redis()
    tracked_keys: list[str] = []
    yield tracked_keys
    client = get_redis()
    all_keys = [
        *tracked_keys,
        RedisKeys.RULES_ALL_ACTIVE,
        RedisKeys.job_lock_key(SLA_ESCALATION_LOCK_NAME),
    ]
    all_keys.extend([k async for k in client.scan_iter(match="alert:escalate_cd:*")])
    if all_keys:
        await client.delete(*all_keys)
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
async def test_wecom_notifier_skip_sent_failure_and_secret_cost_redaction() -> None:
    """WeComNotifier degrades on placeholder key, strips RULE-036 cost fields & scrubs secrets."""
    assert is_webhook_key_configured("") is False
    assert is_webhook_key_configured("your_wecom_bot_key_here") is False
    assert is_webhook_key_configured("replace_me") is False
    assert is_webhook_key_configured("prod-bot-key-abc123") is True

    # 1. Placeholder key safely skips outbound network call
    skip_notifier = WeComNotifier(webhook_key="your_wecom_bot_key_here")
    skip_res = await skip_notifier.send_alert_card(
        ticket_no="TKT-20261224-SKIP",
        rule_code="CHK-021",
        severity_level="HIGH",
        dept_name="视觉组",
        target_entity_key="SPU-2026AW-088",
        error_summary="成分描述与吊牌不符",
        sla_deadline="2026-12-24T22:00:00+08:00",
    )
    assert skip_res.status == "SKIPPED_NO_WEBHOOK"
    assert skip_res.delivered is False

    # 2. Configured key sends card with RULE-036 cost fields & auth secrets physically stripped
    captured: list[dict[str, Any]] = []

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        captured.append({"url": str(request.url), "json": request.content.decode("utf-8")})
        return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})

    ok_client = httpx.AsyncClient(transport=httpx.MockTransport(_ok_handler))
    try:
        ok_notifier = WeComNotifier(webhook_key="secret_bot_token_9876", http_client=ok_client)
        sent_res = await ok_notifier.send_alert_card(
            ticket_no="TKT-20261224-SENT",
            rule_code="CHK-021",
            severity_level="HIGH",
            dept_name="视觉组",
            target_entity_key="SPU-2026AW-088",
            error_summary="成分不一致",
            sla_deadline="2026-12-24T22:00:00+08:00",
            metadata={
                "ocr_fabric": "100%纯羊毛",
                "unit_cost_price": "320.00",
                "settlement_terms_json": {"net_days": 30},
                "password_hash": "super-secret-hash",
            },
        )
        assert sent_res.status == "SENT"
        assert sent_res.delivered is True
        assert len(captured) == 1
        sent_body = captured[0]["json"]
        assert "100%纯羊毛" in sent_body
        assert "unit_cost_price" not in sent_body
        assert "320.00" not in sent_body
        assert "settlement_terms_json" not in sent_body
        assert "password_hash" not in sent_body
    finally:
        await ok_client.aclose()

    # 3. Network failure scrubs webhook secret from errmsg
    secret_key = "secret_wecom_live_token_xyz"

    def _err_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout(f"Timed out connecting to {request.url}")

    err_client = httpx.AsyncClient(transport=httpx.MockTransport(_err_handler))
    try:
        err_notifier = WeComNotifier(webhook_key=secret_key, http_client=err_client)
        fail_res = await err_notifier.send_markdown("test escalation")
        assert fail_res.status == "FAILED"
        assert fail_res.delivered is False
        assert fail_res.errmsg is not None
        assert secret_key not in fail_res.errmsg
        assert "***" in fail_res.errmsg
    finally:
        await err_client.aclose()


@pytest.mark.integration
async def test_job_010_overdue_marking_red_2h_cooldown_and_lock_guard(
    clean_escalation_redis: list[str],
    rolled_back_session: AsyncSession,
) -> None:
    """JOB-010 marks past-SLA alerts overdue, escalates HIGH once per 2h cooldown, respects job lock."""
    yesterday_morning = datetime(2026, 12, 23, 10, 0, 0, tzinfo=SHANGHAI_TZ)
    scan_now = datetime(2026, 12, 24, 15, 0, 0, tzinfo=SHANGHAI_TZ)

    # 1. Overdue HIGH ticket (deadline 2026-12-23 22:00 < scan_now)
    t_high_overdue = await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-021",
        target_entity_type="SPU",
        target_entity_key="SPU-OVERDUE-HIGH",
        error_summary="红灯超期未闭环测试",
        assignee_user_id=2005,
        now=yesterday_morning,
    )
    # 2. Overdue MEDIUM ticket (deadline 2026-12-24 10:00 < scan_now; marked overdue but NOT red-escalated)
    t_med_overdue = await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-006",
        target_entity_type="SKU",
        target_entity_key="SKU-OVERDUE-MED",
        error_summary="黄灯超期未闭环测试",
        assignee_user_id=2005,
        now=yesterday_morning,
    )
    # 3. Fresh non-overdue HIGH ticket (deadline 2026-12-24 22:00 > scan_now)
    t_high_fresh = await AlertEngine.trigger_alert(
        rolled_back_session,
        rule_code="CHK-018",
        target_entity_type="SPU",
        target_entity_key="SPU-FRESH-HIGH",
        error_summary="未超期红灯测试",
        assignee_user_id=2005,
        now=scan_now - timedelta(hours=1),
    )

    push_count = 0

    def _ok_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal push_count
        push_count += 1
        return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(_ok_handler))
    redis_client = get_redis()
    try:
        notifier = WeComNotifier(webhook_key="job010_test_key_1234", http_client=mock_client)

        # First JOB-010 run: marks both overdue tickets, escalates ONLY overdue HIGH ticket
        res1 = await run_sla_escalation_job(
            rolled_back_session,
            redis_client=redis_client,
            notifier=notifier,
            now=scan_now,
        )
        assert res1["status"] == "COMPLETED"
        assert res1["newly_marked_overdue"] == 2
        assert res1["escalated_tickets"] == [t_high_overdue.ticket_no]
        assert res1["cooldown_skipped_tickets"] == []
        assert push_count == 1

        # Verify DB is_overdue flags
        rows = (
            await rolled_back_session.execute(
                select(GovAlertTicket).where(
                    GovAlertTicket.ticket_no.in_(
                        [t_high_overdue.ticket_no, t_med_overdue.ticket_no, t_high_fresh.ticket_no]
                    )
                )
            )
        ).scalars().all()
        by_no = {r.ticket_no: r for r in rows}
        assert by_no[t_high_overdue.ticket_no].is_overdue is True
        assert by_no[t_med_overdue.ticket_no].is_overdue is True
        assert by_no[t_high_fresh.ticket_no].is_overdue is False

        # Verify 2h Redis cooldown key & released job lock
        cd_key = RedisKeys.alert_escalate_cd_key(t_high_overdue.ticket_no)
        ttl = await redis_client.ttl(cd_key)
        assert 7_000 <= ttl <= RedisKeys.ALERT_ESCALATE_CD_TTL_SEC
        assert await redis_client.exists(RedisKeys.job_lock_key(SLA_ESCALATION_LOCK_NAME)) == 0

        # Second JOB-010 run 15 minutes later: suppressed by 2h cooldown (no spam!)
        res2 = await run_sla_escalation_job(
            rolled_back_session,
            redis_client=redis_client,
            notifier=notifier,
            now=scan_now + timedelta(minutes=15),
        )
        assert res2["status"] == "COMPLETED"
        assert res2["newly_marked_overdue"] == 0
        assert res2["escalated_tickets"] == []
        assert res2["cooldown_skipped_tickets"] == [t_high_overdue.ticket_no]
        assert push_count == 1

        # Distributed lock guard: when lock is already held, job skips safely
        lock_key = RedisKeys.job_lock_key(SLA_ESCALATION_LOCK_NAME)
        await redis_client.set(lock_key, "other-worker-token", ex=60)
        res_locked = await run_sla_escalation_job(
            rolled_back_session,
            redis_client=redis_client,
            notifier=notifier,
            now=scan_now + timedelta(minutes=30),
        )
        assert res_locked["status"] == "SKIPPED_LOCKED"
        assert await redis_client.get(lock_key) == "other-worker-token"
    finally:
        await mock_client.aclose()
