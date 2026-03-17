"""Wash sale detection for tax reporting.

IRS wash sale rule: A loss on a sale of stock is disallowed if the taxpayer
acquires substantially identical stock within 30 calendar days before or after
the sale at a loss. The disallowed loss is added to the cost basis of the
replacement shares.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from algo_trading.logging import get_logger
from algo_trading.order.models import OrderSide

logger = get_logger("ORDER")

WASH_SALE_WINDOW_DAYS = 30


class WashSaleStatus(StrEnum):
    """Wash sale flag status."""

    FLAGGED = "FLAGGED"
    POTENTIAL = "POTENTIAL"


@dataclass(frozen=True)
class WashSaleFlag:
    """A flagged wash sale for tax reporting."""

    symbol: str
    loss_sale_date: date
    loss_amount: Decimal
    replacement_date: date
    replacement_price: Decimal
    replacement_quantity: Decimal
    disallowed_loss: Decimal
    adjusted_cost_basis: Decimal
    status: WashSaleStatus


@dataclass(frozen=True)
class _ClosedLot:
    """A closed lot (sale at a loss)."""

    symbol: str
    sale_date: date
    sale_price: Decimal
    quantity: Decimal
    cost_basis: Decimal
    realized_pnl: Decimal


@dataclass(frozen=True)
class _Purchase:
    """A purchase of shares."""

    symbol: str
    purchase_date: date
    price: Decimal
    quantity: Decimal


class WashSaleDetector:
    """Detects wash sales across trade history.

    Tracks all sales at a loss and subsequent/prior purchases of the
    same security within the 30-day window. Flags confirmed wash sales
    and calculates adjusted cost basis.
    """

    def __init__(self) -> None:
        self._closed_lots: list[_ClosedLot] = []
        self._purchases: list[_Purchase] = []
        self._flags: list[WashSaleFlag] = []

    def on_fill(
        self,
        *,
        symbol: str,
        side: OrderSide,
        price: Decimal,
        quantity: Decimal,
        fill_time: datetime,
        avg_entry_price: Decimal | None = None,
    ) -> WashSaleFlag | None:
        """Process a fill and check for wash sale conditions.

        For sells, records the lot and checks if a prior purchase within
        30 days creates a wash sale. For buys, checks if a prior loss sale
        within 30 days is now a wash sale.

        Returns a WashSaleFlag if a wash sale is detected.
        """
        symbol = symbol.upper().strip()
        fill_date = fill_time.date()

        if side == OrderSide.SELL and avg_entry_price is not None:
            realized = (price - avg_entry_price) * quantity
            if realized < Decimal("0"):
                lot = _ClosedLot(
                    symbol=symbol,
                    sale_date=fill_date,
                    sale_price=price,
                    quantity=quantity,
                    cost_basis=avg_entry_price,
                    realized_pnl=realized,
                )
                self._closed_lots.append(lot)

                # Check if any recent purchase makes this a wash sale
                return self._check_loss_against_purchases(lot)

        if side == OrderSide.BUY:
            purchase = _Purchase(
                symbol=symbol,
                purchase_date=fill_date,
                price=price,
                quantity=quantity,
            )
            self._purchases.append(purchase)

            # Check if this purchase triggers a wash sale on a recent loss
            return self._check_purchase_against_losses(purchase)

        return None

    @property
    def flags(self) -> list[WashSaleFlag]:
        """All detected wash sale flags."""
        return list(self._flags)

    def get_flags_for_symbol(self, symbol: str) -> list[WashSaleFlag]:
        """Return wash sale flags for a specific symbol."""
        symbol = symbol.upper().strip()
        return [f for f in self._flags if f.symbol == symbol]

    def get_flags_for_tax_year(self, year: int) -> list[WashSaleFlag]:
        """Return wash sale flags where the loss sale occurred in the given year."""
        return [f for f in self._flags if f.loss_sale_date.year == year]

    def _check_loss_against_purchases(self, lot: _ClosedLot) -> WashSaleFlag | None:
        """Check if a loss sale has a matching purchase within 30 days before."""
        window_start = lot.sale_date - timedelta(days=WASH_SALE_WINDOW_DAYS)
        for purchase in self._purchases:
            if (
                purchase.symbol == lot.symbol
                and window_start <= purchase.purchase_date <= lot.sale_date
            ):
                return self._create_flag(lot, purchase)
        return None

    def _check_purchase_against_losses(self, purchase: _Purchase) -> WashSaleFlag | None:
        """Check if a purchase matches a loss sale within 30 days before."""
        window_start = purchase.purchase_date - timedelta(days=WASH_SALE_WINDOW_DAYS)
        for lot in self._closed_lots:
            if (
                lot.symbol == purchase.symbol
                and window_start <= lot.sale_date <= purchase.purchase_date
                and not self._already_flagged(lot.symbol, lot.sale_date)
            ):
                return self._create_flag(lot, purchase)
        return None

    def _already_flagged(self, symbol: str, sale_date: date) -> bool:
        return any(f.symbol == symbol and f.loss_sale_date == sale_date for f in self._flags)

    def _create_flag(self, lot: _ClosedLot, purchase: _Purchase) -> WashSaleFlag:
        disallowed = abs(lot.realized_pnl)
        adjusted_basis = purchase.price + (disallowed / purchase.quantity)

        wash_flag = WashSaleFlag(
            symbol=lot.symbol,
            loss_sale_date=lot.sale_date,
            loss_amount=lot.realized_pnl,
            replacement_date=purchase.purchase_date,
            replacement_price=purchase.price,
            replacement_quantity=purchase.quantity,
            disallowed_loss=disallowed,
            adjusted_cost_basis=adjusted_basis,
            status=WashSaleStatus.FLAGGED,
        )
        self._flags.append(wash_flag)

        logger.warning(
            "wash_sale_detected",
            symbol=lot.symbol,
            loss_sale_date=str(lot.sale_date),
            loss_amount=str(lot.realized_pnl),
            replacement_date=str(purchase.purchase_date),
            disallowed_loss=str(disallowed),
            adjusted_cost_basis=str(adjusted_basis),
        )
        return wash_flag
