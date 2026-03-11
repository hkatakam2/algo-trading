"""Entry point for the algo-trading engine.

Run with: python -m algo_trading
"""

from __future__ import annotations

import uvicorn
from fastapi import FastAPI

from algo_trading.health import register_health_routes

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
        host="0.0.0.0",  # noqa: S104
        port=8000,
        log_level="info",
    )


if __name__ == "__main__":
    main()
