"""Aggregate router for API version 1.

Every route is in one of three groups. A new router has to be placed in one, and the test
that walks all routes fails if a route is open that should not be.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from kbbot.api.deps import require_admin, require_user
from kbbot.api.v1.routers import (
    admin_conversations,
    admin_insights,
    admin_knowledge,
    admin_resync,
    admin_schema,
    admin_widget_keys,
    auth,
    chat,
    documents,
    health,
    jobs,
    messages,
    sources,
    widget,
)

# No login: the health check, logging in itself (/auth/me checks the token by itself), and
# the widget, which shows a public key for a short-lived visitor token.
public = APIRouter()
public.include_router(health.router)
public.include_router(auth.router)
public.include_router(widget.router)

# Any login, and widget visitors (users without shop data unless their key allows it).
users = APIRouter(dependencies=[Depends(require_user)])
users.include_router(chat.router)
users.include_router(messages.router)

# Admin login.
admins = APIRouter(dependencies=[Depends(require_admin)])
admins.include_router(sources.router)
admins.include_router(documents.router)
admins.include_router(jobs.router)
admins.include_router(admin_schema.router)
admins.include_router(admin_knowledge.router)
admins.include_router(admin_insights.router)
admins.include_router(admin_conversations.router)
admins.include_router(admin_resync.router)
admins.include_router(admin_widget_keys.router)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(public)
api_router.include_router(users)
api_router.include_router(admins)
