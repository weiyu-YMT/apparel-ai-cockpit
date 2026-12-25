"""Structured JSON logging and ContextVar request trace_id propagation."""

from __future__ import annotations

import json
import logging
import sys
import uuid
from contextvars import ContextVar, Token
from datetime import datetime
from zoneinfo import ZoneInfo

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

_trace_id_ctx: ContextVar[str] = ContextVar("trace_id", default="")


def generate_trace_id() -> str:
    """Generate Spec 02 compliant trace_id formatted as `req-<12 hex>`."""
    return f"req-{uuid.uuid4().hex[:12]}"


def get_trace_id() -> str:
    """Return current request trace_id or generate one on demand."""
    current = _trace_id_ctx.get()
    if current:
        return current
    generated = generate_trace_id()
    _trace_id_ctx.set(generated)
    return generated


def set_trace_id(trace_id: str) -> Token[str]:
    """Bind trace_id into current async context."""
    return _trace_id_ctx.set(trace_id)


def reset_trace_id(token: Token[str]) -> None:
    """Restore previous trace_id context token."""
    _trace_id_ctx.reset(token)


def now_shanghai_iso() -> str:
    """Return current timestamp in ISO-8601 Asia/Shanghai (+08:00) format."""
    return datetime.now(SHANGHAI_TZ).isoformat(timespec="seconds")


class JsonLogFormatter(logging.Formatter):
    """Structured JSON log formatter injecting trace_id and +08:00 timestamp."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=SHANGHAI_TZ).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "trace_id": _trace_id_ctx.get() or None,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: int = logging.INFO) -> None:
    """Configure root logger with structured JSON output on stdout."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(level)
