"""Redis-backed 24h Idempotency-Key guard decorator for mutating APIs (Spec 02 / Spec 07 Ch6.2)."""

from __future__ import annotations

import asyncio
import functools
import hashlib
import inspect
import json
import random
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any, ParamSpec, TypeVar, cast
from urllib.parse import parse_qsl

from fastapi import Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

from app.core.config import get_settings
from app.core.desensitize import get_active_user_ctx, strip_sensitive_fields
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import get_trace_id
from app.core.redis_client import RedisKeys, get_redis

P = ParamSpec("P")
R = TypeVar("R")

IDEMPOTENCY_HEADER = "Idempotency-Key"
REPLAY_HEADER = "X-Idempotency-Replayed"

# Accepts standard 36-char UUIDv4 or safe 8..64-char ASCII idempotency tokens
_VALID_IDEM_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")

# Atomic Lua: store COMPLETED snapshot only if lock_token still matches
_LUA_COMMIT_SCRIPT = """
local raw = redis.call('GET', KEYS[1])
if not raw then
    return 0
end
local ok, obj = pcall(cjson.decode, raw)
if ok and obj['state'] == 'PROCESSING' and obj['lock_token'] == ARGV[1] then
    redis.call('SET', KEYS[1], ARGV[2], 'EX', tonumber(ARGV[3]))
    return 1
end
return 0
"""

