"""Prometheus metrics instrumentation for the algo-trading system (Epic 3.2)."""

from algo_trading.metrics.collectors import MetricsCollector
from algo_trading.metrics.instruments import (
    ERROR_COUNT,
    LATENCY_DATA_TO_SIGNAL,
    LATENCY_ORDER_TO_FILL,
    LATENCY_SIGNAL_TO_ORDER,
    ORDER_COUNT,
    PNL_DAILY_TOTAL,
    PNL_REALIZED,
    PNL_UNREALIZED,
    POSITIONS_ACTIVE,
    POSITIONS_TOTAL_EXPOSURE,
)
from algo_trading.metrics.routes import register_metrics_routes

__all__ = [
    "ERROR_COUNT",
    "LATENCY_DATA_TO_SIGNAL",
    "LATENCY_ORDER_TO_FILL",
    "LATENCY_SIGNAL_TO_ORDER",
    "ORDER_COUNT",
    "PNL_DAILY_TOTAL",
    "PNL_REALIZED",
    "PNL_UNREALIZED",
    "POSITIONS_ACTIVE",
    "POSITIONS_TOTAL_EXPOSURE",
    "MetricsCollector",
    "register_metrics_routes",
]
