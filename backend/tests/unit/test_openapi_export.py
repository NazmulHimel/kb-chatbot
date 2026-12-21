import runpy
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]


def test_the_exported_api_schema_is_current() -> None:
    script = runpy.run_path(str(BACKEND / "scripts" / "export_openapi.py"))
    stored = (BACKEND / "openapi.json").read_text(encoding="utf-8")
    message = "The API changed. Run: python scripts/export_openapi.py (or .\\tasks.ps1 openapi)"
    assert stored == script["openapi_json"](), message
