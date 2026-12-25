"""README.md, .env.example and the decision records must fit the code."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from kbbot.core.config import PROJECT_ROOT, Settings

README = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
ENV_EXAMPLE = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
ADRS = sorted((PROJECT_ROOT / "docs" / "adr").glob("*.md"))

# Read by the frontend or by docker-compose.yml, not by the backend's settings.
OTHERS = {"HF_HOME", "KBBOT_API_URL", "KBBOT_WEB_PORT", "KBBOT_DOCKER_OLLAMA_URL"}


def defaults() -> dict[str, Any]:
    """Every setting of the backend with its default, by the name of its variable."""
    found: dict[str, Any] = {}
    for group, info in Settings.model_fields.items():
        if isinstance(info.annotation, type) and issubclass(info.annotation, BaseModel):
            for field, value in info.annotation():
                found[f"KBBOT_{group}__{field}".upper()] = value
    return found


def as_text(value: Any) -> str:
    """A default as the table shows it: paths from the project folder, nothing as "empty"."""
    if value is None or value == []:
        return "empty"
    if isinstance(value, bool | list):
        return json.dumps(value)
    if isinstance(value, Path):
        value = value.as_posix()
    return str(value).replace(f"{PROJECT_ROOT.as_posix()}/", "")


def table() -> dict[str, str]:
    rows = re.findall(r"^\| `([A-Z_]+)` \| (.+?) \| .+ \|$", README, re.MULTILINE)
    assert len(rows) == len({name for name, _ in rows}), "a setting is listed twice"
    return {name: default.strip("`") for name, default in rows}


def test_the_readme_lists_every_setting_with_its_default() -> None:
    listed = table()
    assert set(listed) >= OTHERS
    documented = {name: value for name, value in listed.items() if name not in OTHERS}
    assert documented == {name: as_text(value) for name, value in defaults().items()}


def test_the_env_example_names_every_setting_and_no_other() -> None:
    names = set(re.findall(r"^(?:# )?([A-Z_]+)=", ENV_EXAMPLE, re.MULTILINE))
    assert names == {*defaults(), "HF_HOME"}


def test_the_env_example_changes_no_default(tmp_path: Path) -> None:
    file = tmp_path / ".env"
    file.write_text(ENV_EXAMPLE, encoding="utf-8")
    example = Settings(_env_file=file)  # type: ignore[call-arg]
    default = Settings(_env_file=None)  # type: ignore[call-arg]
    assert example.model_dump(exclude={"hf_home"}) == default.model_dump(exclude={"hf_home"})


def anchors(markdown: str) -> set[str]:
    """The addresses GitHub gives the headings."""
    headings = re.findall(r"^#+ (.+)$", re.sub(r"```.*?```", "", markdown, flags=re.S), re.M)
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in headings}


@pytest.mark.parametrize("file", [PROJECT_ROOT / "README.md", *ADRS], ids=lambda f: f.name)
def test_links_lead_somewhere(file: Path) -> None:
    text = file.read_text(encoding="utf-8")
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if target.startswith(("http://", "https://")):
            continue
        path, _, anchor = target.partition("#")
        goal = (file.parent / path) if path else file
        assert goal.exists(), target
        if anchor:
            assert anchor in anchors(goal.read_text(encoding="utf-8")), target


def test_the_readme_lists_every_decision() -> None:
    assert len(ADRS) >= 6
    assert [a.name for a in ADRS if f"docs/adr/{a.name}" not in README] == []


def test_scripts_named_in_the_readme_exist() -> None:
    scripts = set(re.findall(r"scripts[\\/](\w+\.py)", README))
    assert scripts
    assert [s for s in scripts if not (PROJECT_ROOT / "backend" / "scripts" / s).exists()] == []
