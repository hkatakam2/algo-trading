"""Watchdog service — independent health monitor for the trading engine.

Deployable as a standalone Python module, AWS Lambda, or Docker sidecar.
Pings the trading engine health endpoint at a configurable interval during
market hours. After consecutive failures exceed the threshold, triggers
emergency actions: alerts, optional Alpaca emergency close, optional
container restart.
"""

from __future__ import annotations

import asyncio
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, time
from enum import StrEnum
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import aiohttp

from algo_trading.config.models import WatchdogConfig
from algo_trading.config.secrets import APIKeyScope, SecretsProvider
from algo_trading.logging import get_logger

logger = get_logger("SYSTEM")

# US/Eastern market hours
_MARKET_TZ = ZoneInfo("US/Eastern")
_MARKET_OPEN = time(9, 30)
_MARKET_CLOSE = time(16, 0)


class WatchdogState(StrEnum):
    """Watchdog operational state."""

    IDLE = "idle"
    MONITORING = "monitoring"
    ALERTING = "alerting"
    STOPPED = "stopped"


class HealthCheckResult(StrEnum):
    """Result of a single health check."""

    HEALTHY = "healthy"
    UNHEALTHY = "unhealthy"
    TIMEOUT = "timeout"
    ERROR = "error"


class EmergencyAlerter(Protocol):
    """Protocol for sending emergency alerts."""

    async def send_emergency_alert(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, object],
    ) -> None: ...


class AlpacaEmergencyClient(Protocol):
    """Protocol for direct Alpaca API calls to close positions."""

    async def cancel_all_orders(self) -> int: ...
    async def close_all_positions(self) -> int: ...


@dataclass
class HealthStatus:
    """Snapshot of watchdog health monitoring state."""

    state: WatchdogState
    consecutive_failures: int
    last_check_result: HealthCheckResult | None
    last_check_time: datetime | None
    last_healthy_time: datetime | None
    total_checks: int
    total_failures: int
    alerts_sent: int


@dataclass
class LogAlerter:
    """Fallback alerter that logs emergency messages."""

    async def send_emergency_alert(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, object],
    ) -> None:
        logger.critical(
            "watchdog_emergency_alert",
            title=title,
            message=message,
            **{k: v for k, v in details.items() if isinstance(k, str)},
        )


@dataclass
class DefaultAlpacaEmergencyClient:
    """Alpaca emergency client using alpaca-py SDK.

    Uses WATCHDOG-scoped credentials to cancel orders and close positions.
    """

    secrets_provider: SecretsProvider
    paper: bool = True

    async def cancel_all_orders(self) -> int:
        from alpaca.trading.client import TradingClient

        api_key, api_secret = self.secrets_provider.get_scoped_credentials(APIKeyScope.WATCHDOG)
        client = TradingClient(api_key, api_secret, paper=self.paper)
        cancelled = client.cancel_orders()
        count = len(cancelled) if cancelled else 0
        logger.warning("watchdog_cancelled_orders", count=count)
        return count

    async def close_all_positions(self) -> int:
        from alpaca.trading.client import TradingClient

        api_key, api_secret = self.secrets_provider.get_scoped_credentials(APIKeyScope.WATCHDOG)
        client = TradingClient(api_key, api_secret, paper=self.paper)
        closed = client.close_all_positions(cancel_orders=True)
        count = len(closed) if closed else 0
        logger.warning("watchdog_closed_positions", count=count)
        return count


