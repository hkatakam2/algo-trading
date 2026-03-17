"""Standalone entry point for the watchdog service.

Usage::

    python -m algo_trading.watchdog

Reads configuration from YAML (``ALGO_ENV`` selects the overlay) and
environment variables.  Designed to run as a separate container or
AWS Lambda on a schedule.
"""

from __future__ import annotations

import asyncio
import signal
import sys

from algo_trading.config import get_settings, load_config
from algo_trading.config.models import Environment
from algo_trading.config.secrets import (
    SecretsProviderType,
    create_secrets_provider,
)
from algo_trading.logging import get_logger, setup_logging
from algo_trading.watchdog.service import (
    DefaultAlpacaEmergencyClient,
    LogAlerter,
    WatchdogService,
)

logger = get_logger("SYSTEM")


def _build_watchdog() -> WatchdogService:
    """Construct a WatchdogService from current configuration."""
    settings = get_settings()
    config = settings.watchdog

    # Create secrets provider for Alpaca credentials
    secrets = create_secrets_provider(
        SecretsProviderType(settings.secrets.provider),
        env_file=settings.secrets.env_file,
    )

    # Build alerter — falls back to logger if notification channels unavailable
    alerter = LogAlerter()

    # Build Alpaca emergency client if enabled
    alpaca_client = None
    if config.emergency_close_enabled:
        paper = settings.env != Environment.LIVE
        alpaca_client = DefaultAlpacaEmergencyClient(
            secrets_provider=secrets,
            paper=paper,
        )

    return WatchdogService(
        config=config,
        alerter=alerter,
        alpaca_client=alpaca_client,
    )


async def _main() -> None:
    """Run the watchdog until interrupted."""
    import os

    env = os.environ.get("ALGO_ENV", "dev")
    settings = load_config(env)
    setup_logging(settings.logging)

    watchdog = _build_watchdog()

    # Graceful shutdown on SIGINT / SIGTERM
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def _shutdown(sig: signal.Signals) -> None:
        logger.info("watchdog_signal_received", signal=sig.name)
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _shutdown, sig)

    await watchdog.start()

    # Wait for shutdown signal
    await stop_event.wait()
    await watchdog.stop()


def lambda_handler(event: dict[str, object], context: object) -> dict[str, object]:
    """AWS Lambda entry point — runs a single health check cycle.

    Designed for CloudWatch Events scheduled rule (1-minute rate).
    """
    import os

    env = os.environ.get("ALGO_ENV", "dev")
    load_config(env)

    watchdog = _build_watchdog()
    result = asyncio.get_event_loop().run_until_complete(watchdog.check_health())

    return {
        "statusCode": 200,
        "body": {"result": str(result)},
    }


if __name__ == "__main__":
    try:
        asyncio.run(_main())
    except KeyboardInterrupt:
        sys.exit(0)
