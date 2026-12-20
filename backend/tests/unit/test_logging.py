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


def test_personal_data_is_masked_in_every_log_line(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    structlog.contextvars.bind_contextvars(request_id="r1", tenant_id="t1")
    try:
        log = structlog.get_logger("test")
        log.info(
            "chat.question",
            question="My phone is 01712345678, mail rahim@example.com",
            history=["card 4111 1111 1111 1111"],
            meta={"note": "+44 20 7946 0958"},
            rows=3,
        )
        logging.getLogger("stdlib").warning("from %s", "x@y.com")
        try:
            raise ValueError("bad email z@z.org")
        except ValueError:
            log.exception("failed")
    finally:
        structlog.contextvars.clear_contextvars()

    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.strip().splitlines()[-3:]]
    assert lines[0]["question"] == "My phone is [phone], mail [email]"
    assert lines[0]["history"] == ["card [card]"]
    assert lines[0]["meta"] == {"note": "[phone]"}
    assert lines[0]["rows"] == 3
    assert lines[0]["request_id"] == "r1"
    assert lines[1]["event"] == "from [email]"
    assert "[email]" in lines[2]["exception"]
    for secret in ("01712345678", "rahim@example.com", "4111", "x@y.com", "z@z.org"):
        assert secret not in out
    logging.getLogger().handlers.clear()
