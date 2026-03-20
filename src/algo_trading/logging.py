"""Structured logging for the algo-trading system.

Provides JSON-structured logging via structlog with:
- Correlation ID generation and propagation across async contexts
- Category-based loggers (DATA, STRATEGY, ORDER, RISK, SYSTEM)
- Log rotation via stdlib RotatingFileHandler
- Console (dev) and JSON (paper/live) output formats

Usage:
    from algo_trading.logging import setup_logging, get_logger, correlation_id_var

    # Initialize once at startup
    setup_logging(settings.logging)

    # Get a category logger
    logger = get_logger("RISK")
    logger.info("risk_check_passed", symbol="AAPL", check="position_limit")

    # Set correlation ID for request tracing
    correlation_id_var.set("signal-abc123")
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
import uuid
from contextvars import ContextVar
from pathlib import Path

import structlog

from algo_trading.config.models import LogFormat, LoggingConfig

# ---------------------------------------------------------------------------
# Correlation ID context variable
# ---------------------------------------------------------------------------

correlation_id_var: ContextVar[str | None] = ContextVar("correlation_id", default=None)

# Category name constant for log filtering
CATEGORIES = frozenset({"DATA", "STRATEGY", "ORDER", "RISK", "SYSTEM"})

# Log directory relative to project root (used inside containers)
_DEFAULT_LOG_DIR = Path("logs")


def new_correlation_id() -> str:
    """Generate a new UUID4 correlation ID."""
    return str(uuid.uuid4())


# ---------------------------------------------------------------------------
# structlog processors
# ---------------------------------------------------------------------------


def _add_correlation_id(
    logger: logging.Logger, method: str, event_dict: dict[str, object]
) -> dict[str, object]:
    """Inject the current correlation ID into every log entry."""
    cid = event_dict.pop("correlation_id", None) or correlation_id_var.get()
    if cid is not None:
        event_dict["correlation_id"] = cid
    return event_dict


def _add_category(
    logger: logging.Logger, method: str, event_dict: dict[str, object]
) -> dict[str, object]:
    """Inject the log category (extracted from logger name) into the event."""
    name: str = str(event_dict.get("_logger_name", "") or "")
    # Logger names follow the pattern "algo_trading.category"
    parts = name.rsplit(".", maxsplit=1)
    category = parts[-1].upper() if parts else "SYSTEM"
    if category not in CATEGORIES:
        category = "SYSTEM"
    event_dict["category"] = category
    return event_dict


def _add_logger_name(
    logger: logging.Logger, method: str, event_dict: dict[str, object]
) -> dict[str, object]:
    """Store the stdlib logger name for downstream processors."""
    record = event_dict.get("_record")
    if isinstance(record, logging.LogRecord):
        event_dict["_logger_name"] = record.name
    return event_dict


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------


def _resolve_level(name: str) -> int:
    """Convert a level name string to its numeric value."""
    return getattr(logging, name.upper(), logging.INFO)


def setup_logging(config: LoggingConfig, *, log_dir: Path | None = None) -> None:
    """Configure structlog and stdlib logging from application config.

    Parameters
    ----------
    config:
        The validated ``LoggingConfig`` from the application settings.
    log_dir:
        Directory for log files.  Defaults to ``./logs``.
    """
    log_dir = log_dir or _DEFAULT_LOG_DIR
    log_dir.mkdir(parents=True, exist_ok=True)

    root_level = _resolve_level(config.level)
    use_json = config.format == LogFormat.JSON

    # --- stdlib root logger ---------------------------------------------------
    root_logger = logging.getLogger()
    root_logger.setLevel(root_level)

    # Remove any pre-existing handlers to avoid duplicates on hot-reload
    for h in root_logger.handlers[:]:
        root_logger.removeHandler(h)

    # Console handler (always present)
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(root_level)
    root_logger.addHandler(console_handler)

    # Rotating file handler
    log_file = log_dir / "algo_trading.log"
    file_handler = logging.handlers.RotatingFileHandler(
        filename=str(log_file),
        maxBytes=config.rotation.max_bytes,
        backupCount=config.rotation.backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(root_level)
    root_logger.addHandler(file_handler)

    # --- Per-category loggers -------------------------------------------------
    for category, level_name in config.categories.items():
        cat_logger = logging.getLogger(f"algo_trading.{category.lower()}")
        cat_logger.setLevel(_resolve_level(level_name))

    # Quiet noisy third-party loggers
    for noisy in ("uvicorn", "uvicorn.access", "uvicorn.error", "asyncio", "httpx"):
        logging.getLogger(noisy).setLevel(max(root_level, logging.WARNING))

    # --- structlog configuration ----------------------------------------------
    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        _add_logger_name,
        _add_correlation_id,
        _add_category,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
    ]

    if use_json:
        renderer: structlog.types.Processor = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    # Update handlers to use structlog's ProcessorFormatter so that stdlib
    # log records also go through structlog's processing pipeline.
    proc_formatter = structlog.stdlib.ProcessorFormatter(
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
        foreign_pre_chain=shared_processors,
    )
    for handler in root_logger.handlers:
        handler.setFormatter(proc_formatter)


def get_logger(category: str = "SYSTEM") -> structlog.stdlib.BoundLogger:
    """Return a structlog logger bound to the given category.

    Parameters
    ----------
    category:
        One of DATA, STRATEGY, ORDER, RISK, SYSTEM.
        Determines the stdlib logger name (``algo_trading.<category>``),
        which controls per-category log level filtering.
    """
    category = category.upper()
    if category not in CATEGORIES:
        category = "SYSTEM"
    return structlog.get_logger(f"algo_trading.{category.lower()}")
