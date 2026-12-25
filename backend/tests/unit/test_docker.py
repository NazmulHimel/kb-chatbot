"""Rules of the Docker setup that are easy to break without noticing. Needs no Docker."""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from importlib.metadata import version
from typing import Any

import pytest
import yaml
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from kbbot.core.config import BACKEND_DIR, PROJECT_ROOT

COMPOSE: dict[str, Any] = yaml.safe_load(
    (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
)
SERVICES = COMPOSE["services"]


def test_only_the_frontend_is_reachable_and_only_from_this_pc() -> None:
    """The backend believes X-Forwarded-For from anyone, so nobody else may reach it."""
    assert "ports" not in SERVICES["backend"]
    assert "ports" not in SERVICES["ollama"]
    assert SERVICES["frontend"]["ports"]
    assert all(port.startswith("127.0.0.1:") for port in SERVICES["frontend"]["ports"])
    assert all("network_mode" not in service for service in SERVICES.values())


def test_the_data_survives_a_new_container() -> None:
    backend = SERVICES["backend"]
    assert "data:/app/data" in backend["volumes"]
    assert "models:/models" in backend["volumes"]
    environment = backend["environment"]
    for name in ("DB__SHOP_DB_PATH", "VECTOR__SQLITE_PATH", "INGESTION__UPLOAD_DIR"):
        assert environment[f"KBBOT_{name}"].startswith("/app/data/")
    assert environment["KBBOT_DB__APP_DB_URL"].endswith(":////app/data/app.db")
    assert environment["HF_HOME"] == "/models"


def test_the_frontend_gets_no_secrets() -> None:
    assert "env_file" not in SERVICES["frontend"]
    assert list(SERVICES["frontend"]["environment"]) == ["KBBOT_API_URL"]


def test_scanned_pdfs_can_be_read() -> None:
    """Without onnxruntime docling takes an OCR engine that cannot load its models."""
    assert "onnxruntime" in constraints()
    dockerfile = (BACKEND_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "RUN --network=none python check_ocr.py" in dockerfile


def test_the_scripts_have_linux_line_ends() -> None:
    scripts = list((BACKEND_DIR / "docker").glob("*.sh"))
    assert len(scripts) == 2
    assert all(b"\r" not in script.read_bytes() for script in scripts)


def test_the_backend_is_one_process() -> None:
    start = (BACKEND_DIR / "docker" / "start.sh").read_text(encoding="utf-8")
    assert "--workers 1 " in start
    assert start.index("alembic upgrade head") < start.index("exec python -m uvicorn")


@pytest.mark.parametrize("folder", ["backend", "frontend"])
def test_the_images_do_not_run_as_root(folder: str) -> None:
    lines = (PROJECT_ROOT / folder / "Dockerfile").read_text(encoding="utf-8").splitlines()
    last_stage = lines[max(i for i, line in enumerate(lines) if line.startswith("FROM ")) :]
    users = [line for line in last_stage if line.startswith("USER ")]
    assert users
    assert users[-1] not in ("USER root", "USER 0")


def constraints() -> dict[str, str]:
    text = (BACKEND_DIR / "constraints.txt").read_text(encoding="utf-8")
    return {
        canonicalize_name(name): number
        for name, number in re.findall(r"^([\w.-]+)==(\S+)$", text, re.MULTILINE)
    }


def test_the_image_installs_the_wanted_packages_in_the_tested_versions() -> None:
    printed = subprocess.run(  # noqa: S603 - our own script
        [
            sys.executable,
            str(BACKEND_DIR / "docker" / "requirements.py"),
            str(BACKEND_DIR / "pyproject.toml"),
            "ml",
            "data",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    project = tomllib.loads((BACKEND_DIR / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert set(project["dependencies"]) < set(printed)

    pinned = constraints()
    for requirement in map(Requirement, printed):
        name = canonicalize_name(requirement.name)
        assert name in pinned, f"{name} is missing in constraints.txt"
        assert requirement.specifier.contains(pinned[name]), f"{name} is too old or too new"


def test_the_tested_versions_are_those_installed_here() -> None:
    """After an update, renew constraints.txt (its header says how)."""
    pinned = constraints()
    for name in ("fastapi", "pydantic", "sqlalchemy", "sqlglot", "sqlite-vec", "openai"):
        assert pinned[name] == version(name)
