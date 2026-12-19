"""Versioned prompt templates.

Templates live next to this file as ``<name>.v<N>.md.jinja``. :func:`render_prompt` renders
the highest version unless a version is pinned, so prompt changes are reviewable diffs and
old versions stay available for evaluation runs.
"""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined

PROMPTS_DIR = Path(__file__).resolve().parent
_TEMPLATE = re.compile(r"^(?P<name>[a-z0-9_]+)\.v(?P<version>\d+)\.md\.jinja$")


@cache
def _environment() -> Environment:
    return Environment(  # noqa: S701 - prompts are plain text, not HTML
        loader=FileSystemLoader(PROMPTS_DIR),
        undefined=StrictUndefined,
        keep_trailing_newline=False,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def available_versions(name: str) -> list[int]:
    """Versions that exist for a prompt, ascending."""
    versions = [
        int(m["version"])
        for path in PROMPTS_DIR.iterdir()
        if (m := _TEMPLATE.match(path.name)) and m["name"] == name
    ]
    return sorted(versions)


def render_prompt(name: str, *, version: int | None = None, **variables: Any) -> str:
    """Render prompt ``name`` (latest version by default) with ``variables``."""
    versions = available_versions(name)
    if not versions:
        raise LookupError(f"No prompt template named {name!r}")
    chosen = version if version is not None else versions[-1]
    if chosen not in versions:
        raise LookupError(f"Prompt {name!r} has no version {chosen}")
    template = _environment().get_template(f"{name}.v{chosen}.md.jinja")
    return template.render(**variables).strip()
