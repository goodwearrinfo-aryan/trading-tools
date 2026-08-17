"""Logging tests."""
import io
import logging
import sys

import structlog

from src.logging_setup import configure_logging, get_logger


def test_get_logger_returns_logger():
    log = get_logger("test")
    # structlog returns a BoundLoggerLazyProxy; calling .info() resolves to BoundLogger.
    # Either shape is acceptable — we just need an object with .info/.warning/.error.
    assert hasattr(log, "info")
    assert hasattr(log, "warning")
    assert hasattr(log, "error")
    log.info("ping", n=1)  # must not raise


def test_configure_logging_is_idempotent():
    # Configure twice — should not raise or duplicate handlers
    configure_logging(level="INFO", json=False)
    configure_logging(level="INFO", json=False)
    log = get_logger("test")
    log.info("hello", foo="bar")


def test_pretty_logging_writes_to_stderr(capsys):
    configure_logging(level="INFO", json=False)
    log = get_logger("test.pretty")
    log.info("hello-pretty", key="value")
    err = capsys.readouterr().err
    assert "hello-pretty" in err
    assert "value" in err


def test_json_logging_emits_valid_json(capsys):
    configure_logging(level="INFO", json=True)
    log = get_logger("test.json")
    log.info("hello-json", count=3)
    err = capsys.readouterr().err.strip()
    import json
    parsed = json.loads(err.splitlines()[-1])
    assert parsed["event"] == "hello-json"
    assert parsed["count"] == 3


def test_log_level_filters(capsys):
    configure_logging(level="WARNING", json=False)
    log = get_logger("test.level")
    log.info("should-not-appear")
    log.warning("should-appear")
    err = capsys.readouterr().err
    assert "should-not-appear" not in err
    assert "should-appear" in err