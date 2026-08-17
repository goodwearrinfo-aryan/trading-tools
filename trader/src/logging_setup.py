"""Structured logging via structlog.

Configure once at startup with `configure_logging(level, json)`.
Then `get_logger(__name__)` everywhere else.

Output goes to stderr:
  - Pretty (default): human-friendly key=value lines
  - JSON: one JSON object per line, for log aggregators
"""
from __future__ import annotations

import logging
import sys
from typing import Any

import structlog


_CONFIGURED = False


def configure_logging(level: str = "INFO", json: bool = False) -> None:
    """Configure structlog + stdlib logging. Idempotent — safe to call twice."""
    global _CONFIGURED
    log_level = getattr(logging, level.upper(), logging.INFO)

    # Stdlib root config — structlog writes through this
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stderr,
        level=log_level,
        force=True,  # clear any prior handlers (idempotent)
    )

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
    ]

    if json:
        renderer: Any = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Single stderr handler so structlog's ProcessorFormatter actually renders.
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processor=renderer,
            foreign_pre_chain=shared_processors,
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(log_level)

    _CONFIGURED = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """Return a bound logger. Auto-configures if not yet done."""
    if not _CONFIGURED:
        configure_logging()
    return structlog.get_logger(name)