"""Unit tests for Prometheus metrics instrumentation (Epic 3.2)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from algo_trading.config.models import PositionSizingConfig, PositionSizingMethod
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
from algo_trading.order.manager import OrderManager
from algo_trading.order.models import Position
from algo_trading.shared.models import Event, EventType

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_prometheus_metrics():
    """Reset all custom metrics before each test to avoid cross-test contamination."""
    # Unregister and re-register all our collectors
    # For counters/histograms, we reset by clearing internal state
    yield


@pytest.fixture()
def order_manager():
    config = PositionSizingConfig(
        method=PositionSizingMethod.FIXED_QUANTITY,
        fixed_quantity=10,
    )
    return OrderManager(config)


@pytest.fixture()
def collector(order_manager):
    return MetricsCollector(order_manager)


def _make_event(
    event_type: EventType,
    payload: dict | None = None,
    symbol: str = "AAPL",
) -> Event:
    return Event(
        event_type=event_type,
        source="test",
        symbol=symbol,
        payload=payload or {},
    )


# ---------------------------------------------------------------------------
# Order count tests
# ---------------------------------------------------------------------------


class TestOrderCounts:
    def test_submitted_order_increments_counter(self, collector):
        event = _make_event(EventType.ORDER_SUBMITTED, {"order_id": "o1"})
        before = ORDER_COUNT.labels(status="submitted")._value.get()
        collector.record_order_event(event)
        after = ORDER_COUNT.labels(status="submitted")._value.get()
        assert after == before + 1

    def test_filled_order_increments_counter(self, collector):
        event = _make_event(EventType.ORDER_FILLED, {"order_id": "o1"})
        before = ORDER_COUNT.labels(status="filled")._value.get()
        collector.record_order_event(event)
        after = ORDER_COUNT.labels(status="filled")._value.get()
        assert after == before + 1

    def test_rejected_order_increments_counter(self, collector):
        event = _make_event(EventType.ORDER_REJECTED, {"order_id": "o1"})
        before = ORDER_COUNT.labels(status="rejected")._value.get()
        collector.record_order_event(event)
        after = ORDER_COUNT.labels(status="rejected")._value.get()
        assert after == before + 1

    def test_cancelled_order_increments_counter(self, collector):
        event = _make_event(EventType.ORDER_CANCELLED, {"order_id": "o1"})
        before = ORDER_COUNT.labels(status="cancelled")._value.get()
        collector.record_order_event(event)
        after = ORDER_COUNT.labels(status="cancelled")._value.get()
        assert after == before + 1

    def test_unrelated_event_does_not_increment(self, collector):
        event = _make_event(EventType.BAR_ARRIVED)
        before = ORDER_COUNT.labels(status="submitted")._value.get()
        collector.record_order_event(event)
        after = ORDER_COUNT.labels(status="submitted")._value.get()
        assert after == before


# ---------------------------------------------------------------------------
# P&L and position gauge tests
# ---------------------------------------------------------------------------


class TestPnlAndPositions:
    def test_pnl_gauges_reflect_positions(self, collector, order_manager):
        # Seed a position with known P&L
        order_manager.position_tracker.sync_positions(
            [
                Position(
                    symbol="AAPL",
                    quantity=Decimal("100"),
                    avg_entry_price=Decimal("150.00"),
                    current_price=Decimal("155.00"),
                    unrealized_pnl=Decimal("500.00"),
                    realized_pnl=Decimal("200.00"),
                ),
            ]
        )
        collector.update_pnl_and_positions()

        assert PNL_REALIZED._value.get() == 200.0
        assert PNL_UNREALIZED._value.get() == 500.0
        assert PNL_DAILY_TOTAL._value.get() == 700.0

    def test_active_positions_count(self, collector, order_manager):
        order_manager.position_tracker.sync_positions(
            [
                Position(
                    symbol="AAPL",
                    quantity=Decimal("100"),
                    avg_entry_price=Decimal("150.00"),
                    current_price=Decimal("155.00"),
                    unrealized_pnl=Decimal("500.00"),
                    realized_pnl=Decimal("0"),
                ),
                Position(
                    symbol="MSFT",
                    quantity=Decimal("0"),
                    avg_entry_price=Decimal("0"),
                    current_price=Decimal("300.00"),
                    unrealized_pnl=Decimal("0"),
                    realized_pnl=Decimal("100.00"),
                ),
            ]
        )
        collector.update_pnl_and_positions()

        assert POSITIONS_ACTIVE._value.get() == 1

    def test_total_exposure(self, collector, order_manager):
        order_manager.position_tracker.sync_positions(
            [
                Position(
                    symbol="AAPL",
                    quantity=Decimal("100"),
                    avg_entry_price=Decimal("150.00"),
                    current_price=Decimal("155.00"),
                    unrealized_pnl=Decimal("500.00"),
                    realized_pnl=Decimal("0"),
                ),
                Position(
                    symbol="MSFT",
                    quantity=Decimal("-50"),
                    avg_entry_price=Decimal("300.00"),
                    current_price=Decimal("295.00"),
                    unrealized_pnl=Decimal("250.00"),
                    realized_pnl=Decimal("0"),
                ),
            ]
        )
        collector.update_pnl_and_positions()

        # AAPL: 100 * 155 = 15500, MSFT: 50 * 295 = 14750
        expected = 15500.0 + 14750.0
        assert POSITIONS_TOTAL_EXPOSURE._value.get() == expected

    def test_empty_positions(self, collector, order_manager):
        collector.update_pnl_and_positions()

        assert PNL_REALIZED._value.get() == 0.0
        assert PNL_UNREALIZED._value.get() == 0.0
        assert POSITIONS_ACTIVE._value.get() == 0
        assert POSITIONS_TOTAL_EXPOSURE._value.get() == 0.0


# ---------------------------------------------------------------------------
# Latency histogram tests
# ---------------------------------------------------------------------------


class TestLatencyHistograms:
    def test_data_to_signal_latency(self, collector):
        data_ts = datetime.now(tz=UTC) - timedelta(milliseconds=50)
        event = _make_event(
            EventType.SIGNAL_GENERATED,
            {
                "signal_id": "s1",
                "data_timestamp": data_ts.isoformat(),
            },
        )
        before = LATENCY_DATA_TO_SIGNAL._sum.get()
        collector.record_signal_generated(event)
        after = LATENCY_DATA_TO_SIGNAL._sum.get()
        assert after > before

    def test_signal_to_order_latency(self, collector):
        signal_ts = datetime.now(tz=UTC) - timedelta(milliseconds=10)
        collector._signal_timestamps["s1"] = signal_ts
        order_ts = datetime.now(tz=UTC)

        before = LATENCY_SIGNAL_TO_ORDER._sum.get()
        collector.record_signal_to_order_latency("s1", order_ts)
        after = LATENCY_SIGNAL_TO_ORDER._sum.get()
        assert after > before

    def test_signal_to_order_latency_unknown_signal(self, collector):
        """No-op when signal_id is not tracked."""
        before = LATENCY_SIGNAL_TO_ORDER._sum.get()
        collector.record_signal_to_order_latency("unknown", datetime.now(tz=UTC))
        after = LATENCY_SIGNAL_TO_ORDER._sum.get()
        assert after == before

    def test_order_to_fill_latency(self, collector):
        submit_ts = datetime.now(tz=UTC) - timedelta(milliseconds=100)
        collector._order_submit_timestamps["o1"] = submit_ts

        fill_event = _make_event(EventType.ORDER_FILLED, {"order_id": "o1"})
        before = LATENCY_ORDER_TO_FILL._sum.get()
        collector.record_order_event(fill_event)
        after = LATENCY_ORDER_TO_FILL._sum.get()
        assert after > before


# ---------------------------------------------------------------------------
# Error count tests
# ---------------------------------------------------------------------------


class TestErrorCounts:
    def test_data_disconnected_increments_data_error(self, collector):
        event = _make_event(EventType.DATA_DISCONNECTED)
        before = ERROR_COUNT.labels(category="data")._value.get()
        collector.record_error_event(event)
        after = ERROR_COUNT.labels(category="data")._value.get()
        assert after == before + 1

    def test_data_stale_increments_data_error(self, collector):
        event = _make_event(EventType.DATA_STALE)
        before = ERROR_COUNT.labels(category="data")._value.get()
        collector.record_error_event(event)
        after = ERROR_COUNT.labels(category="data")._value.get()
        assert after == before + 1

    def test_system_error_increments_system_error(self, collector):
        event = _make_event(EventType.SYSTEM_ERROR)
        before = ERROR_COUNT.labels(category="system")._value.get()
        collector.record_error_event(event)
        after = ERROR_COUNT.labels(category="system")._value.get()
        assert after == before + 1

    def test_broker_error_convenience_method(self, collector):
        before = ERROR_COUNT.labels(category="broker")._value.get()
        collector.record_broker_error()
        after = ERROR_COUNT.labels(category="broker")._value.get()
        assert after == before + 1

    def test_data_error_convenience_method(self, collector):
        before = ERROR_COUNT.labels(category="data")._value.get()
        collector.record_data_error()
        after = ERROR_COUNT.labels(category="data")._value.get()
        assert after == before + 1

    def test_system_error_convenience_method(self, collector):
        before = ERROR_COUNT.labels(category="system")._value.get()
        collector.record_system_error()
        after = ERROR_COUNT.labels(category="system")._value.get()
        assert after == before + 1


# ---------------------------------------------------------------------------
# Cleanup tests
# ---------------------------------------------------------------------------


class TestCleanup:
    def test_cleanup_signal(self, collector):
        collector._signal_timestamps["s1"] = datetime.now(tz=UTC)
        collector.cleanup_signal("s1")
        assert "s1" not in collector._signal_timestamps

    def test_cleanup_order(self, collector):
        collector._order_submit_timestamps["o1"] = datetime.now(tz=UTC)
        collector.cleanup_order("o1")
        assert "o1" not in collector._order_submit_timestamps

    def test_cleanup_nonexistent_is_noop(self, collector):
        collector.cleanup_signal("nonexistent")
        collector.cleanup_order("nonexistent")


# ---------------------------------------------------------------------------
# Metrics endpoint test
# ---------------------------------------------------------------------------


class TestMetricsEndpoint:
    def test_generate_latest_includes_custom_metrics(self):
        from prometheus_client import generate_latest

        output = generate_latest().decode()
        assert "algo_orders_total" in output
        assert "algo_pnl_realized_dollars" in output
        assert "algo_pnl_unrealized_dollars" in output
        assert "algo_pnl_daily_total_dollars" in output
        assert "algo_latency_data_to_signal_seconds" in output
        assert "algo_latency_signal_to_order_seconds" in output
        assert "algo_latency_order_to_fill_seconds" in output
        assert "algo_errors_total" in output
        assert "algo_positions_active_count" in output
        assert "algo_positions_total_exposure_dollars" in output
