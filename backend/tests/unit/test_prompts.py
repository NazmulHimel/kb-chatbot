import pytest
from jinja2 import UndefinedError

from kbbot.prompts import available_versions, render_prompt


def test_renders_latest_version() -> None:
    assert available_versions("json_output") == [1]
    text = render_prompt("json_output", schema='{"type": "object"}')
    assert text.startswith("Respond with a single JSON object")
    assert '{"type": "object"}' in text


def test_missing_variables_fail_loudly() -> None:
    with pytest.raises(UndefinedError):
        render_prompt("json_repair")


def test_unknown_prompt_or_version() -> None:
    with pytest.raises(LookupError):
        render_prompt("nope")
    with pytest.raises(LookupError):
        render_prompt("json_output", version=99, schema="{}")
