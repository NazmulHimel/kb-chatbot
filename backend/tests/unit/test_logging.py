import json
import logging

import pytest
import structlog

from kbbot.core.logging import configure_logging, log_step


def test_logs_are_json_with_context(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    structlog.contextvars.bind_contextvars(request_id="r1", tenant_id="t1")
    try:
        with log_step("retrieval", hits=3):
            pass
    finally:
        structlog.contextvars.clear_contextvars()

    line = capsys.readouterr().out.strip().splitlines()[-1]
    record = json.loads(line)
    assert record["event"] == "step.completed"
    assert record["step"] == "retrieval"
    assert record["request_id"] == "r1"
    assert record["tenant_id"] == "t1"
    assert record["duration_ms"] >= 0
    logging.getLogger().handlers.clear()
