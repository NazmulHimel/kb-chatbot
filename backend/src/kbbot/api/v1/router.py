"""Aggregate router for API version 1."""

from __future__ import annotations

from fastapi import APIRouter

from kbbot.api.v1.routers import health

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
