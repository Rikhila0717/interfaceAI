"""structlog configuration: JSON Lines to a run's log file plus human-rendered console
output. `redact()` is wired into the shared processor chain, so it is structurally
impossible for an event to reach either renderer without passing through it first
(Constitution Principle V — redact before write, never a cleanup pass)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any

import structlog

from cua.evidence.redact import redact


def _redact_processor(
    logger: object, method_name: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    del logger, method_name
    redacted: structlog.types.EventDict = redact(dict(event_dict))
    return redacted


def configure_logging(run_log_path: Path | None = None) -> None:
    """Configure the global structlog + stdlib logging pipeline.

    Every event passes through `_redact_processor` — the sole use of `redact()` for
    logging — before it reaches either the console renderer or the JSON Lines file
    renderer. Human-rendered output always goes to stdout; if `run_log_path` is given,
    JSON Lines are also appended there (one record per line, per-run evidence directory).
    """
    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        _redact_processor,
        structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
    ]

    structlog.configure(
        processors=shared_processors,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    handlers: list[logging.Handler] = []

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.dev.ConsoleRenderer(),
            ]
        )
    )
    handlers.append(console_handler)

    if run_log_path is not None:
        run_log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(run_log_path, encoding="utf-8")
        file_handler.setFormatter(
            structlog.stdlib.ProcessorFormatter(
                processors=[
                    structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                    structlog.processors.JSONRenderer(),
                ]
            )
        )
        handlers.append(file_handler)

    root_logger = logging.getLogger()
    root_logger.handlers = handlers
    root_logger.setLevel(logging.INFO)


def get_logger(**initial_values: Any) -> structlog.stdlib.BoundLogger:
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(**initial_values)
    return logger
