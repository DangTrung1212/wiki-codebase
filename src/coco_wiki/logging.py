"""Structured logging setup for the coco-wiki CLI.

structlog is configured to render to stderr in JSON when running under
the MCP server (stdout is reserved for MCP protocol bytes), and to a
human-friendly key=value renderer when running interactively.

The chosen renderer is selected via the ``LOG_FORMAT`` env var:
- ``json`` (default) -> JSONRenderer
- ``console`` -> ConsoleRenderer with colors
- anything else -> ConsoleRenderer without colors
"""

from __future__ import annotations

import logging
import os
import sys

import structlog


def setup_logging(level: str = "INFO") -> None:
    """Configure stdlib logging + structlog.

    Idempotent: calling twice is safe.
    """
    log_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(level=log_level, stream=sys.stderr, format="%(message)s")

    fmt = os.environ.get("LOG_FORMAT", "json").lower()
    renderer: object
    if fmt == "console":
        renderer = structlog.dev.ConsoleRenderer(colors=True)
    elif fmt == "json":
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=False)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )
