"""Entry point for the algo-trading engine.

Run with: python -m algo_trading
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from algo_trading.api.kill_switch import register_kill_switch_routes
from algo_trading.api.routes import register_api
from algo_trading.config import load_config
from algo_trading.health import register_health_routes
from algo_trading.logging import get_logger, setup_logging
from algo_trading.metrics import register_metrics_routes
from algo_trading.reports.scheduler import EODReportService
from algo_trading.system import TradingEngine, TradingScheduler

# Load configuration before creating the app
settings = load_config()

# Initialize structured logging before anything else
setup_logging(settings.logging)

logger = get_logger("SYSTEM")
logger.info("trading_engine_starting", env=settings.env.value)

engine = TradingEngine(settings)
eod_report_service = EODReportService(
    settings.eod_report,
    settings.notifications.email,
    engine.event_store,
    timezone=settings.trading.timezone,
)
scheduler = TradingScheduler(engine, settings, eod_report_service=eod_report_service)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await engine.start()
    app.state.engine = engine
    app.state.kill_switch = engine.kill_switch
    app.state.event_store = engine.event_store
    scheduler.start()
    try:
        yield
    finally:
        scheduler.stop()
        await engine.stop()


app = FastAPI(
    title="Algo Trading Engine",
    version="0.1.0",
    docs_url="/docs",
    redoc_url=None,
    lifespan=lifespan,
)

register_health_routes(app)
register_api(app, settings)
register_kill_switch_routes(app)
register_metrics_routes(app)


def main() -> None:
    """Start the trading engine."""
    # Pass the app object directly instead of a string import path.
    # Using a string like "algo_trading.__main__:app" causes uvicorn to
    # re-import this module, creating a second TradingEngine with duplicate
    # Redis/DB connections.  The orphaned first instance leaks resources.
    uvicorn.run(
        app,
        host=settings.api.host,
        port=settings.api.port,
        log_level=settings.logging.level.lower(),
    )


if __name__ == "__main__":
    main()
