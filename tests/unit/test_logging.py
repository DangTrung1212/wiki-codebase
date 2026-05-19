"""Test logging configuration setup."""

from __future__ import annotations

import structlog

from coco_wiki.logging import setup_logging


def test_setup_logging_idempotent() -> None:
    setup_logging()
    setup_logging()  # second call must not raise


def test_setup_logging_with_console_format(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("LOG_FORMAT", "console")
    setup_logging()
    log = structlog.get_logger()
    log.info("smoke")


def test_setup_logging_with_json_format(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("LOG_FORMAT", "json")
    setup_logging()
    log = structlog.get_logger()
    log.info("smoke")
