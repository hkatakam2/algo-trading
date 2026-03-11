"""Entry point for the algo-trading engine.

Run with: python -m algo_trading
"""

from __future__ import annotations

import uvicorn
from fastapi import FastAPI

from algo_trading.config import load_config
from algo_trading.health import register_health_routes

# Load configuration before creating the app
settings = load_config()

app = FastAPI(
    title="Algo Trading Engine",
    version="0.1.0",
    docs_url="/docs",
    redoc_url=None,
)

register_health_routes(app)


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
