"""Strategy domain models: Signal, StrategyConfig, and StrategyContext.

These models define the data types that flow through the strategy plugin contract.
All prices and monetary values use Decimal (never float).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from algo_trading.shared.models import Bar, Timeframe

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class SignalType(StrEnum):
    """Types of trading signals a strategy can emit."""

    ENTRY_LONG = "ENTRY_LONG"
    ENTRY_SHORT = "ENTRY_SHORT"
    EXIT = "EXIT"
    SCALE_IN = "SCALE_IN"
    SCALE_OUT = "SCALE_OUT"


class SignalUrgency(StrEnum):
    """How urgently the signal should be executed.

    LOW — can wait for a better price (limit order).
    NORMAL — execute reasonably soon.
    HIGH — execute immediately (market order).
    """

    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"


# ---------------------------------------------------------------------------
# Signal Model
# ---------------------------------------------------------------------------


class Signal(BaseModel):
    """A trading signal emitted by a strategy.

    Signals are the *only* output a strategy produces. The strategy engine
    forwards them to the risk manager and order manager. Strategies must
    never create orders directly.

    All prices use Decimal. Quantity is always positive (the signal type
    determines direction).
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    signal_type: SignalType
    symbol: str = Field(..., min_length=1, max_length=10)
    quantity: int = Field(..., gt=0)
    price: Decimal | None = Field(
        default=None,
        description="Suggested limit price. None means market price.",
    )
    stop_loss: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description="Stop-loss price for the position.",
    )
    take_profit: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description="Take-profit price for the position.",
    )
    reason: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="Human-readable explanation of why the signal was generated.",
    )
    urgency: SignalUrgency = SignalUrgency.NORMAL
    strategy_id: str = Field(..., min_length=1, max_length=100)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(tz=UTC))
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Strategy-specific data (indicator values, scores, etc.).",
    )

    model_config = {"frozen": True}

    @field_validator("symbol")
    @classmethod
    def uppercase_symbol(cls, v: str) -> str:
        return v.upper().strip()

    @field_validator("timestamp")
    @classmethod
    def must_be_utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            msg = "Timestamp must be timezone-aware (UTC)"
            raise ValueError(msg)
        return v

    @model_validator(mode="after")
    def stop_loss_take_profit_consistency(self) -> Signal:
        """Validate that stop-loss and take-profit are on the correct side of price."""
        if self.price is None or self.price <= Decimal("0"):
            return self

        if self.signal_type in (SignalType.ENTRY_LONG, SignalType.SCALE_IN):
            if self.stop_loss is not None and self.stop_loss >= self.price:
                msg = f"Long stop_loss ({self.stop_loss}) must be below " f"price ({self.price})"
                raise ValueError(msg)
            if self.take_profit is not None and self.take_profit <= self.price:
                msg = (
                    f"Long take_profit ({self.take_profit}) must be above " f"price ({self.price})"
                )
                raise ValueError(msg)
        elif self.signal_type == SignalType.ENTRY_SHORT:
            if self.stop_loss is not None and self.stop_loss <= self.price:
                msg = f"Short stop_loss ({self.stop_loss}) must be above " f"price ({self.price})"
                raise ValueError(msg)
            if self.take_profit is not None and self.take_profit >= self.price:
                msg = (
                    f"Short take_profit ({self.take_profit}) must be below " f"price ({self.price})"
                )
                raise ValueError(msg)

        return self


# ---------------------------------------------------------------------------
# Strategy Configuration (per-strategy plugin config)
# ---------------------------------------------------------------------------


class StrategyPluginConfig(BaseModel):
    """Configuration for a single strategy plugin instance.

    This is the per-strategy config that gets passed to ``on_start()``.
    It is distinct from the engine-level ``StrategyConfig`` in
    ``config/models.py`` which controls the strategy engine itself.
    """

    name: str = Field(..., min_length=1, max_length=100)
    symbols: list[str] = Field(..., min_length=1)
    timeframe: Timeframe = Timeframe.MIN_1
    parameters: dict[str, Any] = Field(
        default_factory=dict,
        description="Strategy-specific tunable parameters (e.g., SMA window sizes).",
    )

    @field_validator("symbols")
    @classmethod
    def uppercase_symbols(cls, v: list[str]) -> list[str]:
        return [s.upper().strip() for s in v]


# ---------------------------------------------------------------------------
# Strategy Context (passed to on_start)
# ---------------------------------------------------------------------------


class PositionInfo(BaseModel):
    """Lightweight position snapshot provided to strategies.

    Strategies receive this for awareness only — they must not modify
    positions directly. Use Decimal for all monetary values.
    """

    symbol: str = Field(..., min_length=1, max_length=10)
    quantity: int = Field(default=0)
    avg_entry_price: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    current_price: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    unrealized_pnl: Decimal = Field(default=Decimal("0"))

    model_config = {"frozen": True}

    @field_validator("symbol")
    @classmethod
    def uppercase_symbol(cls, v: str) -> str:
        return v.upper().strip()


class StrategyContext(BaseModel):
    """Runtime context passed to a strategy's ``on_start()`` method.

    Provides everything a strategy needs to initialize:
    - Its own configuration (name, symbols, parameters)
    - Historical warmup bars so indicators can be primed
    - Current positions (read-only) for strategies that care about existing state
    """

    config: StrategyPluginConfig
    warmup_bars: dict[str, list[Bar]] = Field(
        default_factory=dict,
        description="Historical bars keyed by symbol, oldest first.",
    )
    positions: dict[str, PositionInfo] = Field(
        default_factory=dict,
        description="Current positions keyed by symbol (read-only).",
    )

    model_config = {"frozen": True}
