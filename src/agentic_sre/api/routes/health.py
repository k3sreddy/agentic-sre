"""Health and readiness routes."""

from fastapi import APIRouter, Request

from agentic_sre import __version__
from agentic_sre.api.schemas.health import HealthResponse, ReadinessResponse
from agentic_sre.core.config import Settings

router = APIRouter(prefix="/health", tags=["health"])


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


@router.get("/ready", response_model=ReadinessResponse, summary="Readiness probe")
async def readiness(request: Request) -> ReadinessResponse:
    """Report readiness. Phase 1 has no external dependencies to verify."""

    settings = _settings(request)
    return ReadinessResponse(
        service=settings.app_name,
        version=__version__,
        checks={"application": "ok"},
    )
