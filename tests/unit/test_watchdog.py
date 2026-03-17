"""Unit tests for WatchdogService."""

from __future__ import annotations

from dataclasses import dataclass, field
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from algo_trading.config.models import WatchdogConfig
from algo_trading.watchdog.service import (
    HealthCheckResult,
    WatchdogService,
    WatchdogState,
)

# ---------------------------------------------------------------------------
# Test doubles
# ---------------------------------------------------------------------------


@dataclass
class FakeAlerter:
    """Records emergency alert calls."""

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
class FakeAlpacaClient:
    """Records cancel/close calls."""

    cancel_calls: int = 0
    close_calls: int = 0
    cancel_return: int = 2
    close_return: int = 1

    async def cancel_all_orders(self) -> int:
        self.cancel_calls += 1
        return self.cancel_return

    async def close_all_positions(self) -> int:
        self.close_calls += 1
        return self.close_return


def _make_config(**overrides) -> WatchdogConfig:
    defaults = {
        "enabled": True,
        "health_check_url": "http://localhost:8000/health/ready",
        "check_interval_seconds": 60,
        "failure_threshold": 3,
        "request_timeout_seconds": 10,
        "emergency_close_enabled": False,
        "container_restart_enabled": False,
        "check_outside_market_hours": True,
    }
    defaults.update(overrides)
    return WatchdogConfig(**defaults)


def _make_watchdog(
    *,
    config: WatchdogConfig | None = None,
    alerter: FakeAlerter | None = None,
    alpaca_client: FakeAlpacaClient | None = None,
) -> tuple[WatchdogService, FakeAlerter]:
    alerter = alerter or FakeAlerter()
    return (
        WatchdogService(
            config=config or _make_config(),
            alerter=alerter,
            alpaca_client=alpaca_client,
        ),
        alerter,
    )


# ---------------------------------------------------------------------------
# Health check result tracking
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_healthy_check_resets_failure_count():
    watchdog, alerter = _make_watchdog()

    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.HEALTHY):
        await watchdog._run_check()

    status = watchdog.status()
    assert status.consecutive_failures == 0
    assert status.total_checks == 1
    assert status.total_failures == 0
    assert status.last_check_result == HealthCheckResult.HEALTHY
    assert status.last_healthy_time is not None
    assert len(alerter.calls) == 0


@pytest.mark.asyncio
async def test_unhealthy_check_increments_failure_count():
    watchdog, alerter = _make_watchdog()

    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.UNHEALTHY):
        await watchdog._run_check()

    status = watchdog.status()
    assert status.consecutive_failures == 1
    assert status.total_failures == 1
    assert status.last_check_result == HealthCheckResult.UNHEALTHY
    assert len(alerter.calls) == 0  # Below threshold


@pytest.mark.asyncio
async def test_timeout_counts_as_failure():
    watchdog, alerter = _make_watchdog()

    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.TIMEOUT):
        await watchdog._run_check()

    assert watchdog.status().consecutive_failures == 1


@pytest.mark.asyncio
async def test_error_counts_as_failure():
    watchdog, alerter = _make_watchdog()

    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.ERROR):
        await watchdog._run_check()

    assert watchdog.status().consecutive_failures == 1


# ---------------------------------------------------------------------------
# Failure threshold and alert triggering
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_alert_fires_at_threshold():
    config = _make_config(failure_threshold=3)
    watchdog, alerter = _make_watchdog(config=config)

    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.UNHEALTHY):
        # Checks 1 and 2 — no alert
        await watchdog._run_check()
        await watchdog._run_check()
        assert len(alerter.calls) == 0

        # Check 3 — threshold reached, alert fires
        await watchdog._run_check()
        assert len(alerter.calls) == 1
        assert "UNRESPONSIVE" in alerter.calls[0]["title"]

    assert watchdog.status().alerts_sent == 1
    assert watchdog.status().state == WatchdogState.ALERTING


@pytest.mark.asyncio
async def test_alert_fires_only_once_per_incident():
    config = _make_config(failure_threshold=2)
    watchdog, alerter = _make_watchdog(config=config)

    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.UNHEALTHY):
        for _ in range(5):
            await watchdog._run_check()

    # Only one alert despite 5 failures (3 above threshold)
    assert len(alerter.calls) == 1
    assert watchdog.status().alerts_sent == 1
    assert watchdog.status().consecutive_failures == 5


@pytest.mark.asyncio
async def test_recovery_resets_alert_and_allows_new_incident():
    config = _make_config(failure_threshold=2)
    watchdog, alerter = _make_watchdog(config=config)

    # First incident
    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.UNHEALTHY):
        await watchdog._run_check()
        await watchdog._run_check()
    assert len(alerter.calls) == 1

    # Recovery
    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.HEALTHY):
        await watchdog._run_check()
    assert watchdog.status().consecutive_failures == 0
    assert watchdog.status().state == WatchdogState.MONITORING

    # Second incident triggers a new alert
    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.UNHEALTHY):
        await watchdog._run_check()
        await watchdog._run_check()
    assert len(alerter.calls) == 2
    assert watchdog.status().alerts_sent == 2


