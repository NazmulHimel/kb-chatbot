"""Write the API's OpenAPI schema to backend/openapi.json.

The frontend generates its TypeScript types from this file. Run it after changing a route or
an API schema; a test fails while the file is out of date.

Usage (from backend/):
    .\\tasks.ps1 openapi
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from kbbot.core.config import Settings
from kbbot.main import create_app

TARGET = Path(__file__).resolve().parents[1] / "openapi.json"


def openapi_json() -> str:
    """The schema as text; needs no database, models or .env."""
    app = create_app(Settings(_env_file=None))  # type: ignore[call-arg]
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    TARGET.write_text(openapi_json(), encoding="utf-8", newline="\n")
    sys.stdout.write(f"Wrote {TARGET}\n")
