"""Unit tests for PDT (Pattern Day Trader) tracking."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from algo_trading.order.models import OrderSide
from algo_trading.regulatory.pdt_tracker import (
    DayTrade,
    PDTTracker,
)


def _dt(year: int, month: int, day: int, hour: int = 10) -> datetime:
    return datetime(year, month, day, hour, 0, tzinfo=UTC)


class TestDayTradeDetection:
    """Test that round-trip same-day trades are correctly detected."""

    def test_buy_then_sell_same_day_is_day_trade(self) -> None:
        tracker = PDTTracker()
        fill_time = _dt(2026, 3, 16, 10)

        # Open long
        result = tracker.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("150"),
            quantity=Decimal("10"),
            fill_time=fill_time,
        )
        assert result is None

        # Close long same day
        result = tracker.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("155"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 16, 14),
        )
        assert result is not None
        assert isinstance(result, DayTrade)
        assert result.symbol == "AAPL"
        assert result.trade_date == date(2026, 3, 16)
        assert result.open_side == OrderSide.BUY
        assert result.realized_pnl == Decimal("50")

    def test_sell_then_buy_same_day_is_day_trade(self) -> None:
        tracker = PDTTracker()
        fill_time = _dt(2026, 3, 16, 10)

        # Short
        result = tracker.on_fill(
            symbol="TSLA",
            side=OrderSide.SELL,
            price=Decimal("200"),
            quantity=Decimal("5"),
            fill_time=fill_time,
        )
        assert result is None

        # Cover same day
        result = tracker.on_fill(
            symbol="TSLA",
            side=OrderSide.BUY,
            price=Decimal("195"),
            quantity=Decimal("5"),
            fill_time=_dt(2026, 3, 16, 15),
        )
        assert result is not None
        assert result.open_side == OrderSide.SELL
        assert result.realized_pnl == Decimal("25")

    def test_buy_different_day_sell_is_not_day_trade(self) -> None:
        tracker = PDTTracker()

        tracker.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("150"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 16, 10),
        )

        result = tracker.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("155"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 17, 10),
        )
        assert result is None

    def test_different_symbols_not_matched(self) -> None:
        tracker = PDTTracker()
        fill_time = _dt(2026, 3, 16, 10)

        tracker.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("150"),
            quantity=Decimal("10"),
            fill_time=fill_time,
        )

        result = tracker.on_fill(
            symbol="MSFT",
            side=OrderSide.SELL,
            price=Decimal("300"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 16, 14),
        )
        assert result is None

    def test_partial_close_detected_as_day_trade(self) -> None:
        tracker = PDTTracker()
        fill_time = _dt(2026, 3, 16, 10)

        tracker.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("150"),
            quantity=Decimal("100"),
            fill_time=fill_time,
        )

        result = tracker.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("152"),
            quantity=Decimal("50"),
            fill_time=_dt(2026, 3, 16, 14),
        )
        assert result is not None
        assert result.quantity == Decimal("50")
        assert result.realized_pnl == Decimal("100")


class TestPDTStatus:
    """Test PDT status reporting and warnings."""

    def _make_day_trades(self, tracker: PDTTracker, count: int, start_date: date) -> None:
        """Create the specified number of day trades on consecutive days."""
        for i in range(count):
            trade_date = start_date + timedelta(days=i)
            fill_time = datetime(
                trade_date.year, trade_date.month, trade_date.day, 10, 0, tzinfo=UTC
            )

            tracker.on_fill(
                symbol="AAPL",
                side=OrderSide.BUY,
                price=Decimal("150"),
                quantity=Decimal("10"),
                fill_time=fill_time,
            )
            tracker.on_fill(
                symbol="AAPL",
                side=OrderSide.SELL,
                price=Decimal("151"),
                quantity=Decimal("10"),
                fill_time=datetime(
                    trade_date.year, trade_date.month, trade_date.day, 14, 0, tzinfo=UTC
                ),
            )

    def test_no_trades_no_flag(self) -> None:
        tracker = PDTTracker()
        status = tracker.get_status(equity=Decimal("50000"), as_of=date(2026, 3, 16))
        assert status.day_trade_count == 0
        assert not status.is_pdt_flagged
        assert status.warning is None

    def test_three_trades_warning(self) -> None:
        tracker = PDTTracker()
        self._make_day_trades(tracker, 3, date(2026, 3, 14))

        status = tracker.get_status(equity=Decimal("50000"), as_of=date(2026, 3, 16))
        assert status.day_trade_count == 3
        assert not status.is_pdt_flagged
        assert status.warning is not None
        assert "one more" in status.warning

    def test_four_trades_flagged(self) -> None:
        tracker = PDTTracker()
        self._make_day_trades(tracker, 4, date(2026, 3, 13))

        status = tracker.get_status(equity=Decimal("50000"), as_of=date(2026, 3, 16))
        assert status.day_trade_count == 4
        assert status.is_pdt_flagged
        assert status.warning is not None
        assert "Maintain equity" in status.warning

    def test_flagged_and_below_threshold(self) -> None:
        tracker = PDTTracker()
        self._make_day_trades(tracker, 4, date(2026, 3, 13))

        status = tracker.get_status(equity=Decimal("20000"), as_of=date(2026, 3, 16))
        assert status.is_pdt_flagged
        assert status.equity_below_threshold
        assert status.warning is not None
        assert "VIOLATION" in status.warning

    def test_cash_account_not_flagged(self) -> None:
        tracker = PDTTracker(is_margin_account=False)
        self._make_day_trades(tracker, 5, date(2026, 3, 12))

        status = tracker.get_status(equity=Decimal("10000"), as_of=date(2026, 3, 16))
        assert not status.is_pdt_flagged

    def test_old_trades_outside_window_not_counted(self) -> None:
        tracker = PDTTracker()
        # Trades from 10 days ago
        self._make_day_trades(tracker, 4, date(2026, 3, 5))

        status = tracker.get_status(equity=Decimal("50000"), as_of=date(2026, 3, 16))
        assert status.day_trade_count == 0
        assert not status.is_pdt_flagged

    def test_caution_below_threshold_approaching_limit(self) -> None:
        tracker = PDTTracker()
        self._make_day_trades(tracker, 2, date(2026, 3, 15))

        status = tracker.get_status(equity=Decimal("20000"), as_of=date(2026, 3, 16))
        assert status.day_trade_count == 2
        assert not status.is_pdt_flagged
        assert status.warning is not None
        assert "caution" in status.warning.lower()


class TestDayTradesProperty:
    def test_day_trades_returns_copies(self) -> None:
        tracker = PDTTracker()
        fill_time = _dt(2026, 3, 16, 10)

        tracker.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("150"),
            quantity=Decimal("10"),
            fill_time=fill_time,
        )
        tracker.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("155"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 16, 14),
        )

        trades = tracker.day_trades
        assert len(trades) == 1
        trades.clear()
        assert len(tracker.day_trades) == 1