@pytest.mark.asyncio
async def test_threshold_of_one_fires_immediately():
    config = _make_config(failure_threshold=1)
    watchdog, alerter = _make_watchdog(config=config)

    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.UNHEALTHY):
        await watchdog._run_check()

    assert len(alerter.calls) == 1


# ---------------------------------------------------------------------------
# Emergency close (Alpaca)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_emergency_close_called_when_enabled():
    config = _make_config(failure_threshold=1, emergency_close_enabled=True)
    alpaca = FakeAlpacaClient()
    watchdog, alerter = _make_watchdog(config=config, alpaca_client=alpaca)

    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.UNHEALTHY):
        await watchdog._run_check()

    assert alpaca.cancel_calls == 1
    assert alpaca.close_calls == 1
    assert len(alerter.calls) == 1


@pytest.mark.asyncio
async def test_emergency_close_not_called_when_disabled():
    config = _make_config(failure_threshold=1, emergency_close_enabled=False)
    alpaca = FakeAlpacaClient()
    watchdog, alerter = _make_watchdog(config=config, alpaca_client=alpaca)

    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.UNHEALTHY):
        await watchdog._run_check()

    assert alpaca.cancel_calls == 0
    assert alpaca.close_calls == 0
    # Alert still fires
    assert len(alerter.calls) == 1


@pytest.mark.asyncio
async def test_emergency_close_failure_does_not_crash():
    config = _make_config(failure_threshold=1, emergency_close_enabled=True)
    alpaca = FakeAlpacaClient()
    alpaca.cancel_all_orders = AsyncMock(side_effect=RuntimeError("API down"))
    watchdog, alerter = _make_watchdog(config=config, alpaca_client=alpaca)

    with patch.object(watchdog, "check_health", return_value=HealthCheckResult.UNHEALTHY):
        await watchdog._run_check()  # Should not raise

    assert len(alerter.calls) == 1


# ---------------------------------------------------------------------------
# Container restart
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_container_restart_called_when_enabled():
    config = _make_config(failure_threshold=1, container_restart_enabled=True)
    watchdog, alerter = _make_watchdog(config=config)

    with (
        patch.object(watchdog, "check_health", return_value=HealthCheckResult.UNHEALTHY),
        patch.object(watchdog, "_restart_container", new_callable=AsyncMock) as mock_restart,
    ):
        await watchdog._run_check()

    mock_restart.assert_called_once()


@pytest.mark.asyncio
async def test_container_restart_not_called_when_disabled():
    config = _make_config(failure_threshold=1, container_restart_enabled=False)
    watchdog, alerter = _make_watchdog(config=config)

    with (
        patch.object(watchdog, "check_health", return_value=HealthCheckResult.UNHEALTHY),
        patch.object(watchdog, "_restart_container", new_callable=AsyncMock) as mock_restart,
    ):
        await watchdog._run_check()

    mock_restart.assert_not_called()


# ---------------------------------------------------------------------------
# Market hours check
# ---------------------------------------------------------------------------


def test_is_market_hours_weekday_during_hours():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    # Mock a Tuesday at 10:00 ET
    mock_dt = datetime(2026, 3, 17, 10, 0, tzinfo=ZoneInfo("US/Eastern"))
    with patch("algo_trading.watchdog.service.datetime") as mock_datetime:
        mock_datetime.now.return_value = mock_dt
        assert WatchdogService.is_market_hours() is True


def test_is_market_hours_weekend():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    # Mock a Saturday at 10:00 ET
    mock_dt = datetime(2026, 3, 21, 10, 0, tzinfo=ZoneInfo("US/Eastern"))
    with patch("algo_trading.watchdog.service.datetime") as mock_datetime:
        mock_datetime.now.return_value = mock_dt
        assert WatchdogService.is_market_hours() is False


def test_is_market_hours_after_close():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    # Mock a Tuesday at 17:00 ET (after close)
    mock_dt = datetime(2026, 3, 17, 17, 0, tzinfo=ZoneInfo("US/Eastern"))
    with patch("algo_trading.watchdog.service.datetime") as mock_datetime:
        mock_datetime.now.return_value = mock_dt
        assert WatchdogService.is_market_hours() is False


# ---------------------------------------------------------------------------
# Start / stop lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_start_sets_monitoring_state():
    watchdog, _ = _make_watchdog()

    # Patch _monitor_loop to avoid actually running it
    with patch.object(watchdog, "_monitor_loop", new_callable=AsyncMock):
        await watchdog.start()

    assert watchdog.status().state == WatchdogState.MONITORING

    await watchdog.stop()
    assert watchdog.status().state == WatchdogState.STOPPED


