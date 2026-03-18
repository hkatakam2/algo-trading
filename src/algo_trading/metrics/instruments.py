"""Prometheus metric instruments for the algo-trading system.

Defines all Prometheus counters, gauges, and histograms used to instrument
the trading engine. Metrics are organized by domain:
  - Orders: counts by status
  - P&L: realized, unrealized, daily total
  - Latency: data-to-signal, signal-to-order, order-to-fill
  - Errors: counts by category (data, broker, system)
  - Positions: active count, total exposure
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

# ---------------------------------------------------------------------------
# Order counts
# ---------------------------------------------------------------------------

ORDER_COUNT = Counter(
    "algo_orders_total",
    "Total number of orders by status",
    ["status"],
)

# ---------------------------------------------------------------------------
# P&L gauges
# ---------------------------------------------------------------------------

PNL_REALIZED = Gauge(
    "algo_pnl_realized_dollars",
    "Total realized P&L in dollars",
)

PNL_UNREALIZED = Gauge(
    "algo_pnl_unrealized_dollars",
    "Total unrealized P&L in dollars",
)

PNL_DAILY_TOTAL = Gauge(
    "algo_pnl_daily_total_dollars",
    "Daily total P&L (realized + unrealized) in dollars",
)

# ---------------------------------------------------------------------------
# Latency histograms
# ---------------------------------------------------------------------------

# Buckets tuned for trading latency (microseconds to seconds)
_LATENCY_BUCKETS = (
    0.0001,
    0.0005,
    0.001,
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
)

LATENCY_DATA_TO_SIGNAL = Histogram(
    "algo_latency_data_to_signal_seconds",
    "Latency from market data arrival to signal generation",
    buckets=_LATENCY_BUCKETS,
)

LATENCY_SIGNAL_TO_ORDER = Histogram(
    "algo_latency_signal_to_order_seconds",
    "Latency from signal generation to order submission",
    buckets=_LATENCY_BUCKETS,
)

LATENCY_ORDER_TO_FILL = Histogram(
    "algo_latency_order_to_fill_seconds",
    "Latency from order submission to fill confirmation",
    buckets=_LATENCY_BUCKETS,
)

# ---------------------------------------------------------------------------
# Error counts
# ---------------------------------------------------------------------------

ERROR_COUNT = Counter(
    "algo_errors_total",
    "Total errors by category",
    ["category"],
)

# ---------------------------------------------------------------------------
# Position gauges
# ---------------------------------------------------------------------------

POSITIONS_ACTIVE = Gauge(
    "algo_positions_active_count",
    "Number of currently active (non-zero) positions",
)

POSITIONS_TOTAL_EXPOSURE = Gauge(
    "algo_positions_total_exposure_dollars",
    "Total portfolio exposure in dollars (sum of abs(qty * price) across positions)",
)

# ---------------------------------------------------------------------------
# Risk metrics
# ---------------------------------------------------------------------------

RISK_CHECK_RESULTS = Counter(
    "algo_risk_checks_total",
    "Total risk check evaluations by check name and outcome",
    ["check", "status"],
)

RISK_BREACHES = Counter(
    "algo_risk_breaches_total",
    "Total risk check failures (breaches) by check name",
    ["check"],
)

KILL_SWITCH_ACTIVE = Gauge(
    "algo_kill_switch_active",
    "Whether the kill switch is currently active (1=active, 0=inactive)",
)

DAILY_LOSS_RATIO = Gauge(
    "algo_daily_loss_ratio",
    "Current daily loss as a ratio of the configured max daily loss limit (0.0 to 1.0+)",
)
