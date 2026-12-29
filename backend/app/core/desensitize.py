"""RULE-036 physical cost-field stripping, Pydantic v2 hook, and pure ASGI response middleware.

Enforces GEMINI.md Redline #1 & Spec 07 Ch3.2:
- Only ROLE_PROC_SPEC, ROLE_GM, and ROLE_DEPT_HEAD (dept_code in PROC/PROD) may view
  procurement cost and supplier settlement fields.
- For all other roles (and unauthenticated fail-closed contexts), all 9 sensitive keys
  MUST be physically removed prior to JSON transmission — never set to None or hidden only in UI.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, SerializerFunctionWrapHandler, model_serializer
from starlette.types import ASGIApp, Message, Receive, Scope, Send

COST_AUTHORIZED_ROLES: frozenset[str] = frozenset({"ROLE_PROC_SPEC", "ROLE_GM"})
COST_AUTHORIZED_HEAD_DEPTS: frozenset[str] = frozenset({"PROC", "PROD"})

# Union of GEMINI.md / Spec 07 exact DB/DTO keys (6) + Spec 01 RULE-036 aliases (3)
COST_SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "unit_cost_price",
        "total_order_amount",
        "hist_price_diff_rate",
        "coop_mode_snapshot",
        "settlement_terms_json",
        "deduction_amount",
        # Defensive aliases referenced in Spec 01 RULE-036
        "cost_price",
        "supplier_quote",
        "rebate_terms",
        # DEV-024 REQ-049 historical / 180-day P50 price-compare cost keys
        "price_compare",
        "hist_latest_unit_cost_price",
        "hist_min_unit_cost_price",
        "category_p50_unit_cost_price",
        "category_p50_diff_rate",
        "price_reasons",
        "negotiation_hints",
        # DEV-025 REQ-017 supplier major-change price/deduction/terms snapshot keys
        "change_payload_json",
        "proposed_unit_cost_price",
        "current_unit_cost_price",
        "proposed_settlement_terms",
        # P0-01 / RULE-036 21st key: supplier default settlement/coop mode
        "supplier_default_coop_mode",
    }
)

_CN_MOBILE_RE = re.compile(
    r"(?<!\d)(?:(?:\+|00)?86[\s-]?)?(1[3-9]\d)[\s-]?(\d{4})[\s-]?(\d{4})(?!\d)"
)

_PASSTHROUGH_PREFIXES: tuple[str, ...] = (
    "/api/v1/healthz",
    "/api/v1/auth/",
)


class UserContextProtocol(Protocol):
    """Minimal user security context contract consumed by RULE-036 helpers."""

    @property
    def roles(self) -> Sequence[str]: ...

    @property
    def dept_code(self) -> str: ...


@dataclass(frozen=True, slots=True)
class SimpleUserContext:
    """Lightweight immutable user context used in unit tests and helpers."""

    user_id: int
    dept_code: str
    roles: tuple[str, ...] = ()


current_user_ctx_var: ContextVar[UserContextProtocol | None] = ContextVar(
    "current_user_ctx", default=None
)


def get_active_user_ctx() -> UserContextProtocol | None:
    """Return active request/task UserContext bound in ContextVar, if any."""
    return current_user_ctx_var.get()


def set_active_user_ctx(user_ctx: UserContextProtocol | None) -> Token[UserContextProtocol | None]:
    """Bind UserContext into current async context."""
    return current_user_ctx_var.set(user_ctx)


def reset_active_user_ctx(token: Token[UserContextProtocol | None]) -> None:
    """Restore previous UserContext ContextVar token."""
    current_user_ctx_var.reset(token)


@contextmanager
def use_user_context(user_ctx: UserContextProtocol | None) -> Iterator[None]:
    """Context manager temporarily binding UserContext for Pydantic serialization/testing."""
    token = set_active_user_ctx(user_ctx)
    try:
        yield
    finally:
        reset_active_user_ctx(token)


def can_view_cost(user_ctx: UserContextProtocol | None) -> bool:
    """Return True iff user_ctx holds a role authorized to view procurement cost fields."""
    if user_ctx is None:
        return False
    role_set = set(user_ctx.roles)
    if role_set & COST_AUTHORIZED_ROLES:
        return True
    return (
        "ROLE_DEPT_HEAD" in role_set
        and user_ctx.dept_code in COST_AUTHORIZED_HEAD_DEPTS
    )


def strip_sensitive_fields(payload: Any, user_ctx: UserContextProtocol | None) -> Any:
    """Recursively remove COST_SENSITIVE_KEYS from payloads for unauthorized roles.

    Supports Pydantic BaseModel instances (converted via model_dump(mode="json")),
    dicts, lists, and tuples. Preserves original payload untouched for authorized users.
    """
    if can_view_cost(user_ctx):
        return payload
    if isinstance(payload, BaseModel):
        return strip_sensitive_fields(payload.model_dump(mode="json"), user_ctx)
    if isinstance(payload, dict):
        return {
            key: strip_sensitive_fields(val, user_ctx)
            for key, val in payload.items()
            if key not in COST_SENSITIVE_KEYS
        }
    if isinstance(payload, list):
        return [strip_sensitive_fields(item, user_ctx) for item in payload]
    if isinstance(payload, tuple):
        return tuple(strip_sensitive_fields(item, user_ctx) for item in payload)
    return payload


def mask_phone_numbers(text: str) -> str:
    """Mask mainland China 11-digit mobile numbers as `138****1234` (RULE-036)."""
    return _CN_MOBILE_RE.sub(r"\1****\3", text)


class DesensitizedBaseModel(BaseModel):
    """Layer 1 Pydantic v2 base DTO auto-stripping RULE-036 cost fields on serialization.

    Fail-closed: strips all COST_SENSITIVE_KEYS whenever active ContextVar user context
    is missing or lacks cost-viewing authorization.
    """

    @model_serializer(mode="wrap")
    def _serialize_with_cost_desensitization(
        self, handler: SerializerFunctionWrapHandler
    ) -> Any:
        serialized = handler(self)
        user_ctx = get_active_user_ctx()
        return strip_sensitive_fields(serialized, user_ctx)


class CostDesensitizationMiddleware:
    """Layer 2 pure ASGI HTTP response middleware enforcing RULE-036 across all `/api/v1/*` JSON.

    Reads `scope["state"]["user_ctx"]` populated by `get_current_user` (falling back to
    `current_user_ctx_var`) after route execution. Even if an endpoint returns a raw dict or
    forgets to inherit `DesensitizedBaseModel`, all 9 COST_SENSITIVE_KEYS are physically
    stripped before response bytes leave the server.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        if not path.startswith("/api/v1/") or path.startswith(_PASSTHROUGH_PREFIXES):
            token = set_active_user_ctx(None)
            try:
                await self.app(scope, receive, send)
            finally:
                reset_active_user_ctx(token)
            return

        # Ensure scope["state"] dict exists and is shared with downstream Starlette Request.state
        state = scope.setdefault("state", {})
        token = set_active_user_ctx(None)

        intercept = False
        start_message: Message | None = None
        body_chunks: list[bytes] = []

        async def send_wrapper(message: Message) -> None:
            nonlocal intercept, start_message

            msg_type = message["type"]
            if msg_type == "http.response.start":
                raw_headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                content_type = b""
                for name, value in raw_headers:
                    if name.lower() == b"content-type":
                        content_type = value
                        break
                if b"application/json" in content_type.lower():
                    intercept = True
                    start_message = message
                    return
                await send(message)
                return

            if msg_type == "http.response.body" and intercept:
                body_chunks.append(bytes(message.get("body", b"")))
                if message.get("more_body", False):
                    return

                raw_body = b"".join(body_chunks)
                user_ctx: UserContextProtocol | None = state.get("user_ctx") or get_active_user_ctx()
                final_body = raw_body

                if raw_body and not can_view_cost(user_ctx):
                    try:
                        parsed = json.loads(raw_body)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        final_body = raw_body
                    else:
                        stripped = strip_sensitive_fields(parsed, user_ctx)
                        final_body = json.dumps(
                            stripped, ensure_ascii=False, separators=(",", ":")
                        ).encode("utf-8")

                assert start_message is not None
                updated_headers: list[tuple[bytes, bytes]] = [
                    (name, value)
                    for name, value in start_message.get("headers", [])
                    if name.lower() != b"content-length"
                ]
                updated_headers.append(
                    (b"content-length", str(len(final_body)).encode("ascii"))
                )
                await send(
                    {
                        "type": "http.response.start",
                        "status": start_message["status"],
                        "headers": updated_headers,
                    }
                )
                await send(
                    {
                        "type": "http.response.body",
                        "body": final_body,
                        "more_body": False,
                    }
                )
                return

            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            reset_active_user_ctx(token)
