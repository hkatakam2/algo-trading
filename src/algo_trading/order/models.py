"""Order domain models for the trading system.

Defines Order, Position, AccountInfo, and RiskEnvelope plus the supporting
enums. All monetary values use Decimal to avoid floating-point rounding
errors.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator, model_validator

from algo_trading.config.models import OrderType


class OrderSide(StrEnum):
    """Order direction."""

    BUY = "BUY"
    SELL = "SELL"


class TimeInForce(StrEnum):
    """Time-in-force instructions."""

    DAY = "DAY"
    GTC = "GTC"
    IOC = "IOC"
    FOK = "FOK"


class OrderStatus(StrEnum):
    """Order lifecycle states."""

    PENDING_NEW = "PENDING_NEW"
    NEW = "NEW"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    PENDING_CANCEL = "PENDING_CANCEL"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class Order(BaseModel):
    """Internal representation of an order."""

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    client_order_id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        description="Client-generated unique ID to prevent broker-side duplicates",
    )
    broker_id: str | None = Field(default=None, description="Broker-assigned identifier")
    symbol: str = Field(..., min_length=1, max_length=10)
    side: OrderSide
    type: OrderType
    quantity: Decimal = Field(..., gt=Decimal("0"))
    limit_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    stop_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    time_in_force: TimeInForce = TimeInForce.DAY
    status: OrderStatus = OrderStatus.PENDING_NEW
    filled_qty: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    avg_fill_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    strategy_id: str = Field(..., min_length=1, max_length=100)
    signal_id: str | None = Field(default=None, description="Originating Signal.id")
    intended_price: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description="Intended execution price from signal (for slippage tracking)",
    )
    parent_order_id: str | None = None
    bracket_id: str | None = Field(default=None, description="Bracket group identifier")
    oco_group_id: str | None = Field(default=None, description="OCO group identifier")
    tags: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(tz=UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(tz=UTC))

    @field_validator("symbol")
    @classmethod
    def uppercase_symbol(cls, v: str) -> str:
        return v.upper().strip()

    @field_validator("created_at", "updated_at")
    @classmethod
    def must_be_utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            msg = "Timestamp must be timezone-aware (UTC)"
            raise ValueError(msg)
        return v

    @model_validator(mode="after")
    def validate_prices_and_fills(self) -> Order:
        """Ensure required prices are provided and fill data is consistent."""

        if self.type in (OrderType.LIMIT, OrderType.STOP_LIMIT) and self.limit_price is None:
            msg = "limit_price required for LIMIT or STOP_LIMIT orders"
            raise ValueError(msg)

        if self.type in (OrderType.STOP, OrderType.STOP_LIMIT) and self.stop_price is None:
            msg = "stop_price required for STOP or STOP_LIMIT orders"
            raise ValueError(msg)

        if self.filled_qty > self.quantity:
            msg = "filled_qty cannot exceed quantity"
            raise ValueError(msg)

        if self.filled_qty > 0 and self.avg_fill_price is None:
            msg = "avg_fill_price required when filled_qty > 0"
            raise ValueError(msg)

        if self.avg_fill_price is not None and self.filled_qty == 0:
            msg = "filled_qty must be > 0 when avg_fill_price is set"
            raise ValueError(msg)

        if self.updated_at < self.created_at:
            msg = "updated_at cannot be earlier than created_at"
            raise ValueError(msg)

        return self


class Position(BaseModel):
    """Current position snapshot for a symbol."""

    symbol: str = Field(..., min_length=1, max_length=10)
    quantity: Decimal = Field(default=Decimal("0"))
    avg_entry_price: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    current_price: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    unrealized_pnl: Decimal = Field(default=Decimal("0"))
    realized_pnl: Decimal = Field(default=Decimal("0"))
    strategy_id: str | None = Field(default=None, min_length=1, max_length=100)

    model_config = {"frozen": True}

    @field_validator("symbol")
    @classmethod
    def uppercase_symbol(cls, v: str) -> str:
        return v.upper().strip()


class AccountInfo(BaseModel):
    """Account balances and buying power."""

    equity: Decimal = Field(..., ge=Decimal("0"))
    buying_power: Decimal = Field(..., ge=Decimal("0"))
    cash: Decimal = Field(..., ge=Decimal("0"))
    positions_value: Decimal = Field(..., ge=Decimal("0"))

    model_config = {"frozen": True}


class RiskEnvelope(BaseModel):
    """Hard risk limits enforced by the risk manager."""

    max_position_size_per_symbol: int = Field(..., ge=1)
    max_portfolio_exposure: Decimal = Field(..., gt=Decimal("0"), le=Decimal("1"))
    max_loss_per_trade: Decimal = Field(..., gt=Decimal("0"))
    max_daily_loss: Decimal = Field(..., gt=Decimal("0"))
    max_trades_per_day: int = Field(..., ge=1)
    max_open_positions: int = Field(..., ge=1)
    forbidden_symbols: list[str] = Field(default_factory=list)
    allowed_order_types: list[OrderType] = Field(..., min_length=1)
    max_order_value: Decimal = Field(..., gt=Decimal("0"))
    trading_hours_only: bool = True

    model_config = {"frozen": True}

    @field_validator("forbidden_symbols")
    @classmethod
    def uppercase_symbols(cls, v: list[str]) -> list[str]:
        return [s.upper().strip() for s in v]