@pytest.mark.asyncio
async def test_start_is_idempotent():
    watchdog, _ = _make_watchdog()

    with patch.object(watchdog, "_monitor_loop", new_callable=AsyncMock):
        await watchdog.start()
        await watchdog.start()  # Second call is no-op

    assert watchdog.status().state == WatchdogState.MONITORING
    await watchdog.stop()


# ---------------------------------------------------------------------------
# Status snapshot
# ---------------------------------------------------------------------------


def test_initial_status():
    watchdog, _ = _make_watchdog()
    status = watchdog.status()

    assert status.state == WatchdogState.IDLE
    assert status.consecutive_failures == 0
    assert status.last_check_result is None
    assert status.last_check_time is None
    assert status.last_healthy_time is None
    assert status.total_checks == 0
    assert status.total_failures == 0
    assert status.alerts_sent == 0


# ---------------------------------------------------------------------------
# Health check HTTP logic
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_check_health_returns_healthy_on_ready():
    watchdog, _ = _make_watchdog()

    mock_response = AsyncMock()
    mock_response.status = 200
    mock_response.json = AsyncMock(return_value={"status": "ready"})

    mock_session = AsyncMock()
    mock_session.get = MagicMock(
        return_value=AsyncMock(
            __aenter__=AsyncMock(return_value=mock_response),
            __aexit__=AsyncMock(return_value=False),
        )
    )

    with patch("algo_trading.watchdog.service.aiohttp") as mock_aiohttp:
        mock_aiohttp.ClientTimeout = MagicMock()
        mock_aiohttp.ClientSession = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_session),
                __aexit__=AsyncMock(return_value=False),
            )
        )

        result = await watchdog.check_health()

    assert result == HealthCheckResult.HEALTHY


@pytest.mark.asyncio
async def test_check_health_returns_unhealthy_on_non_200():
    watchdog, _ = _make_watchdog()

    mock_response = AsyncMock()
    mock_response.status = 503

    mock_session = AsyncMock()
    mock_session.get = MagicMock(
        return_value=AsyncMock(
            __aenter__=AsyncMock(return_value=mock_response),
            __aexit__=AsyncMock(return_value=False),
        )
    )

    with patch("algo_trading.watchdog.service.aiohttp") as mock_aiohttp:
        mock_aiohttp.ClientTimeout = MagicMock()
        mock_aiohttp.ClientSession = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_session),
                __aexit__=AsyncMock(return_value=False),
            )
        )

        result = await watchdog.check_health()

    assert result == HealthCheckResult.UNHEALTHY


@pytest.mark.asyncio
async def test_check_health_returns_unhealthy_on_degraded():
    watchdog, _ = _make_watchdog()

    mock_response = AsyncMock()
    mock_response.status = 200
    mock_response.json = AsyncMock(return_value={"status": "degraded"})

    mock_session = AsyncMock()
    mock_session.get = MagicMock(
        return_value=AsyncMock(
            __aenter__=AsyncMock(return_value=mock_response),
            __aexit__=AsyncMock(return_value=False),
        )
    )

    with patch("algo_trading.watchdog.service.aiohttp") as mock_aiohttp:
        mock_aiohttp.ClientTimeout = MagicMock()
        mock_aiohttp.ClientSession = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_session),
                __aexit__=AsyncMock(return_value=False),
            )
        )

        result = await watchdog.check_health()

    assert result == HealthCheckResult.UNHEALTHY


@pytest.mark.asyncio
async def test_check_health_returns_timeout_on_timeout_error():
    watchdog, _ = _make_watchdog()

    with patch("algo_trading.watchdog.service.aiohttp") as mock_aiohttp:
        mock_aiohttp.ClientTimeout = MagicMock()
        mock_aiohttp.ClientSession = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(side_effect=TimeoutError()),
                __aexit__=AsyncMock(return_value=False),
            )
        )

        result = await watchdog.check_health()

    assert result == HealthCheckResult.TIMEOUT


@pytest.mark.asyncio
async def test_check_health_returns_error_on_connection_error():
    watchdog, _ = _make_watchdog()

    with patch("algo_trading.watchdog.service.aiohttp") as mock_aiohttp:
        mock_aiohttp.ClientTimeout = MagicMock()
        mock_aiohttp.ClientSession = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(side_effect=ConnectionError("refused")),
                __aexit__=AsyncMock(return_value=False),
            )
        )

        result = await watchdog.check_health()

    assert result == HealthCheckResult.ERROR


# ---------------------------------------------------------------------------
# Config validation
# ---------------------------------------------------------------------------


def test_config_defaults():
    config = WatchdogConfig()
    assert config.enabled is False
    assert config.check_interval_seconds == 60
    assert config.failure_threshold == 3
    assert config.request_timeout_seconds == 10
    assert config.emergency_close_enabled is False
    assert config.container_restart_enabled is False


def test_config_interval_minimum():
    with pytest.raises(ValueError):
        WatchdogConfig(check_interval_seconds=5)  # Below minimum of 10


def test_config_threshold_minimum():
    with pytest.raises(ValueError):
        WatchdogConfig(failure_threshold=0)  # Below minimum of 1
