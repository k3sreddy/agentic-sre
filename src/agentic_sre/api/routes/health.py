"""Health and readiness routes."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request, Response

from agentic_sre import __version__
from agentic_sre.api.schemas.health import HealthResponse, ReadinessResponse
from agentic_sre.core.config import Settings

router = APIRouter(prefix="/health", tags=["health"])

_IN_MEMORY_SQLITE = ("sqlite://", "sqlite:///:memory:")


def _settings(request: Request) -> Settings:
    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("Application settings are not configured")
    return settings


@router.get("", response_model=HealthResponse, summary="Service health")
async def health(request: Request) -> HealthResponse:
    """Report sanitized service health at the router root path."""

    settings = _settings(request)
    return HealthResponse(service=settings.app_name, version=__version__)


@router.get("/live", response_model=HealthResponse, summary="Liveness probe")
async def liveness(request: Request) -> HealthResponse:
    """Report that the API process is running and able to serve requests."""

    settings = _settings(request)
    return HealthResponse(service=settings.app_name, version=__version__)


def _redis_ready(url: str) -> bool:
    try:
        import redis

        client = redis.Redis.from_url(url, socket_timeout=1.0, socket_connect_timeout=1.0)
        try:
            return bool(client.ping())
        finally:
            client.close()
    except Exception:
        return False


@router.get("/ready", response_model=ReadinessResponse, summary="Readiness probe")
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    """Report readiness including configured persistent dependencies."""

    settings = _settings(request)
    checks: dict[str, Literal["ok", "unavailable"]] = {"application": "ok"}

    if settings.database_url not in _IN_MEMORY_SQLITE:
        db = getattr(request.app.state, "db", None)
        checks["database"] = "ok" if (db is not None and db.ping()) else "unavailable"
    if settings.redis_url:
        checks["redis"] = "ok" if _redis_ready(settings.redis_url) else "unavailable"

    degraded = any(value != "ok" for value in checks.values())
    if degraded:
        response.status_code = 503
    return ReadinessResponse(
        service=settings.app_name,
        version=__version__,
        status="degraded" if degraded else "ok",
        checks=checks,
    )
