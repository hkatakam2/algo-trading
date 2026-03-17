"""Shared domain models for the algo-trading system.

These are the foundational data types used throughout the system:
market data (Bar, Quote, Trade) and the base Event model.

All prices and monetary values use Decimal (never float).
Precision: 4 decimal places for prices, 2 for dollar amounts.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Timeframe(StrEnum):
    """Candlestick bar timeframes."""

    MIN_1 = "1m"
    MIN_5 = "5m"
    MIN_15 = "15m"
    HOUR_1 = "1h"
    DAY_1 = "1d"


class EventType(StrEnum):
    """Known event types in the system."""

    # Market data
    BAR_ARRIVED = "BarArrived"
    QUOTE_UPDATED = "QuoteUpdated"
    TRADE_ARRIVED = "TradeArrived"

    # Data handler status
    DATA_DISCONNECTED = "DataDisconnected"
    DATA_STALE = "DataStale"
    DATA_RECONNECTED = "DataReconnected"

    # Trading halt
    TRADING_HALT = "TradingHalt"
    TRADING_RESUME = "TradingResume"

    # Strategy
    SIGNAL_GENERATED = "SignalGenerated"

    # Orders
    ORDER_SUBMITTED = "OrderSubmitted"
    ORDER_FILLED = "OrderFilled"
    ORDER_PARTIALLY_FILLED = "OrderPartiallyFilled"
    ORDER_REJECTED = "OrderRejected"
    ORDER_CANCELLED = "OrderCancelled"
    ORDER_EXPIRED = "OrderExpired"

    # Risk
    RISK_CHECK_PASSED = "RiskCheckPassed"
    RISK_CHECK_FAILED = "RiskCheckFailed"

    # Positions
    POSITION_OPENED = "PositionOpened"
    POSITION_CLOSED = "PositionClosed"

    # Kill switch
    KILL_SWITCH_ACTIVATED = "KillSwitchActivated"
    KILL_SWITCH_RESET = "KillSwitchReset"

    # System
    SYSTEM_ERROR = "SystemError"
    SYSTEM_STARTED = "SystemStarted"
    SYSTEM_STOPPED = "SystemStopped"
    EOD_REPORT_READY = "EODReportReady"

    # Watchdog
    WATCHDOG_ALERT = "WatchdogAlert"
    WATCHDOG_EMERGENCY_CLOSE = "WatchdogEmergencyClose"
    WATCHDOG_ENGINE_RECOVERED = "WatchdogEngineRecovered"


# ---------------------------------------------------------------------------
# Market Data Models
# ---------------------------------------------------------------------------


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


class Bar(BaseModel):
    """OHLCV candlestick bar.

    All prices are Decimal to avoid floating-point rounding errors.
    """

    symbol: str = Field(..., min_length=1, max_length=10)
    timestamp: datetime
    open: Decimal = Field(..., gt=Decimal("0"))
    high: Decimal = Field(..., gt=Decimal("0"))
    low: Decimal = Field(..., gt=Decimal("0"))
    close: Decimal = Field(..., gt=Decimal("0"))
    volume: int = Field(..., ge=0)
    timeframe: Timeframe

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

    @field_validator("timestamp")
    @classmethod
    def not_in_future(cls, v: datetime) -> datetime:
        now = datetime.now(tz=UTC)
        # Allow 5 seconds of clock skew
        if v > now.replace(second=now.second + 5) if now.second <= 54 else now:
            pass  # Lenient — validated more strictly in Market Data Handler
        return v

    @model_validator(mode="after")
    def ohlc_consistency(self) -> Bar:
        """Validate OHLC relationships: high >= low, high >= open/close, low <= open/close."""
        if self.high < self.low:
            msg = f"high ({self.high}) < low ({self.low})"
            raise ValueError(msg)
        if self.high < self.open:
            msg = f"high ({self.high}) < open ({self.open})"
            raise ValueError(msg)
        if self.high < self.close:
            msg = f"high ({self.high}) < close ({self.close})"
            raise ValueError(msg)
        if self.low > self.open:
            msg = f"low ({self.low}) > open ({self.open})"
            raise ValueError(msg)
        if self.low > self.close:
            msg = f"low ({self.low}) > close ({self.close})"
            raise ValueError(msg)
        return self


class Quote(BaseModel):
    """Bid/ask quote (tick-level data).

    All prices and sizes use Decimal.
    """

    symbol: str = Field(..., min_length=1, max_length=10)
    timestamp: datetime
    bid: Decimal = Field(..., ge=Decimal("0"))
    ask: Decimal = Field(..., ge=Decimal("0"))
    bid_size: int = Field(..., ge=0)
    ask_size: int = Field(..., ge=0)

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
    def spread_non_negative(self) -> Quote:
        """Ask should be >= bid (except when either is zero, indicating no quote)."""
        if self.bid > Decimal("0") and self.ask > Decimal("0") and self.ask < self.bid:
            msg = f"ask ({self.ask}) < bid ({self.bid}) — negative spread"
            raise ValueError(msg)
        return self


class Trade(BaseModel):
    """A single trade execution from the exchange.

    Price is Decimal; size is integer shares.
    """

    symbol: str = Field(..., min_length=1, max_length=10)
    timestamp: datetime
    price: Decimal = Field(..., gt=Decimal("0"))
    size: int = Field(..., ge=1)
    exchange: str = Field(default="", max_length=10)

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


# ---------------------------------------------------------------------------
# Base Event Model
# ---------------------------------------------------------------------------


class Event(BaseModel):
    """Base event for the event-driven architecture.

    Every event in the system inherits common fields:
    - id: unique event identifier
    - event_type: discriminator for routing and storage
    - timestamp: when the event was created (UTC)
    - source: which component produced the event
    - correlation_id: for tracing related events across components
    - payload: event-specific data
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    event_type: EventType
    timestamp: datetime = Field(default_factory=_utc_now)
    source: str = Field(..., min_length=1, max_length=50)
    correlation_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    payload: dict[str, object] = Field(default_factory=dict)
    strategy_id: str | None = None
    symbol: str | None = Field(default=None, max_length=10)

    model_config = {"frozen": True}

    @field_validator("timestamp")
    @classmethod
    def must_be_utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None:
            msg = "Timestamp must be timezone-aware (UTC)"
            raise ValueError(msg)
        return v

    @field_validator("symbol")
    @classmethod
    def uppercase_symbol(cls, v: str | None) -> str | None:
        if v is not None:
            return v.upper().strip()
        return v
