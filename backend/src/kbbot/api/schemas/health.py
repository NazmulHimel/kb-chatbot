"""Health endpoint schema."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Service status for probes and the admin UI."""

    status: Literal["ok", "degraded"]
    version: str
    environment: str
    llm_provider: str
    db: Literal["ok", "outdated", "error"]
