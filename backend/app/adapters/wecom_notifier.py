"""WeCom (企业微信) webhook notification adapter for alert cards & GM supervise reminders."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import httpx

from app.core.audit import AUDIT_REDACTED_KEYS
from app.core.config import Settings, get_settings
from app.core.desensitize import COST_SENSITIVE_KEYS, strip_sensitive_fields
from app.schemas.common import to_shanghai_iso

logger = logging.getLogger(__name__)

WECOM_WEBHOOK_BASE_URL = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
WECOM_HTTP_TIMEOUT_SEC = 5.0

_PLACEHOLDER_PREFIXES: tuple[str, ...] = (
    "your_",
    "replace_",
    "changeme",
    "placeholder",
    "dummy",
    "example",
)

_SEVERITY_BADGE: dict[str, tuple[str, str]] = {
    "HIGH": ("warning", "红灯高风险"),
    "MEDIUM": ("comment", "黄灯中风险"),
    "LOW": ("info", "蓝灯低风险"),
}


@dataclass(frozen=True, slots=True)
class WeComDispatchResult:
    """Structured delivery outcome returned by `WeComNotifier`."""

    status: Literal["SENT", "SKIPPED_NO_WEBHOOK", "FAILED"]
    delivered: bool
    http_status: int | None = None
    errcode: int | None = None
    errmsg: str | None = None
    payload_preview: str = ""


def is_webhook_key_configured(webhook_key: str | None) -> bool:
    """Return True only when a non-empty, non-placeholder WeCom webhook key is configured."""
    if not webhook_key:
        return False
    cleaned = webhook_key.strip()
    if not cleaned:
        return False
    lowered = cleaned.lower()
    if lowered in ("none", "null", "unset", "disabled"):
        return False
    return not any(lowered.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES)


def sanitize_wecom_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Fail-closed strip of RULE-036 cost keys & auth secrets before rendering WeCom cards."""
    if not metadata:
        return {}
    # Passing user_ctx=None forces fail-closed RULE-036 stripping of all 9 cost-sensitive keys
    stripped = strip_sensitive_fields(metadata, None)
    if not isinstance(stripped, dict):
        return {}
    return {
        str(k): v
        for k, v in stripped.items()
        if str(k).lower() not in AUDIT_REDACTED_KEYS and str(k) not in COST_SENSITIVE_KEYS
    }


def _scrub_inline_cost_mentions(text: str) -> str:
    """Defensively redact explicit cost key tokens if accidentally embedded in free text."""
    cleaned = text
    for sensitive_key in COST_SENSITIVE_KEYS:
        if sensitive_key in cleaned:
            cleaned = cleaned.replace(sensitive_key, "[REDACTED]")
    return cleaned


