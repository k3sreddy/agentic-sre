"""ASGI middleware that binds request correlation context, metrics and request logs."""

from __future__ import annotations

import re
import time
import uuid
from typing import Any

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from agentic_sre.core.metrics import (
    METRIC_HTTP_DURATION,
    METRIC_HTTP_REQUESTS,
    get_metrics_registry,
)

REQUEST_ID_HEADER = "X-Request-ID"
CORRELATION_ID_HEADER = "X-Correlation-ID"
_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

logger = structlog.get_logger(__name__)


def _safe_identifier(candidate: str | None) -> str | None:
    if candidate is not None and _ID_PATTERN.fullmatch(candidate):
        return candidate
    return None


class RequestContextMiddleware:
    """Attach validated/generated request and correlation IDs to context, logs, responses."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        request_id = _safe_identifier(headers.get(REQUEST_ID_HEADER)) or str(uuid.uuid4())
        correlation_id = _safe_identifier(headers.get(CORRELATION_ID_HEADER)) or request_id

        state = scope.setdefault("state", {})
        if isinstance(state, dict):
            state["request_id"] = request_id
            state["correlation_id"] = correlation_id

        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(
            request_id=request_id,
            correlation_id=correlation_id,
            method=scope.get("method", ""),
            path=scope.get("path", ""),
        )

        started_at = time.perf_counter()
        status_code = 500

        async def send_with_headers(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                response_headers = MutableHeaders(scope=message)
                response_headers[REQUEST_ID_HEADER] = request_id
                response_headers[CORRELATION_ID_HEADER] = correlation_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            duration = time.perf_counter() - started_at
            duration_ms = round(duration * 1000, 2)
            method = str(scope.get("method", ""))
            route = scope.get("route")
            route_path = getattr(route, "path", None)
            path = str(route_path) if isinstance(route_path, str) else "unmatched"
            registry = get_metrics_registry()
            registry.increment(
                METRIC_HTTP_REQUESTS,
                "HTTP requests processed",
                {"method": method, "path": path, "status": str(status_code)},
            )
            registry.observe(
                METRIC_HTTP_DURATION,
                duration,
                "HTTP request duration in seconds",
                {"method": method, "path": path},
            )
            logger.info(
                "http.request.completed",
                status_code=status_code,
                duration_ms=duration_ms,
            )
            structlog.contextvars.clear_contextvars()

    @staticmethod
    def _request_id_from(scope: Scope) -> str:
        candidate = Headers(scope=scope).get(REQUEST_ID_HEADER)
        validated = _safe_identifier(candidate)
        return validated if validated is not None else str(uuid.uuid4())


def correlation_context(request: Any) -> dict[str, str]:
    """Return correlation identifiers bound to a Starlette request."""

    return {
        "request_id": str(getattr(request.state, "request_id", "")),
        "correlation_id": str(getattr(request.state, "correlation_id", "")),
    }
