"""Integration test: simulate engine failure, verify watchdog detects and alerts.

This test runs the watchdog against a local HTTP server that simulates
the trading engine health endpoint. The server is toggled between healthy
and unhealthy to verify the full detection → alert pipeline.

For Docker Compose integration, run::

    docker compose up -d trading-engine watchdog
    docker compose stop trading-engine
    # Observe watchdog logs for alert within ~3 minutes
"""

from __future__ import annotations

from dataclasses import dataclass, field
from unittest.mock import patch

import pytest

from algo_trading.config.models import WatchdogConfig
from algo_trading.watchdog.service import (
    HealthCheckResult,
    WatchdogService,
    WatchdogState,
)


@dataclass
class RecordingAlerter:
    """Records alerts for assertion."""

    calls: list[dict[str, object]] = field(default_factory=list)

    async def send_emergency_alert(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, object],
    ) -> None:
        self.calls.append({"title": title, "message": message, "details": details})


@dataclass
class RecordingAlpacaClient:
    """Records emergency close calls."""

    cancel_calls: int = 0
    close_calls: int = 0

    async def cancel_all_orders(self) -> int:
        self.cancel_calls += 1
        return 0

    async def close_all_positions(self) -> int:
        self.close_calls += 1
        return 0


@pytest.mark.integration()
@pytest.mark.asyncio
async def test_watchdog_detects_engine_failure_and_alerts() -> None:
    """Simulate engine going down: watchdog should detect and fire alert."""
    config = WatchdogConfig(
        enabled=True,
        health_check_url="http://localhost:9999/health/ready",
        check_interval_seconds=10,
        failure_threshold=3,
        request_timeout_seconds=2,
        emergency_close_enabled=True,
        check_outside_market_hours=True,
    )

    alerter = RecordingAlerter()
    alpaca = RecordingAlpacaClient()
    watchdog = WatchdogService(
        config=config,
        alerter=alerter,
        alpaca_client=alpaca,
    )

    # Simulate: 2 healthy checks, then 3 unhealthy (engine goes down)
    health_sequence = [
        HealthCheckResult.HEALTHY,
        HealthCheckResult.HEALTHY,
        HealthCheckResult.UNHEALTHY,
        HealthCheckResult.UNHEALTHY,
        HealthCheckResult.UNHEALTHY,
    ]
    call_count = 0

    async def mock_check_health() -> HealthCheckResult:
        nonlocal call_count
        result = health_sequence[min(call_count, len(health_sequence) - 1)]
        call_count += 1
        return result

    with patch.object(watchdog, "check_health", side_effect=mock_check_health):
        for _ in range(5):
            await watchdog._run_check()

    # Verify: alert fired after 3 consecutive failures
    assert len(alerter.calls) == 1
    assert "UNRESPONSIVE" in alerter.calls[0]["title"]
    assert watchdog.status().alerts_sent == 1
    assert watchdog.status().consecutive_failures == 3

    # Verify: emergency close was triggered
    assert alpaca.cancel_calls == 1
    assert alpaca.close_calls == 1


@pytest.mark.integration()
@pytest.mark.asyncio
async def test_watchdog_detects_recovery_after_failure() -> None:
    """After alerting, watchdog should detect engine recovery."""
    config = WatchdogConfig(
        enabled=True,
        health_check_url="http://localhost:9999/health/ready",
        check_interval_seconds=10,
        failure_threshold=2,
        request_timeout_seconds=2,
        check_outside_market_hours=True,
    )

    alerter = RecordingAlerter()
    watchdog = WatchdogService(config=config, alerter=alerter)

    # Simulate: 2 failures (triggers alert), then recovery
    health_sequence = [
        HealthCheckResult.UNHEALTHY,
        HealthCheckResult.UNHEALTHY,
        HealthCheckResult.HEALTHY,
    ]
    call_count = 0

    async def mock_check_health() -> HealthCheckResult:
        nonlocal call_count
        result = health_sequence[min(call_count, len(health_sequence) - 1)]
        call_count += 1
        return result

    with patch.object(watchdog, "check_health", side_effect=mock_check_health):
        for _ in range(3):
            await watchdog._run_check()

    # Alert was sent
    assert len(alerter.calls) == 1

    # Recovery detected
    assert watchdog.status().consecutive_failures == 0
    assert watchdog.status().state == WatchdogState.MONITORING
    assert watchdog.status().last_healthy_time is not None


@pytest.mark.integration()
@pytest.mark.asyncio
async def test_watchdog_full_cycle_with_http_server() -> None:
    """End-to-end: real HTTP server simulating engine health endpoint."""
    from aiohttp import web

    # Start a fake health endpoint
    healthy = True

    async def handle_health(request: web.Request) -> web.Response:
        if healthy:
            return web.json_response({"status": "ready"})
        return web.json_response({"status": "degraded"}, status=200)

    app = web.Application()
    app.router.add_get("/health/ready", handle_health)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 18765)
    await site.start()

    try:
        config = WatchdogConfig(
            enabled=True,
            health_check_url="http://127.0.0.1:18765/health/ready",
            check_interval_seconds=10,
            failure_threshold=2,
            request_timeout_seconds=5,
            check_outside_market_hours=True,
        )
        alerter = RecordingAlerter()
        watchdog = WatchdogService(config=config, alerter=alerter)

        # Check 1: healthy
        await watchdog._run_check()
        assert watchdog.status().consecutive_failures == 0
        assert watchdog.status().last_check_result == HealthCheckResult.HEALTHY

        # Simulate engine failure
        healthy = False

        # Checks 2-3: unhealthy (threshold=2)
        await watchdog._run_check()
        assert watchdog.status().consecutive_failures == 1
        await watchdog._run_check()
        assert watchdog.status().consecutive_failures == 2

        # Alert should have fired
        assert len(alerter.calls) == 1

        # Simulate recovery
        healthy = True
        await watchdog._run_check()
        assert watchdog.status().consecutive_failures == 0

    finally:
        await runner.cleanup()


@pytest.mark.integration()
@pytest.mark.asyncio
async def test_watchdog_handles_server_down() -> None:
    """Watchdog handles connection refused (server completely down)."""
    config = WatchdogConfig(
        enabled=True,
        health_check_url="http://127.0.0.1:19999/health/ready",  # Nothing listening
        check_interval_seconds=10,
        failure_threshold=2,
        request_timeout_seconds=2,
        check_outside_market_hours=True,
    )
    alerter = RecordingAlerter()
    watchdog = WatchdogService(config=config, alerter=alerter)

    # Two checks against a dead port
    await watchdog._run_check()
    await watchdog._run_check()

    assert watchdog.status().consecutive_failures == 2
    assert len(alerter.calls) == 1
    assert watchdog.status().last_check_result == HealthCheckResult.ERROR