def build_alert_markdown(
    *,
    title: str,
    ticket_no: str,
    rule_code: str,
    severity_level: str,
    dept_name: str,
    target_entity_key: str,
    error_summary: str,
    sla_deadline: datetime | str,
    notify_roles: str = "",
    extra_lines: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> str:
    """Render a concise WeCom markdown alert/supervise/escalation card."""
    color, badge = _SEVERITY_BADGE.get(severity_level, ("info", severity_level))
    deadline_str = to_shanghai_iso(sla_deadline) if isinstance(sla_deadline, datetime) else str(sla_deadline)
    safe_summary = _scrub_inline_cost_mentions(error_summary)
    lines = [
        f"### <font color=\"{color}\">【{badge}】{title}</font>",
        f"> **工单号**：`{ticket_no}`",
        f"> **检查规则**：`{rule_code}`（{dept_name}）",
        f"> **关联对象**：`{target_entity_key}`",
        f"> **异常摘要**：{safe_summary}",
        f"> **SLA截止**：`{deadline_str}`",
    ]
    if notify_roles:
        lines.append(f"> **通知对象**：{notify_roles}")
    if extra_lines:
        for line in extra_lines:
            lines.append(f"> {_scrub_inline_cost_mentions(line)}")
    safe_meta = sanitize_wecom_metadata(metadata)
    if safe_meta:
        meta_parts = [f"{k}={v}" for k, v in list(safe_meta.items())[:5]]
        lines.append(f"> **关键线索**：{' | '.join(meta_parts)}")
    return "\n".join(lines)


class WeComNotifier:
    """Async WeCom webhook client with 5s timeout, secret redaction, and safe local degradation."""

    def __init__(
        self,
        *,
        webhook_key: str | None = None,
        settings: Settings | None = None,
        timeout_sec: float = WECOM_HTTP_TIMEOUT_SEC,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._webhook_key = webhook_key if webhook_key is not None else self._settings.WECOM_WEBHOOK_KEY
        self._timeout_sec = timeout_sec
        self._injected_client = http_client

    def _sanitize_error(self, message: str) -> str:
        sanitized = self._settings.sanitize_text(message)
        if self._webhook_key and len(self._webhook_key) >= 4:
            sanitized = sanitized.replace(self._webhook_key, "***")
        return sanitized

    async def send_markdown(
        self,
        content: str,
        *,
        mentioned_userid_list: list[str] | None = None,
    ) -> WeComDispatchResult:
        """Send a WeCom markdown message; degrades safely when webhook key is unconfigured."""
        preview = content[:240]
        if not is_webhook_key_configured(self._webhook_key):
            logger.info("WeCom webhook key not configured; skipping outbound push cleanly.")
            return WeComDispatchResult(
                status="SKIPPED_NO_WEBHOOK",
                delivered=False,
                errmsg="WECOM_WEBHOOK_KEY 未配置或为占位值，已跳过外部企微推送",
                payload_preview=preview,
            )

        payload: dict[str, Any] = {
            "msgtype": "markdown",
            "markdown": {"content": content},
        }
        if mentioned_userid_list:
            payload["markdown"]["mentioned_list"] = list(mentioned_userid_list)

        url = f"{WECOM_WEBHOOK_BASE_URL}?key={self._webhook_key.strip()}"
        try:
            if self._injected_client is not None:
                resp = await self._injected_client.post(url, json=payload, timeout=self._timeout_sec)
            else:
                async with httpx.AsyncClient(timeout=self._timeout_sec) as client:
                    resp = await client.post(url, json=payload)

            if resp.status_code != 200:
                safe_msg = self._sanitize_error(f"HTTP {resp.status_code}: {resp.text[:200]}")
                logger.warning("WeCom webhook HTTP error: %s", safe_msg)
                return WeComDispatchResult(
                    status="FAILED",
                    delivered=False,
                    http_status=resp.status_code,
                    errmsg=safe_msg,
                    payload_preview=preview,
                )

            data = resp.json()
            errcode = int(data.get("errcode", -1))
            errmsg = self._sanitize_error(str(data.get("errmsg", "")))
            if errcode == 0:
                return WeComDispatchResult(
                    status="SENT",
                    delivered=True,
                    http_status=resp.status_code,
                    errcode=0,
                    errmsg=errmsg or "ok",
                    payload_preview=preview,
                )

            logger.warning("WeCom webhook API rejected payload: errcode=%s errmsg=%s", errcode, errmsg)
            return WeComDispatchResult(
                status="FAILED",
                delivered=False,
                http_status=resp.status_code,
                errcode=errcode,
                errmsg=errmsg,
                payload_preview=preview,
            )
        except Exception as exc:
            safe_err = self._sanitize_error(f"{type(exc).__name__}: {exc}")
            logger.warning("WeCom webhook request exception: %s", safe_err)
            return WeComDispatchResult(
                status="FAILED",
                delivered=False,
                errmsg=safe_err,
                payload_preview=preview,
            )

    async def send_alert_card(
        self,
        *,
        ticket_no: str,
        rule_code: str,
        severity_level: str,
        dept_name: str,
        target_entity_key: str,
        error_summary: str,
        sla_deadline: datetime | str,
        notify_roles: str = "",
        hit_count: int = 1,
        metadata: dict[str, Any] | None = None,
        mentioned_userid_list: list[str] | None = None,
    ) -> WeComDispatchResult:
        markdown = build_alert_markdown(
            title="异常检查工单预警",
            ticket_no=ticket_no,
            rule_code=rule_code,
            severity_level=severity_level,
            dept_name=dept_name,
            target_entity_key=target_entity_key,
            error_summary=error_summary,
            sla_deadline=sla_deadline,
            notify_roles=notify_roles,
            extra_lines=[f"**累计命中次数**：`{hit_count}`"],
            metadata=metadata,
        )
        return await self.send_markdown(markdown, mentioned_userid_list=mentioned_userid_list)

    async def send_supervise_card(
        self,
        *,
        ticket_no: str,
        rule_code: str,
        severity_level: str,
        dept_name: str,
        target_entity_key: str,
        error_summary: str,
        sla_deadline: datetime | str,
        supervisor_label: str,
        supervise_comment: str,
        assignee_name: str,
        mentioned_userid_list: list[str] | None = None,
    ) -> WeComDispatchResult:
        markdown = build_alert_markdown(
            title="总经理/主管督办强提醒",
            ticket_no=ticket_no,
            rule_code=rule_code,
            severity_level=severity_level,
            dept_name=dept_name,
            target_entity_key=target_entity_key,
            error_summary=error_summary,
            sla_deadline=sla_deadline,
            extra_lines=[
                f"**督办人**：{supervisor_label}",
                f"**责任人**：{assignee_name}",
                f"**督办指令**：{supervise_comment}",
            ],
        )
        return await self.send_markdown(markdown, mentioned_userid_list=mentioned_userid_list)

    async def send_escalation_card(
        self,
        *,
        ticket_no: str,
        rule_code: str,
        severity_level: str,
        dept_name: str,
        target_entity_key: str,
        error_summary: str,
        sla_deadline: datetime | str,
        notify_roles: str = "",
        mentioned_userid_list: list[str] | None = None,
    ) -> WeComDispatchResult:
        markdown = build_alert_markdown(
            title="红灯工单超期未闭环升级重推",
            ticket_no=ticket_no,
            rule_code=rule_code,
            severity_level=severity_level,
            dept_name=dept_name,
            target_entity_key=target_entity_key,
            error_summary=error_summary,
            sla_deadline=sla_deadline,
            notify_roles=notify_roles or "总经理+对应部门主管",
            extra_lines=["**升级说明**：已逾 SLA 截止时间尚未闭环，请立即督办处理（2小时静默冷却）"],
        )
        return await self.send_markdown(markdown, mentioned_userid_list=mentioned_userid_list)
