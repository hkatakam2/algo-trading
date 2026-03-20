"""E2E paper trading day run and verification.

These tests are intentionally skipped unless explicitly enabled via env vars,
because they require live Alpaca paper trading credentials and a long runtime.
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from algo_trading.config.models import (
    AlpacaConfig,
    BrokerConfig,
    Environment,
    Settings,
    StrategyConfig,
    SymbolsConfig,
    TradingConfig,
)
from algo_trading.system.engine import TradingEngine

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

_MIN_TRADING_DAY_SECONDS = 60 * 60 * 6.5  # 6.5 hours


def _has_alpaca_credentials() -> bool:
    return bool(os.environ.get("ALPACA_API_KEY") and os.environ.get("ALPACA_API_SECRET"))


def _skip_if_no_credentials() -> None:
    if not _has_alpaca_credentials():
        pytest.skip("Alpaca API credentials not set (ALPACA_API_KEY, ALPACA_API_SECRET)")


def _get_duration_seconds() -> int:
    try:
        return int(os.environ.get("E2E_PAPER_TRADING_DURATION_SECONDS", "0"))
    except ValueError:
        return 0


@pytest.mark.asyncio()
async def test_paper_trading_full_day_run(tmp_path) -> None:
    _skip_if_no_credentials()

    duration = _get_duration_seconds()
    if duration < _MIN_TRADING_DAY_SECONDS:
        pytest.skip(
            "Set E2E_PAPER_TRADING_DURATION_SECONDS to >= 23400 (6.5h) "
            "to run a full trading day."
        )

    report_path = os.environ.get("E2E_PAPER_TRADING_REPORT_PATH")
    report_file = Path(report_path) if report_path else tmp_path / "paper_trading_report.json"

    settings = Settings(
        env=Environment.PAPER,
        symbols=SymbolsConfig(watchlist=["AAPL"]),
        trading=TradingConfig(enabled=True),
        broker=BrokerConfig(primary="alpaca", alpaca=AlpacaConfig()),
        strategy=StrategyConfig(plugins={}),
    )

    engine = TradingEngine(settings)
    await engine.start()

    started_at = datetime.now(tz=UTC)
    try:
        await engine.boot()
        if not engine.is_running:
            pytest.skip("Trading engine failed to boot; check broker connectivity.")
        await asyncio.sleep(duration)
        reconciliation = await engine._reconciler.reconcile(reason="e2e_full_day")
    finally:
        await engine.stop()

    ended_at = datetime.now(tz=UTC)
    report = {
        "started_at": started_at.isoformat(),
        "ended_at": ended_at.isoformat(),
        "duration_seconds": duration,
        "order_count": len(engine._order_manager.order_book.all_orders()),
        "open_order_count": len(engine._order_manager.order_book.open_orders()),
        "kill_switch_active": engine.kill_switch.is_active,
        "reconciliation_ok": reconciliation.ok,
        "discrepancy_count": len(reconciliation.discrepancies),
        "position_count": len(engine._order_manager.position_tracker.all_positions()),
        "risk_rejections": getattr(engine, "_risk_rejection_count", 0),
    }
    report_file.write_text(json.dumps(report, indent=2))

    assert report_file.exists()


def test_paper_trading_results_match_expected_behavior() -> None:
    report_path = os.environ.get("E2E_PAPER_TRADING_REPORT_PATH")
    if not report_path:
        pytest.skip("E2E_PAPER_TRADING_REPORT_PATH not set; no report to validate.")

    report_file = Path(report_path)
    if not report_file.exists():
        pytest.skip("Paper trading report file not found.")

    report = json.loads(report_file.read_text())

    assert report["duration_seconds"] >= _MIN_TRADING_DAY_SECONDS
    assert report["reconciliation_ok"] is True
    assert report["discrepancy_count"] == 0
    assert report["kill_switch_active"] is False

    # Verify no orphan open orders after market close
    assert report["open_order_count"] == 0, "Open orders should be zero after market close"

    # Kill switch should not have fired during normal trading
    assert (
        report["kill_switch_active"] is False
    ), "Kill switch should not be active after normal trading day"
