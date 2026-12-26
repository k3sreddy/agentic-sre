"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from agentic_sre import __version__
from agentic_sre.api.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from agentic_sre.api.routes import health
from agentic_sre.core.config import Settings, get_settings
from agentic_sre.core.logging import configure_logging

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Log application lifecycle events."""

    settings = getattr(app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("Application settings are not configured")

    logger.info(
        "application.startup",
        service=settings.app_name,
        environment=settings.environment,
        version=__version__,
    )
    try:
        yield
    finally:
        logger.info("application.shutdown", service=settings.app_name)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create a configured FastAPI application instance."""

    resolved_settings = settings if settings is not None else get_settings()
    configure_logging(resolved_settings.log_level, json_logs=resolved_settings.log_json)

    docs_enabled = resolved_settings.docs_enabled
    app = FastAPI(
        title="Agentic SRE API",
        description="Autonomous Kubernetes investigation and controlled remediation platform.",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.settings = resolved_settings
    app.add_middleware(RequestContextMiddleware)
    app.include_router(health.router)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        raw_request_id = getattr(request.state, "request_id", None)
        request_id = raw_request_id if isinstance(raw_request_id, str) else None
        logger.error(
            "http.request.unhandled_exception",
            exc_info=(type(exc), exc, exc.__traceback__),
            exception_type=type(exc).__name__,
            request_id=request_id,
        )
        headers = {REQUEST_ID_HEADER: request_id} if request_id is not None else None
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "An unexpected error occurred.",
                    "request_id": request_id,
                }
            },
            headers=headers,
        )

    return app
