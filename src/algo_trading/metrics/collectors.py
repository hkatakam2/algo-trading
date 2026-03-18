"""Metrics collector that subscribes to the event bus and updates Prometheus metrics.

The MetricsCollector listens to order, risk, position, and system event streams,
updating counters, gauges, and histograms as events flow through the system.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from algo_trading.logging import get_logger
from algo_trading.metrics.instruments import (
    DAILY_LOSS_RATIO,
    ERROR_COUNT,
    KILL_SWITCH_ACTIVE,
    LATENCY_DATA_TO_SIGNAL,
    LATENCY_ORDER_TO_FILL,
    LATENCY_SIGNAL_TO_ORDER,
    ORDER_COUNT,
    PNL_DAILY_TOTAL,
    PNL_REALIZED,
    PNL_UNREALIZED,
    POSITIONS_ACTIVE,
    POSITIONS_TOTAL_EXPOSURE,
    RISK_BREACHES,
    RISK_CHECK_RESULTS,
)
from algo_trading.order.manager import OrderManager
from algo_trading.shared.models import Event, EventType

logger = get_logger("METRICS")

# Order event types to status label mapping
_ORDER_STATUS_MAP: dict[EventType, str] = {
    EventType.ORDER_SUBMITTED: "submitted",
    EventType.ORDER_FILLED: "filled",
    EventType.ORDER_REJECTED: "rejected",
    EventType.ORDER_CANCELLED: "cancelled",
    EventType.ORDER_EXPIRED: "expired",
    EventType.ORDER_PARTIALLY_FILLED: "partially_filled",
}

# Error event types to category mapping
_ERROR_CATEGORY_MAP: dict[EventType, str] = {
    EventType.DATA_DISCONNECTED: "data",
    EventType.DATA_STALE: "data",
    EventType.SYSTEM_ERROR: "system",
}


class MetricsCollector:
    """Collects metrics from the trading engine and updates Prometheus instruments."""

    def __init__(self, order_manager: OrderManager) -> None:
        self._order_manager = order_manager
        self._signal_timestamps: dict[str, datetime] = {}
        self._order_submit_timestamps: dict[str, datetime] = {}

    def record_order_event(self, event: Event) -> None:
        """Update order count metrics based on order events."""
        status_label = _ORDER_STATUS_MAP.get(event.event_type)
        if status_label is None:
            return
        ORDER_COUNT.labels(status=status_label).inc()

        # Track order-to-fill latency
        if event.event_type in (EventType.ORDER_FILLED, EventType.ORDER_PARTIALLY_FILLED):
            order_id = str(event.payload.get("order_id", ""))
            submit_ts = self._order_submit_timestamps.get(order_id)
            if submit_ts is not None:
                latency = (event.timestamp - submit_ts).total_seconds()
                if latency >= 0:
                    LATENCY_ORDER_TO_FILL.observe(latency)

        if event.event_type == EventType.ORDER_SUBMITTED:
            order_id = str(event.payload.get("order_id", ""))
            if order_id:
                self._order_submit_timestamps[order_id] = event.timestamp

    def record_signal_generated(self, event: Event) -> None:
        """Track signal generation timestamp for latency measurement."""
        signal_id = str(event.payload.get("signal_id", ""))
        if signal_id:
            self._signal_timestamps[signal_id] = event.timestamp

        # Data-to-signal latency: use data_timestamp from payload if available
        data_ts_raw = event.payload.get("data_timestamp")
        if data_ts_raw is not None:
            try:
                data_ts = datetime.fromisoformat(str(data_ts_raw))
                latency = (event.timestamp - data_ts).total_seconds()
                if latency >= 0:
                    LATENCY_DATA_TO_SIGNAL.observe(latency)
            except (ValueError, TypeError):
                pass

    def record_signal_to_order_latency(self, signal_id: str, order_timestamp: datetime) -> None:
        """Record latency from signal generation to order submission."""
        signal_ts = self._signal_timestamps.get(signal_id)
        if signal_ts is not None:
            latency = (order_timestamp - signal_ts).total_seconds()
            if latency >= 0:
                LATENCY_SIGNAL_TO_ORDER.observe(latency)

    def record_error_event(self, event: Event) -> None:
        """Increment error counter by category."""
        category = _ERROR_CATEGORY_MAP.get(event.event_type)
        if category is not None:
            ERROR_COUNT.labels(category=category).inc()
            return

        # For risk check failures, categorize as broker errors
        if event.event_type == EventType.RISK_CHECK_FAILED:
            ERROR_COUNT.labels(category="broker").inc()

    def record_broker_error(self) -> None:
        """Record a broker communication error."""
        ERROR_COUNT.labels(category="broker").inc()

    def record_data_error(self) -> None:
        """Record a data processing error."""
        ERROR_COUNT.labels(category="data").inc()

    def record_system_error(self) -> None:
        """Record a system-level error."""
        ERROR_COUNT.labels(category="system").inc()

    def update_pnl_and_positions(self) -> None:
        """Refresh P&L and position gauges from current order manager state.

        This should be called periodically (e.g., on each market data update)
        to keep gauges current.
        """
        positions = self._order_manager.position_tracker.all_positions()

        total_realized = Decimal("0")
        total_unrealized = Decimal("0")
        active_count = 0
        total_exposure = Decimal("0")

        for pos in positions.values():
            total_realized += pos.realized_pnl
            total_unrealized += pos.unrealized_pnl
            if pos.quantity != 0:
                active_count += 1
                total_exposure += abs(pos.quantity * pos.current_price)

        PNL_REALIZED.set(float(total_realized))
        PNL_UNREALIZED.set(float(total_unrealized))
        PNL_DAILY_TOTAL.set(float(total_realized + total_unrealized))
        POSITIONS_ACTIVE.set(active_count)
        POSITIONS_TOTAL_EXPOSURE.set(float(total_exposure))

    def record_risk_decision(self, event: Event) -> None:
        """Update risk check metrics from a risk decision event.

        Expects event.payload to contain 'checks' (list of dicts with
        'name' and 'status' keys) and 'approved' (bool).
        """
        raw_checks = event.payload.get("checks", [])
        if not isinstance(raw_checks, list):
            return
        for check in raw_checks:
            if not isinstance(check, dict):
                continue
            name = str(check.get("name", "unknown"))
            status = str(check.get("status", "unknown"))
            RISK_CHECK_RESULTS.labels(check=name, status=status).inc()
            if status == "FAILED":
                RISK_BREACHES.labels(check=name).inc()

    def update_kill_switch(self, is_active: bool) -> None:
        """Set the kill switch gauge."""
        KILL_SWITCH_ACTIVE.set(1 if is_active else 0)

    def update_daily_loss_ratio(self, daily_pnl: Decimal, max_daily_loss: Decimal) -> None:
        """Update the daily loss ratio gauge.

        A ratio of 1.0 means the daily loss exactly equals the limit.
        Values > 1.0 mean the limit has been breached.
        """
        if max_daily_loss <= 0:
            DAILY_LOSS_RATIO.set(0)
            return
        # daily_pnl is negative for losses; ratio = abs(loss) / limit
        if daily_pnl >= 0:
            DAILY_LOSS_RATIO.set(0)
        else:
            DAILY_LOSS_RATIO.set(float((-daily_pnl) / max_daily_loss))

    def cleanup_signal(self, signal_id: str) -> None:
        """Remove tracked signal timestamp after order is processed."""
        self._signal_timestamps.pop(signal_id, None)

    def cleanup_order(self, order_id: str) -> None:
        """Remove tracked order timestamp after fill is processed."""
        self._order_submit_timestamps.pop(order_id, None)
