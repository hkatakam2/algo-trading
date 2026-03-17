"""Unit tests for wash sale detection."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from algo_trading.order.models import OrderSide
from algo_trading.regulatory.wash_sale import (
    WashSaleDetector,
    WashSaleFlag,
    WashSaleStatus,
)


def _dt(year: int, month: int, day: int, hour: int = 10) -> datetime:
    return datetime(year, month, day, hour, 0, tzinfo=UTC)


class TestWashSaleDetection:
    """Test wash sale detection scenarios."""

    def test_sell_at_loss_then_buy_within_30_days(self) -> None:
        detector = WashSaleDetector()

        # Sell at a loss
        result = detector.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("140"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 1),
            avg_entry_price=Decimal("150"),
        )
        # No replacement yet
        assert result is None

        # Buy back within 30 days
        result = detector.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("142"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 15),
        )
        assert result is not None
        assert isinstance(result, WashSaleFlag)
        assert result.status == WashSaleStatus.FLAGGED
        assert result.symbol == "AAPL"
        assert result.loss_amount == Decimal("-100")
        assert result.disallowed_loss == Decimal("100")
        assert result.adjusted_cost_basis == Decimal("152")

    def test_buy_then_sell_at_loss_is_wash_sale(self) -> None:
        detector = WashSaleDetector()

        # Buy replacement first
        detector.on_fill(
            symbol="MSFT",
            side=OrderSide.BUY,
            price=Decimal("290"),
            quantity=Decimal("5"),
            fill_time=_dt(2026, 3, 1),
        )

        # Sell at a loss within 30 days after the purchase
        result = detector.on_fill(
            symbol="MSFT",
            side=OrderSide.SELL,
            price=Decimal("280"),
            quantity=Decimal("5"),
            fill_time=_dt(2026, 3, 10),
            avg_entry_price=Decimal("300"),
        )
        assert result is not None
        assert result.symbol == "MSFT"
        assert result.loss_amount == Decimal("-100")
        assert result.disallowed_loss == Decimal("100")

    def test_no_wash_sale_outside_30_day_window(self) -> None:
        detector = WashSaleDetector()

        # Sell at a loss
        detector.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("140"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 1, 1),
            avg_entry_price=Decimal("150"),
        )

        # Buy back after 31 days
        result = detector.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("142"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 2, 2),
        )
        assert result is None

    def test_no_wash_sale_on_profit(self) -> None:
        detector = WashSaleDetector()

        # Sell at a profit
        result = detector.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("160"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 1),
            avg_entry_price=Decimal("150"),
        )
        assert result is None

        # Buy back
        result = detector.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("158"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 5),
        )
        assert result is None
        assert len(detector.flags) == 0

    def test_different_symbols_no_wash_sale(self) -> None:
        detector = WashSaleDetector()

        # Sell AAPL at a loss
        detector.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("140"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 1),
            avg_entry_price=Decimal("150"),
        )

        # Buy MSFT
        result = detector.on_fill(
            symbol="MSFT",
            side=OrderSide.BUY,
            price=Decimal("300"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 5),
        )
        assert result is None

    def test_adjusted_cost_basis_calculation(self) -> None:
        detector = WashSaleDetector()

        # Loss of $500 on 10 shares ($50/share loss)
        detector.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("100"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 1),
            avg_entry_price=Decimal("150"),
        )

        # Buy 10 shares at $105
        result = detector.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("105"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 10),
        )
        assert result is not None
        assert result.disallowed_loss == Decimal("500")
        # Adjusted basis = $105 + ($500 / 10) = $155
        assert result.adjusted_cost_basis == Decimal("155")

    def test_no_duplicate_flag(self) -> None:
        detector = WashSaleDetector()

        detector.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("140"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 1),
            avg_entry_price=Decimal("150"),
        )

        # First buy — triggers wash sale
        result1 = detector.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("142"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 5),
        )
        assert result1 is not None

        # Second buy — should NOT re-flag the same loss sale
        result2 = detector.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("143"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 10),
        )
        assert result2 is None
        assert len(detector.flags) == 1


class TestWashSaleFiltering:
    def test_flags_for_symbol(self) -> None:
        detector = WashSaleDetector()

        for symbol in ("AAPL", "MSFT"):
            detector.on_fill(
                symbol=symbol,
                side=OrderSide.SELL,
                price=Decimal("140"),
                quantity=Decimal("10"),
                fill_time=_dt(2026, 3, 1),
                avg_entry_price=Decimal("150"),
            )
            detector.on_fill(
                symbol=symbol,
                side=OrderSide.BUY,
                price=Decimal("142"),
                quantity=Decimal("10"),
                fill_time=_dt(2026, 3, 5),
            )

        assert len(detector.get_flags_for_symbol("AAPL")) == 1
        assert len(detector.get_flags_for_symbol("MSFT")) == 1

    def test_flags_for_tax_year(self) -> None:
        detector = WashSaleDetector()

        # 2025 wash sale
        detector.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("140"),
            quantity=Decimal("10"),
            fill_time=_dt(2025, 12, 15),
            avg_entry_price=Decimal("150"),
        )
        detector.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("142"),
            quantity=Decimal("10"),
            fill_time=_dt(2025, 12, 20),
        )

        # 2026 wash sale
        detector.on_fill(
            symbol="AAPL",
            side=OrderSide.SELL,
            price=Decimal("140"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 1),
            avg_entry_price=Decimal("150"),
        )
        detector.on_fill(
            symbol="AAPL",
            side=OrderSide.BUY,
            price=Decimal("142"),
            quantity=Decimal("10"),
            fill_time=_dt(2026, 3, 5),
        )

        assert len(detector.get_flags_for_tax_year(2025)) == 1
        assert len(detector.get_flags_for_tax_year(2026)) == 1
