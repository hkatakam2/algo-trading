"""Unit tests for PositionTracker P&L and fill handling."""

from __future__ import annotations

from decimal import Decimal

from algo_trading.order.manager import PositionTracker
from algo_trading.order.models import OrderSide


def test_position_tracker_handles_partial_close_and_reversal() -> None:
    tracker = PositionTracker()

    tracker.update_on_fill("AAPL", OrderSide.BUY, Decimal("100"), Decimal("10"))
    position = tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("10")
    assert position.avg_entry_price == Decimal("100")
    assert position.realized_pnl == Decimal("0")
    assert position.unrealized_pnl == Decimal("0")

    tracker.update_on_fill("AAPL", OrderSide.BUY, Decimal("110"), Decimal("10"))
    position = tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("20")
    assert position.avg_entry_price == Decimal("105")
    assert position.realized_pnl == Decimal("0")
    assert position.unrealized_pnl == Decimal("100")

    tracker.update_on_fill("AAPL", OrderSide.SELL, Decimal("120"), Decimal("5"))
    position = tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("15")
    assert position.avg_entry_price == Decimal("105")
    assert position.realized_pnl == Decimal("75")
    assert position.unrealized_pnl == Decimal("225")

    tracker.update_on_fill("AAPL", OrderSide.SELL, Decimal("90"), Decimal("20"))
    position = tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("-5")
    assert position.avg_entry_price == Decimal("90")
    assert position.realized_pnl == Decimal("-150")
    assert position.unrealized_pnl == Decimal("0")


def test_pnl_calculations_use_decimal() -> None:
    tracker = PositionTracker()

    tracker.update_on_fill("MSFT", OrderSide.BUY, Decimal("10.10"), Decimal("3"))
    tracker.mark_price("MSFT", Decimal("10.15"))

    position = tracker.get("MSFT")
    assert position is not None
    assert position.unrealized_pnl == Decimal("0.15")

    tracker.update_on_fill("MSFT", OrderSide.SELL, Decimal("10.25"), Decimal("2"))
    position = tracker.get("MSFT")
    assert position is not None
    assert position.realized_pnl == Decimal("0.30")
    assert position.quantity == Decimal("1")
    assert position.avg_entry_price == Decimal("10.10")
    assert position.unrealized_pnl == Decimal("0.15")
