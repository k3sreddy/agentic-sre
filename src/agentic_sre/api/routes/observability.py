"""Metrics endpoint and same-origin dashboard shell."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse, PlainTextResponse

from agentic_sre.api.auth import require_roles
from agentic_sre.api.dashboard_html import DASHBOARD_HTML
from agentic_sre.core.metrics import get_metrics_registry
from agentic_sre.core.security import Identity

router = APIRouter(tags=["observability"])

READ_ROLES = ("viewer", "operator", "approver", "admin")
READ_DEPENDENCY = Depends(require_roles(*READ_ROLES))


@router.get("/metrics", response_class=PlainTextResponse, summary="Prometheus metrics")
def metrics(
    identity: Identity = READ_DEPENDENCY,
) -> PlainTextResponse:
    del identity
    return PlainTextResponse(
        get_metrics_registry().render(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@router.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
def dashboard() -> HTMLResponse:
    """Serve the same-origin dashboard shell; data is fetched from the API."""

    return HTMLResponse(
        DASHBOARD_HTML,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": (
                "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"
            ),
        },
    )