@dataclass
class WatchdogService:
    """Independent health monitor for the trading engine.

    Parameters
    ----------
    config:
        Watchdog configuration (intervals, thresholds, feature flags).
    alerter:
        Emergency alert sender (SMS + push via notification service).
    alpaca_client:
        Optional Alpaca emergency client for direct position close.
    """

    config: WatchdogConfig
    alerter: EmergencyAlerter = field(default_factory=LogAlerter)
    alpaca_client: AlpacaEmergencyClient | None = None

    # Internal state
    _state: WatchdogState = field(default=WatchdogState.IDLE, init=False)
    _consecutive_failures: int = field(default=0, init=False)
    _last_check_result: HealthCheckResult | None = field(default=None, init=False)
    _last_check_time: datetime | None = field(default=None, init=False)
    _last_healthy_time: datetime | None = field(default=None, init=False)
    _total_checks: int = field(default=0, init=False)
    _total_failures: int = field(default=0, init=False)
    _alerts_sent: int = field(default=0, init=False)
    _monitor_task: asyncio.Task[None] | None = field(default=None, init=False)
    _alert_fired_for_current_incident: bool = field(default=False, init=False)

    async def start(self) -> None:
        """Start the watchdog monitoring loop."""
        if self._state == WatchdogState.MONITORING:
            return

        self._state = WatchdogState.MONITORING
        self._monitor_task = asyncio.create_task(self._monitor_loop())
        logger.info(
            "watchdog_started",
            health_check_url=self.config.health_check_url,
            check_interval=self.config.check_interval_seconds,
            failure_threshold=self.config.failure_threshold,
            emergency_close=self.config.emergency_close_enabled,
            container_restart=self.config.container_restart_enabled,
        )

    async def stop(self) -> None:
        """Stop the watchdog monitoring loop."""
        self._state = WatchdogState.STOPPED
        if self._monitor_task:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass
            self._monitor_task = None
        logger.info("watchdog_stopped")

    def status(self) -> HealthStatus:
        """Return a snapshot of the current watchdog state."""
        return HealthStatus(
            state=self._state,
            consecutive_failures=self._consecutive_failures,
            last_check_result=self._last_check_result,
            last_check_time=self._last_check_time,
            last_healthy_time=self._last_healthy_time,
            total_checks=self._total_checks,
            total_failures=self._total_failures,
            alerts_sent=self._alerts_sent,
        )

    @staticmethod
    def is_market_hours() -> bool:
        """Check if current time is within US market hours."""
        now = datetime.now(_MARKET_TZ)
        # Weekends (Saturday=5, Sunday=6)
        if now.weekday() >= 5:
            return False
        current_time = now.time()
        return _MARKET_OPEN <= current_time <= _MARKET_CLOSE

    async def check_health(self) -> HealthCheckResult:
        """Perform a single health check against the trading engine.

        Returns the result without updating internal state counters.
        Use ``_run_check`` for the full check-and-react cycle.
        """
        url = self.config.health_check_url
        timeout = aiohttp.ClientTimeout(total=self.config.request_timeout_seconds)

        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url) as response:
                    if response.status != 200:
                        logger.warning(
                            "watchdog_health_check_failed",
                            url=url,
                            status=response.status,
                        )
                        return HealthCheckResult.UNHEALTHY

                    body = await response.json()
                    status = body.get("status", "")

                    if status in ("ready", "ok"):
                        return HealthCheckResult.HEALTHY

                    # "degraded" = dependencies are down
                    logger.warning(
                        "watchdog_health_degraded",
                        url=url,
                        status=status,
                        dependencies=body.get("dependencies"),
                    )
                    return HealthCheckResult.UNHEALTHY

        except TimeoutError:
            logger.warning("watchdog_health_timeout", url=url)
            return HealthCheckResult.TIMEOUT
        except Exception as exc:
            logger.error("watchdog_health_error", url=url, error=str(exc))
            return HealthCheckResult.ERROR

    async def _run_check(self) -> None:
        """Run one health check cycle and react accordingly."""
        result = await self.check_health()
        now = datetime.now(_MARKET_TZ)

        self._last_check_result = result
        self._last_check_time = now
        self._total_checks += 1

        if result == HealthCheckResult.HEALTHY:
            if self._consecutive_failures > 0:
                logger.info(
                    "watchdog_engine_recovered",
                    previous_failures=self._consecutive_failures,
                )
            self._consecutive_failures = 0
            self._last_healthy_time = now
            self._alert_fired_for_current_incident = False
            self._state = WatchdogState.MONITORING
            return

        # Unhealthy / timeout / error
        self._consecutive_failures += 1
        self._total_failures += 1

        logger.warning(
            "watchdog_check_failure",
            result=result,
            consecutive_failures=self._consecutive_failures,
            threshold=self.config.failure_threshold,
        )

        if self._consecutive_failures >= self.config.failure_threshold:
            await self._trigger_emergency_actions()

    async def _trigger_emergency_actions(self) -> None:
        """Execute emergency actions after threshold breached."""
        if self._alert_fired_for_current_incident:
            # Only fire once per incident; keep counting failures
            return

        self._state = WatchdogState.ALERTING
        self._alert_fired_for_current_incident = True
        self._alerts_sent += 1

        details: dict[str, Any] = {
            "consecutive_failures": self._consecutive_failures,
            "failure_threshold": self.config.failure_threshold,
            "health_check_url": self.config.health_check_url,
            "last_check_result": str(self._last_check_result),
            "last_healthy_time": str(self._last_healthy_time),
        }

        # 1. Send emergency alert (SMS + push)
        logger.critical(
            "watchdog_threshold_breached",
            consecutive_failures=self._consecutive_failures,
        )
        await self.alerter.send_emergency_alert(
            title="TRADING ENGINE UNRESPONSIVE",
            message=(
                f"Trading engine health check failed {self._consecutive_failures} "
                f"consecutive times. Last healthy: {self._last_healthy_time}. "
                f"Immediate attention required."
            ),
            details=details,
        )

        # 2. Optionally cancel orders and close positions via Alpaca
        if self.config.emergency_close_enabled and self.alpaca_client:
            try:
                cancelled = await self.alpaca_client.cancel_all_orders()
                closed = await self.alpaca_client.close_all_positions()
                details["orders_cancelled"] = cancelled
                details["positions_closed"] = closed
                logger.critical(
                    "watchdog_emergency_close_executed",
                    orders_cancelled=cancelled,
                    positions_closed=closed,
                )
            except Exception as exc:
                logger.error(
                    "watchdog_emergency_close_failed",
                    error=str(exc),
                )
                details["emergency_close_error"] = str(exc)

        # 3. Optionally trigger container restart
        if self.config.container_restart_enabled:
            await self._restart_container()

    async def _restart_container(self) -> None:
        """Attempt to restart the trading engine Docker container."""
        container = self.config.docker_container_name
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker",
                "restart",
                container,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            if proc.returncode == 0:
                logger.warning(
                    "watchdog_container_restarted",
                    container=container,
                )
            else:
                logger.error(
                    "watchdog_container_restart_failed",
                    container=container,
                    returncode=proc.returncode,
                    stderr=stderr.decode() if stderr else "",
                )
        except Exception as exc:
            logger.error(
                "watchdog_container_restart_error",
                container=container,
                error=str(exc),
            )

    async def _monitor_loop(self) -> None:
        """Main monitoring loop — runs checks at the configured interval."""
        while self._state in (WatchdogState.MONITORING, WatchdogState.ALERTING):
            should_check = self.config.check_outside_market_hours or self.is_market_hours()

            if should_check:
                await self._run_check()
            else:
                logger.debug("watchdog_skipping_check_outside_market_hours")

            try:
                await asyncio.sleep(self.config.check_interval_seconds)
            except asyncio.CancelledError:
                break
