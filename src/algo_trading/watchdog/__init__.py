"""Watchdog service — independent health monitor for the trading engine."""

from algo_trading.watchdog.service import (
    DefaultAlpacaEmergencyClient,
    HealthCheckResult,
    HealthStatus,
    LogAlerter,
    WatchdogService,
    WatchdogState,
)

__all__ = [
    "DefaultAlpacaEmergencyClient",
    "HealthCheckResult",
    "HealthStatus",
    "LogAlerter",
    "WatchdogService",
    "WatchdogState",
]