# Atomic Lua: delete PROCESSING lock only if lock_token still matches
_LUA_RELEASE_SCRIPT = """
local raw = redis.call('GET', KEYS[1])
if not raw then
    return 0
end
local ok, obj = pcall(cjson.decode, raw)
if ok and obj['state'] == 'PROCESSING' and obj['lock_token'] == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


def _validate_idempotency_key(raw_key: str | None, *, required: bool) -> str | None:
    if raw_key is None or not raw_key.strip():
        if required:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                "缺少必需的 Idempotency-Key 请求头 (请传入 UUIDv4)",
            )
        return None
    cleaned = raw_key.strip()
    if not _VALID_IDEM_KEY_RE.match(cleaned):
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            "Idempotency-Key 格式非法 (需为 8~64 位字母数字/下划线/短横线或 UUIDv4)",
        )
    return cleaned


async def compute_request_hash(request: Request) -> str:
    """Compute canonical SHA-256 fingerprint of HTTP method, path, query, and body/multipart."""
    canonical_body: bytes = b""
    try:
        raw_body = await request.body()
    except RuntimeError:
        # Multipart UploadFile endpoints consume the raw ASGI stream during FastAPI form parsing.
        # Hash the cached parsed form fields and uploaded file bytes, then rewind every UploadFile.
        form = await request.form()
        parts: list[bytes] = []
        for field_name, field_val in sorted(form.multi_items(), key=lambda kv: kv[0]):
            if hasattr(field_val, "read") and hasattr(field_val, "seek"):
                file_bytes = await field_val.read()
                await field_val.seek(0)
                filename = str(getattr(field_val, "filename", "") or "")
                parts.append(f"{field_name}:{filename}:".encode() + file_bytes)
            else:
                parts.append(f"{field_name}={field_val}".encode())
        canonical_body = b"|".join(parts)
    else:
        canonical_body = raw_body
        if raw_body:
            try:
                parsed_json = json.loads(raw_body)
            except (UnicodeDecodeError, json.JSONDecodeError):
                canonical_body = raw_body
            else:
                canonical_body = json.dumps(
                    parsed_json,
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=False,
                ).encode("utf-8")

    sorted_query = "&".join(
        f"{k}={v}" for k, v in sorted(parse_qsl(request.url.query, keep_blank_values=True))
    )
    hasher = hashlib.sha256()
    hasher.update(request.method.upper().encode("ascii"))
    hasher.update(b"|")
    hasher.update(request.url.path.encode("utf-8"))
    hasher.update(b"|")
    hasher.update(sorted_query.encode("utf-8"))
    hasher.update(b"|")
    hasher.update(canonical_body)
    return hasher.hexdigest()


def _resolve_idempotency_scope(request: Request) -> str:
    """Scope Redis key by authenticated user to prevent cross-user & RULE-036 cache leaks."""
    user_ctx = getattr(request.state, "user_ctx", None) or get_active_user_ctx()
    user_id = getattr(user_ctx, "user_id", None)
    if user_id is not None:
        return f"u{user_id}"
    return "anon"


def _build_replay_response(
    record: dict[str, Any],
    request: Request,
) -> JSONResponse:
    """Re-apply RULE-036 cost stripping defensively when replaying cached JSON responses."""
    user_ctx = getattr(request.state, "user_ctx", None) or get_active_user_ctx()
    cached_body = record.get("body")
    sanitized_body = strip_sensitive_fields(cached_body, user_ctx)
    trace_id = get_trace_id()
    return JSONResponse(
        status_code=int(record.get("status_code", status.HTTP_200_OK)),
        content=sanitized_body,
        headers={
            REPLAY_HEADER: "true",
            "X-Request-Id": trace_id,
        },
    )


def _extract_json_result(
    result: Any,
    *,
    default_status_code: int = status.HTTP_200_OK,
) -> tuple[int, Any, dict[str, str], bool]:
    """Normalize FastAPI handler return value into (status_code, json_payload, headers, cacheable)."""
    if isinstance(result, JSONResponse):
        headers = {
            k: v
            for k, v in result.headers.items()
            if k.lower() not in ("content-length", "content-type")
        }
        try:
            payload = json.loads(bytes(result.body))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return result.status_code, None, headers, False
        return result.status_code, payload, headers, True

    if isinstance(result, Response):
        return result.status_code, None, {}, False

    encoded = jsonable_encoder(result, custom_encoder={Decimal: str})
    return default_status_code, encoded, {}, True


async def _eval_lua(
    redis_client: Redis,
    script: str,
    numkeys: int,
    *keys_and_args: str,
) -> Any:
    """Typed wrapper around redis-py async `eval()` to satisfy strict mypy."""
    return await cast(Awaitable[Any], redis_client.eval(script, numkeys, *keys_and_args))


def _find_request_param_name(sig: inspect.Signature) -> str | None:
    for name, param in sig.parameters.items():
        if param.annotation is Request or param.annotation == "Request" or name == "request":
            return name
    return None


def idempotent(
    api_code: str,
    *,
    required: bool = True,
    ttl_sec: int | None = None,
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[Any]]]:
    """FastAPI route decorator providing atomic Redis 24h Idempotency-Key deduplication.

    Behavior:
    - Validates `Idempotency-Key` header (`422 / 40001` if missing when `required=True` or invalid).
    - Scopes Redis key under `idem:{api_code}:u{user_id}:{key}` (or `:anon:`) to prevent
      cross-user key collisions and `RULE-036` cost-field cache leakage.
    - First concurrent caller acquires `SET NX EX` lock (`state=PROCESSING`), runs the handler,
      and caches committed `2xx` JSON responses for `ttl_sec` (default 86,400s).
    - Concurrent duplicates poll briefly with jittered backoff and replay the exact response
      with header `X-Idempotency-Replayed: true` (re-applying `RULE-036` defensively).
    - Reusing the same key with a different request payload raises `409 / 40901`.
    - Any unhandled error or non-2xx failure releases the lock atomically via Lua script.
    """

    def decorator(func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[Any]]:
        orig_sig = inspect.signature(func)
        existing_req_param = _find_request_param_name(orig_sig)
        injected_param_name = "__idem_request"

        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> Any:
            if existing_req_param is not None:
                bound = orig_sig.bind_partial(*args, **kwargs)
                request_obj = bound.arguments.get(existing_req_param)
            else:
                request_obj = kwargs.pop(injected_param_name, None)

            if not isinstance(request_obj, Request):
                raise RuntimeError(
                    f"@idempotent on {func.__name__} requires FastAPI Request injection"
                )

            idem_key = _validate_idempotency_key(
                request_obj.headers.get(IDEMPOTENCY_HEADER),
                required=required,
            )
            if idem_key is None:
                return await func(*args, **kwargs)

            settings = get_settings()
            redis_client = get_redis()
            effective_ttl = ttl_sec if ttl_sec is not None else settings.IDEMPOTENCY_TTL_SEC
            scope = _resolve_idempotency_scope(request_obj)
            redis_key = RedisKeys.idempotency_key(api_code, idem_key, scope=scope)
            request_hash = await compute_request_hash(request_obj)
            lock_token = uuid.uuid4().hex
            lock_payload = json.dumps(
                {
                    "state": "PROCESSING",
                    "lock_token": lock_token,
                    "request_hash": request_hash,
                },
                separators=(",", ":"),
            )

            deadline = time.monotonic() + settings.IDEMPOTENCY_WAIT_TIMEOUT_SEC
            backoff = 0.02

            while True:
                acquired = await redis_client.set(
                    redis_key,
                    lock_payload,
                    nx=True,
                    ex=settings.IDEMPOTENCY_LOCK_TTL_SEC,
                )
                if acquired:
                    break

                raw_existing = await redis_client.get(redis_key)
                if raw_existing is None:
                    # Previous winner just released lock after error; retry acquisition
                    if time.monotonic() >= deadline:
                        raise BizError(
                            ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                            "相同幂等键请求正在处理中，请稍后查询结果",
                            http_status=status.HTTP_409_CONFLICT,
                            data={
                                "reason": "idempotency_in_progress",
                                "idempotency_key": idem_key,
                            },
                        )
                    continue

                try:
                    existing = json.loads(raw_existing)
                except json.JSONDecodeError:
                    existing = {}

                if existing.get("request_hash") and existing["request_hash"] != request_hash:
                    raise BizError(
                        ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                        "同一 Idempotency-Key 不可用于不同请求参数",
                        http_status=status.HTTP_409_CONFLICT,
                        data={
                            "reason": "idempotency_payload_mismatch",
                            "idempotency_key": idem_key,
                        },
                    )

                if existing.get("state") == "COMPLETED":
                    return _build_replay_response(existing, request_obj)

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise BizError(
                        ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                        "相同幂等键请求正在处理中，请稍后查询结果",
                        http_status=status.HTTP_409_CONFLICT,
                        data={
                            "reason": "idempotency_in_progress",
                            "idempotency_key": idem_key,
                        },
                    )

                sleep_time = min(backoff + random.uniform(0.0, 0.015), remaining)
                await asyncio.sleep(sleep_time)
                backoff = min(backoff * 1.5, 0.12)

            # Winner path: execute route handler once and persist 2xx JSON snapshot
            try:
                result = await func(*args, **kwargs)
            except BaseException:
                await _eval_lua(redis_client, _LUA_RELEASE_SCRIPT, 1, redis_key, lock_token)
                raise

            route_obj = request_obj.scope.get("route")
            route_status = getattr(route_obj, "status_code", None)
            default_status = int(route_status) if route_status is not None else status.HTTP_200_OK
            resp_status, payload, extra_headers, cacheable = _extract_json_result(
                result,
                default_status_code=default_status,
            )
            if cacheable and 200 <= resp_status < 300:
                user_ctx = getattr(request_obj.state, "user_ctx", None) or get_active_user_ctx()
                sanitized_payload = strip_sensitive_fields(payload, user_ctx)
                completed_record = json.dumps(
                    {
                        "state": "COMPLETED",
                        "status_code": resp_status,
                        "request_hash": request_hash,
                        "body": sanitized_payload,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                await _eval_lua(
                    redis_client,
                    _LUA_COMMIT_SCRIPT,
                    1,
                    redis_key,
                    lock_token,
                    completed_record,
                    str(effective_ttl),
                )
                trace_id = get_trace_id()
                return JSONResponse(
                    status_code=resp_status,
                    content=sanitized_payload,
                    headers={
                        **extra_headers,
                        REPLAY_HEADER: "false",
                        "X-Request-Id": trace_id,
                    },
                )

            await _eval_lua(redis_client, _LUA_RELEASE_SCRIPT, 1, redis_key, lock_token)
            return result

        if existing_req_param is None:
            new_params = list(orig_sig.parameters.values())
            new_params.append(
                inspect.Parameter(
                    injected_param_name,
                    inspect.Parameter.KEYWORD_ONLY,
                    annotation=Request,
                )
            )
            wrapper.__signature__ = orig_sig.replace(parameters=new_params)  # type: ignore[attr-defined]

        return wrapper

    return decorator
