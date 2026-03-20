"""Unit tests for PositionTracker P&L and fill handling."""

from __future__ import annotations

from decimal import Decimal

from algo_trading.order.manager import PositionTracker
from algo_trading.order.models import OrderSide, Position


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


def test_short_position_pnl() -> None:
    tracker = PositionTracker()

    # Open short: SELL 10 MSFT at $200
    tracker.update_on_fill("MSFT", OrderSide.SELL, Decimal("200"), Decimal("10"))
    tracker.mark_price("MSFT", Decimal("190"))

    position = tracker.get("MSFT")
    assert position is not None
    assert position.unrealized_pnl == Decimal("100")

    # Close short: BUY 10 at $185
    tracker.update_on_fill("MSFT", OrderSide.BUY, Decimal("185"), Decimal("10"))
    position = tracker.get("MSFT")
    assert position is not None
    assert position.realized_pnl == Decimal("150")
    assert position.quantity == Decimal("0")


def test_multiple_symbols_tracked_independently() -> None:
    tracker = PositionTracker()

    tracker.update_on_fill("AAPL", OrderSide.BUY, Decimal("100"), Decimal("5"))
    tracker.update_on_fill("MSFT", OrderSide.BUY, Decimal("200"), Decimal("10"))

    tracker.mark_price("AAPL", Decimal("110"))
    tracker.mark_price("MSFT", Decimal("195"))

    aapl = tracker.get("AAPL")
    msft = tracker.get("MSFT")
    assert aapl is not None
    assert msft is not None
    assert aapl.unrealized_pnl == Decimal("50")
    assert msft.unrealized_pnl == Decimal("-50")

    all_pos = tracker.all_positions()
    assert "AAPL" in all_pos
    assert "MSFT" in all_pos


def test_flat_position_after_full_close() -> None:
    tracker = PositionTracker()

    tracker.update_on_fill("AAPL", OrderSide.BUY, Decimal("100"), Decimal("10"))
    tracker.update_on_fill("AAPL", OrderSide.SELL, Decimal("110"), Decimal("10"))

    position = tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("0")
    assert position.realized_pnl == Decimal("100")
    assert position.unrealized_pnl == Decimal("0")


def test_sync_positions_replaces_internal_state() -> None:
    tracker = PositionTracker()

    tracker.update_on_fill("AAPL", OrderSide.BUY, Decimal("100"), Decimal("5"))

    broker_positions = [
        Position(
            symbol="AAPL",
            quantity=Decimal("8"),
            avg_entry_price=Decimal("102"),
            current_price=Decimal("105"),
            unrealized_pnl=Decimal("24"),
            realized_pnl=Decimal("0"),
            strategy_id=None,
        )
    ]
    tracker.sync_positions(broker_positions)

    position = tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("8")
    assert position.avg_entry_price == Decimal("102")


def test_mark_price_updates_unrealized_pnl() -> None:
    tracker = PositionTracker()

    tracker.update_on_fill("AAPL", OrderSide.BUY, Decimal("100"), Decimal("10"))

    tracker.mark_price("AAPL", Decimal("105"))
    position = tracker.get("AAPL")
    assert position is not None
    assert position.unrealized_pnl == Decimal("50")

    tracker.mark_price("AAPL", Decimal("95"))
    position = tracker.get("AAPL")
    assert position is not None
    assert position.unrealized_pnl == Decimal("-50")

    tracker.mark_price("AAPL", Decimal("100"))
    position = tracker.get("AAPL")
    assert position is not None
    assert position.unrealized_pnl == Decimal("0")


def test_realized_pnl_accumulates_across_trades() -> None:
    tracker = PositionTracker()

    # Buy 10 at $100
    tracker.update_on_fill("AAPL", OrderSide.BUY, Decimal("100"), Decimal("10"))

    # Sell 5 at $110 -> realized = (110-100)*5 = 50
    tracker.update_on_fill("AAPL", OrderSide.SELL, Decimal("110"), Decimal("5"))
    position = tracker.get("AAPL")
    assert position is not None
    assert position.realized_pnl == Decimal("50")

    # Buy 5 more at $105 -> position = 10 shares, avg = (5*100 + 5*105)/10 = 102.5
    tracker.update_on_fill("AAPL", OrderSide.BUY, Decimal("105"), Decimal("5"))
    position = tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("10")
    assert position.avg_entry_price == Decimal("102.5")

    # Sell all 10 at $115 -> realized from this trade = (115-102.5)*10 = 125
    # Total realized = 50 + 125 = 175
    tracker.update_on_fill("AAPL", OrderSide.SELL, Decimal("115"), Decimal("10"))
    position = tracker.get("AAPL")
    assert position is not None
    assert position.realized_pnl == Decimal("175")
