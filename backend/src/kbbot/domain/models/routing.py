"""Question routing decision."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Route(StrEnum):
    """Which answer path handles a question."""

    RAG = "rag"
    SQL = "sql"
    HYBRID = "hybrid"
    CHITCHAT = "chitchat"


class Language(StrEnum):
    """Supported answer languages."""

    EN = "en"
    BN = "bn"


@dataclass(frozen=True, slots=True, kw_only=True)
class RouteDecision:
    """The router's choice for one question and why."""

    route: Route
    reason: str
    language: Language = Language.EN
