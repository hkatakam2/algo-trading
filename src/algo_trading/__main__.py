"""Entry point for the algo-trading engine.

Run with: python -m algo_trading
"""

from __future__ import annotations

import uvicorn
from fastapi import FastAPI

from algo_trading.api.kill_switch import register_kill_switch_routes
from algo_trading.config import load_config
from algo_trading.health import register_health_routes
from algo_trading.logging import get_logger, setup_logging
from algo_trading.risk.kill_switch import KillSwitchService

# Load configuration before creating the app
settings = load_config()

# Initialize structured logging before anything else
setup_logging(settings.logging)

logger = get_logger("SYSTEM")
logger.info("trading_engine_starting", env=settings.env.value)

app = FastAPI(
    title="Algo Trading Engine",
    version="0.1.0",
    docs_url="/docs",
    redoc_url=None,
)

register_health_routes(app)
app.state.kill_switch = KillSwitchService()
register_kill_switch_routes(app)


def main() -> None:
    """Start the trading engine."""
    uvicorn.run(
        "algo_trading.__main__:app",
        host=settings.api.host,
        port=settings.api.port,
        log_level=settings.logging.level.lower(),
    )


if __name__ == "__main__":
    main()
