"""Response models for health endpoints."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class HealthResponse(BaseModel):
    """Liveness response containing no dependency or secret information."""

    model_config = ConfigDict(frozen=True)

    status: Literal["ok", "degraded"] = "ok"
    service: str
    version: str


class ReadinessResponse(HealthResponse):
    """Readiness response with per-check outcomes."""

    status: Literal["ok", "degraded"] = "ok"
    checks: dict[str, Literal["ok", "unavailable"]]
