"""Unit tests for the structured logging module (Epic 0.4)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from algo_trading.config.models import LogFormat, LoggingConfig, LogRotationConfig
from algo_trading.logging import (
    CATEGORIES,
    _add_category,
    _add_correlation_id,
    correlation_id_var,
    get_logger,
    new_correlation_id,
    setup_logging,
)


class TestCorrelationId:
    """Tests for correlation ID generation and propagation."""

    def test_new_correlation_id_returns_uuid4_string(self) -> None:
        cid = new_correlation_id()
        assert isinstance(cid, str)
        assert len(cid) == 36  # UUID4 format: 8-4-4-4-12
        assert cid.count("-") == 4

    def test_new_correlation_id_unique(self) -> None:
        ids = {new_correlation_id() for _ in range(100)}
        assert len(ids) == 100

    def test_correlation_id_var_default_is_none(self) -> None:
        # Reset to default
        token = correlation_id_var.set(None)
        assert correlation_id_var.get() is None
        correlation_id_var.reset(token)

    def test_correlation_id_var_set_and_get(self) -> None:
        token = correlation_id_var.set("test-id-123")
        assert correlation_id_var.get() == "test-id-123"
        correlation_id_var.reset(token)

    def test_add_correlation_id_from_contextvar(self) -> None:
        token = correlation_id_var.set("ctx-id")
        event_dict: dict = {"event": "test"}
        result = _add_correlation_id(None, "info", event_dict)
        assert result["correlation_id"] == "ctx-id"
        correlation_id_var.reset(token)

    def test_add_correlation_id_explicit_overrides_contextvar(self) -> None:
        token = correlation_id_var.set("ctx-id")
        event_dict: dict = {"event": "test", "correlation_id": "explicit-id"}
        result = _add_correlation_id(None, "info", event_dict)
        assert result["correlation_id"] == "explicit-id"
        correlation_id_var.reset(token)

    def test_add_correlation_id_absent_when_not_set(self) -> None:
        token = correlation_id_var.set(None)
        event_dict: dict = {"event": "test"}
        result = _add_correlation_id(None, "info", event_dict)
        assert "correlation_id" not in result
        correlation_id_var.reset(token)


class TestCategories:
    """Tests for log categories."""

    def test_all_categories_defined(self) -> None:
        expected = {"DATA", "STRATEGY", "ORDER", "RISK", "SYSTEM"}
        assert CATEGORIES == expected

    def test_add_category_from_logger_name(self) -> None:
        event_dict: dict = {"_logger_name": "algo_trading.risk"}
        result = _add_category(None, "info", event_dict)
        assert result["category"] == "RISK"

    def test_add_category_unknown_falls_back_to_system(self) -> None:
        event_dict: dict = {"_logger_name": "algo_trading.unknown"}
        result = _add_category(None, "info", event_dict)
        assert result["category"] == "SYSTEM"

    def test_add_category_empty_name_falls_back_to_system(self) -> None:
        event_dict: dict = {"_logger_name": ""}
        result = _add_category(None, "info", event_dict)
        assert result["category"] == "SYSTEM"

    def test_get_logger_returns_structlog_logger(self) -> None:
        log = get_logger("DATA")
        # Before setup, returns a lazy proxy; after setup, returns BoundLogger.
        # Both are usable structlog loggers.
        assert hasattr(log, "info")
        assert hasattr(log, "warning")
        assert hasattr(log, "error")

    def test_get_logger_invalid_category_falls_back_to_system(self) -> None:
        log = get_logger("INVALID")
        # Should not raise, falls back to SYSTEM
        assert log is not None


class TestSetupLogging:
    """Tests for the logging setup."""

    def test_setup_json_format(self, tmp_path: Path) -> None:
        config = LoggingConfig(
            level="DEBUG",
            format=LogFormat.JSON,
            rotation=LogRotationConfig(max_bytes=1048576, backup_count=2),
        )
        setup_logging(config, log_dir=tmp_path)

        log = get_logger("SYSTEM")
        log.info("test_event", key="value")

        # Verify log file was created
        log_file = tmp_path / "algo_trading.log"
        assert log_file.exists()

        # Verify JSON output is parseable
        content = log_file.read_text().strip()
        assert content  # not empty
        last_line = content.split("\n")[-1]
        parsed = json.loads(last_line)
        assert parsed["event"] == "test_event"
        assert parsed["key"] == "value"
        assert parsed["level"] == "info"
        assert "timestamp" in parsed
        assert parsed["category"] == "SYSTEM"

    def test_setup_console_format(self, tmp_path: Path) -> None:
        config = LoggingConfig(
            level="INFO",
            format=LogFormat.CONSOLE,
        )
        setup_logging(config, log_dir=tmp_path)

        log = get_logger("DATA")
        log.info("console_test")

        log_file = tmp_path / "algo_trading.log"
        assert log_file.exists()
        content = log_file.read_text()
        assert "console_test" in content

    def test_per_category_log_levels(self, tmp_path: Path) -> None:
        config = LoggingConfig(
            level="WARNING",
            format=LogFormat.JSON,
            categories={
                "DATA": "DEBUG",
                "STRATEGY": "INFO",
                "ORDER": "WARNING",
                "RISK": "ERROR",
                "SYSTEM": "WARNING",
            },
        )
        setup_logging(config, log_dir=tmp_path)

        # Verify each category logger has the correct level
        assert logging.getLogger("algo_trading.data").level == logging.DEBUG
        assert logging.getLogger("algo_trading.strategy").level == logging.INFO
        assert logging.getLogger("algo_trading.order").level == logging.WARNING
        assert logging.getLogger("algo_trading.risk").level == logging.ERROR
        assert logging.getLogger("algo_trading.system").level == logging.WARNING

    def test_log_rotation_config_applied(self, tmp_path: Path) -> None:
        config = LoggingConfig(
            level="INFO",
            format=LogFormat.JSON,
            rotation=LogRotationConfig(max_bytes=2097152, backup_count=3),
        )
        setup_logging(config, log_dir=tmp_path)

        root = logging.getLogger()
        rotating_handlers = [
            h for h in root.handlers if isinstance(h, logging.handlers.RotatingFileHandler)
        ]
        assert len(rotating_handlers) == 1
        rh = rotating_handlers[0]
        assert rh.maxBytes == 2097152
        assert rh.backupCount == 3

    def test_log_dir_created_if_missing(self, tmp_path: Path) -> None:
        log_dir = tmp_path / "subdir" / "logs"
        config = LoggingConfig(level="INFO", format=LogFormat.JSON)
        setup_logging(config, log_dir=log_dir)
        assert log_dir.exists()

    def test_noisy_loggers_quieted(self, tmp_path: Path) -> None:
        config = LoggingConfig(level="INFO", format=LogFormat.JSON)
        setup_logging(config, log_dir=tmp_path)

        for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "asyncio"):
            assert logging.getLogger(name).level >= logging.WARNING

    def test_correlation_id_in_json_output(self, tmp_path: Path) -> None:
        config = LoggingConfig(level="DEBUG", format=LogFormat.JSON)
        setup_logging(config, log_dir=tmp_path)

        token = correlation_id_var.set("corr-abc-123")
        log = get_logger("ORDER")
        log.info("order_submitted", symbol="AAPL")
        correlation_id_var.reset(token)

        log_file = tmp_path / "algo_trading.log"
        content = log_file.read_text().strip()
        last_line = content.split("\n")[-1]
        parsed = json.loads(last_line)
        assert parsed["correlation_id"] == "corr-abc-123"
        assert parsed["symbol"] == "AAPL"

    def test_jq_queryable_output(self, tmp_path: Path) -> None:
        """Verify JSON logs can be queried with jq (valid JSON lines)."""
        config = LoggingConfig(level="DEBUG", format=LogFormat.JSON)
        setup_logging(config, log_dir=tmp_path)

        log = get_logger("RISK")
        log.info("risk_check", check="position_limit", passed=True)
        log.warning("risk_warning", check="daily_loss", remaining="500.00")

        log_file = tmp_path / "algo_trading.log"
        lines = log_file.read_text().strip().split("\n")

        # Every line must be valid JSON
        for line in lines:
            if line.strip():
                parsed = json.loads(line)
                assert "event" in parsed
                assert "level" in parsed
                assert "timestamp" in parsed
                assert "category" in parsed

    def test_setup_idempotent_no_duplicate_handlers(self, tmp_path: Path) -> None:
        config = LoggingConfig(level="INFO", format=LogFormat.JSON)
        setup_logging(config, log_dir=tmp_path)
        setup_logging(config, log_dir=tmp_path)

        root = logging.getLogger()
        # Should have exactly 2 handlers: console + file
        assert len(root.handlers) == 2
