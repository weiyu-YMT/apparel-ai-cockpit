"""Dual-channel external adapter base primitives (Spec 07 SW-006: EXCEL_FALLBACK + OPEN_API)."""

from __future__ import annotations

from typing import Literal

ExternalAdapterMode = Literal["EXCEL_FALLBACK", "OPEN_API", "DUAL_CHANNEL"]

_PLACEHOLDER_PREFIXES: tuple[str, ...] = (
    "your_",
    "replace_",
    "changeme",
    "placeholder",
    "dummy",
    "example",
)


class AdapterError(RuntimeError):
    """Base error raised by external integration drivers (ERP/WMS/Ecom)."""


class AdapterTimeoutError(AdapterError):
    """Raised when an external OpenAPI driver exceeds its configured timeout."""


class AdapterUpstreamError(AdapterError):
    """Raised when an external OpenAPI driver returns a non-2xx or malformed response."""


def is_endpoint_configured(base_url: str | None) -> bool:
    """Return True only if a real, non-placeholder external HTTP endpoint is configured."""
    if not base_url:
        return False
    cleaned = base_url.strip()
    if not cleaned:
        return False
    lowered = cleaned.lower()
    if not (lowered.startswith("http://") or lowered.startswith("https://")):
        return False
    if "example.com" in lowered:
        return False
    return not any(lowered.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES)
