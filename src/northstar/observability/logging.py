"""Loguru bindings for the runners.

The MVP uses a single structured-logging entry point. Higher tiers (metric sink,
tracer) are deferred. ``bind_run_logger`` returns a loguru logger pre-bound with
the canonical fields from ``observability.md``.
"""

from __future__ import annotations

import sys
from typing import Any

from loguru import logger

_CONFIGURED = False


def configure_logging(level: str = "INFO") -> None:
    """Install one structured stderr sink. Idempotent across imports."""
    global _CONFIGURED
    if _CONFIGURED:
        return
    logger.remove()
    logger.add(
        sys.stderr,
        level=level,
        serialize=False,
        format=(
            "<green>{time:YYYY-MM-DDTHH:mm:ssZZ}</green> "
            "<level>{level: <7}</level> "
            "<cyan>{extra[component]}</cyan> "
            "<magenta>{extra[event]}</magenta> "
            "{message} {extra}"
        ),
        enqueue=False,
    )
    _CONFIGURED = True


def bind_run_logger(
    *,
    component: str,
    event: str = "noop",
    run_id: str,
    manifest_kind: str = "",
    manifest_name: str = "",
    manifest_version: str = "",
    date: str = "",
    **extra: Any,
) -> Any:
    configure_logging()
    return logger.bind(
        component=component,
        event=event,
        run_id=run_id,
        manifest_kind=manifest_kind,
        manifest_name=manifest_name,
        manifest_version=manifest_version,
        date=date,
        **extra,
    )
