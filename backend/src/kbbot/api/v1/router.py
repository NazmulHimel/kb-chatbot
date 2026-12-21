"""Aggregate router for API version 1."""

from __future__ import annotations

from fastapi import APIRouter

from kbbot.api.v1.routers import (
    admin_insights,
    admin_knowledge,
    admin_resync,
    admin_schema,
    chat,
    documents,
    health,
    jobs,
    messages,
    sources,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(chat.router)
api_router.include_router(messages.router)
api_router.include_router(sources.router)
api_router.include_router(documents.router)
api_router.include_router(jobs.router)
api_router.include_router(admin_schema.router)
api_router.include_router(admin_knowledge.router)
api_router.include_router(admin_insights.router)
api_router.include_router(admin_resync.router)
