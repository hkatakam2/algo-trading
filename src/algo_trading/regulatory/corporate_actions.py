"""Corporate action handling: stock splits and dividends.

Subscribes to corporate action events and adjusts positions and
historical data accordingly.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from algo_trading.logging import get_logger
from algo_trading.order.models import Position

logger = get_logger("SYSTEM")


class CorporateActionType(StrEnum):
    """Types of corporate actions."""

    FORWARD_SPLIT = "FORWARD_SPLIT"
    REVERSE_SPLIT = "REVERSE_SPLIT"
    CASH_DIVIDEND = "CASH_DIVIDEND"
    STOCK_DIVIDEND = "STOCK_DIVIDEND"


@dataclass(frozen=True)
class CorporateAction:
    """A corporate action event."""

    symbol: str
    action_type: CorporateActionType
    ex_date: datetime
    # For splits: ratio numerator/denominator (e.g., 4-for-1 = ratio_from=1, ratio_to=4)
    ratio_from: Decimal = Decimal("1")
    ratio_to: Decimal = Decimal("1")
    # For dividends: per-share amount
    amount_per_share: Decimal = Decimal("0")


@dataclass(frozen=True)
class AdjustmentResult:
    """Result of applying a corporate action to a position."""

    symbol: str
    action_type: CorporateActionType
    original_quantity: Decimal
    adjusted_quantity: Decimal
    original_avg_entry: Decimal
    adjusted_avg_entry: Decimal
    dividend_income: Decimal = Decimal("0")


class CorporateActionHandler:
    """Handles corporate actions and adjusts positions accordingly."""

    def __init__(self) -> None:
        self._history: list[tuple[CorporateAction, AdjustmentResult]] = []

    def apply(self, action: CorporateAction, position: Position) -> AdjustmentResult:
        """Apply a corporate action to a position and return adjustment details.

        Does not mutate the Position (it is frozen). Returns an AdjustmentResult
        that callers use to create an updated Position.
        """
        if action.action_type in (
            CorporateActionType.FORWARD_SPLIT,
            CorporateActionType.REVERSE_SPLIT,
        ):
            result = self._apply_split(action, position)
        elif action.action_type == CorporateActionType.CASH_DIVIDEND:
            result = self._apply_cash_dividend(action, position)
        elif action.action_type == CorporateActionType.STOCK_DIVIDEND:
            result = self._apply_stock_dividend(action, position)
        else:
            msg = f"Unknown corporate action type: {action.action_type}"
            raise ValueError(msg)

        self._history.append((action, result))

        logger.info(
            "corporate_action_applied",
            symbol=action.symbol,
            action_type=action.action_type.value,
            original_qty=str(result.original_quantity),
            adjusted_qty=str(result.adjusted_quantity),
            original_avg_entry=str(result.original_avg_entry),
            adjusted_avg_entry=str(result.adjusted_avg_entry),
            dividend_income=str(result.dividend_income),
        )
        return result

    def adjust_historical_price(self, action: CorporateAction, price: Decimal) -> Decimal:
        """Adjust a historical price for a split action."""
        if action.action_type == CorporateActionType.FORWARD_SPLIT:
            ratio = action.ratio_from / action.ratio_to
            return (price * ratio).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if action.action_type == CorporateActionType.REVERSE_SPLIT:
            ratio = action.ratio_to / action.ratio_from
            return (price * ratio).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        return price

    @property
    def history(self) -> list[tuple[CorporateAction, AdjustmentResult]]:
        return list(self._history)

    @staticmethod
    def _apply_split(action: CorporateAction, position: Position) -> AdjustmentResult:
        if action.action_type == CorporateActionType.FORWARD_SPLIT:
            split_ratio = action.ratio_to / action.ratio_from
        else:
            split_ratio = action.ratio_from / action.ratio_to

        new_qty = (position.quantity * split_ratio).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        new_avg = (position.avg_entry_price / split_ratio).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_UP
        )

        return AdjustmentResult(
            symbol=action.symbol,
            action_type=action.action_type,
            original_quantity=position.quantity,
            adjusted_quantity=new_qty,
            original_avg_entry=position.avg_entry_price,
            adjusted_avg_entry=new_avg,
        )

    @staticmethod
    def _apply_cash_dividend(action: CorporateAction, position: Position) -> AdjustmentResult:
        dividend_income = action.amount_per_share * abs(position.quantity)

        return AdjustmentResult(
            symbol=action.symbol,
            action_type=action.action_type,
            original_quantity=position.quantity,
            adjusted_quantity=position.quantity,
            original_avg_entry=position.avg_entry_price,
            adjusted_avg_entry=position.avg_entry_price,
            dividend_income=dividend_income,
        )

    @staticmethod
    def _apply_stock_dividend(action: CorporateAction, position: Position) -> AdjustmentResult:
        dividend_ratio = action.ratio_to / action.ratio_from
        additional_shares = (position.quantity * (dividend_ratio - 1)).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
        new_qty = position.quantity + additional_shares

        # Adjust cost basis: total cost stays the same, spread over more shares
        total_cost = position.avg_entry_price * abs(position.quantity)
        new_avg = (
            (total_cost / abs(new_qty)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            if new_qty != 0
            else Decimal("0")
        )

        return AdjustmentResult(
            symbol=action.symbol,
            action_type=action.action_type,
            original_quantity=position.quantity,
            adjusted_quantity=new_qty,
            original_avg_entry=position.avg_entry_price,
            adjusted_avg_entry=new_avg,
        )
