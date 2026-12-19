"""Send one short prompt to the configured LLM to check the API key and model work.

Usage (from backend/):  .\\.venv\\Scripts\\python.exe scripts\\check_llm.py
The API key is read from .env and never printed.
"""

from __future__ import annotations

import asyncio
import sys

from kbbot.core.config import get_settings
from kbbot.core.container import build_llm
from kbbot.core.errors import DomainError
from kbbot.domain.models import LLMMessage


async def main() -> int:
    settings = get_settings()
    if settings.llm.provider == "groq" and settings.llm.api_key is None:
        sys.stdout.write("KBBOT_LLM__API_KEY is empty in .env\n")
        return 1
    llm = build_llm(settings)
    try:
        result = await llm.complete(
            [LLMMessage("user", "Reply with exactly: KB Chatbot is connected.")], max_tokens=200
        )
    except DomainError as exc:
        sys.stdout.write(f"FAILED: {type(exc).__name__}: {exc.message}\n")
        return 1
    sys.stdout.write(
        f"OK provider={settings.llm.provider} model={result.model} "
        f"tokens={result.usage.total_tokens}\nanswer: {result.text}\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
