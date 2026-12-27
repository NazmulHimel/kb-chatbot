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


def test_the_answer_prompt_forbids_promises() -> None:
    """Demo FAQ entries are replies of human agents; the bot repeated "let me check that" (14.4)."""
    assert available_versions("answer") == [1, 2]
    text = render_prompt("answer", language="English", no_answer="NO_ANSWER")
    assert "You cannot check a status" in text
    assert "reply with exactly NO_ANSWER." in text
    assert "You cannot check" not in render_prompt(
        "answer", version=1, language="English", no_answer="NO_ANSWER"
    )
