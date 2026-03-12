"""Pydantic request/response models for the FastAPI backend."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class APIModel(BaseModel):
    """Base model for API payloads."""

    model_config = ConfigDict(
        extra="forbid",
        from_attributes=True,
        json_encoders={Decimal: lambda v: str(v)},
    )


class TokenType(StrEnum):
    ACCESS = "access"
    REFRESH = "refresh"


class LoginRequest(APIModel):
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1, max_length=200)


class RefreshRequest(APIModel):
    refresh_token: str = Field(..., min_length=10)


class TokenResponse(APIModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105
    access_expires_at: datetime
    refresh_expires_at: datetime


class MFARequest(APIModel):
    code: str = Field(..., min_length=6, max_length=8)


class MFAResponse(APIModel):
    verified: bool
    timestamp: datetime


class AccountResponse(APIModel):
    account_value: Decimal
    buying_power: Decimal
    cash: Decimal
    positions_value: Decimal
    daily_pnl: Decimal
    daily_realized_pnl: Decimal
    daily_unrealized_pnl: Decimal
    as_of: datetime


class PositionResponse(APIModel):
    symbol: str
    quantity: Decimal
    avg_entry_price: Decimal
    current_price: Decimal
    unrealized_pnl: Decimal
    realized_pnl: Decimal
    strategy_id: str | None


class OrderResponse(APIModel):
    id: str
    broker_id: str | None
    client_order_id: str
    symbol: str
    side: str
    type: str
    quantity: Decimal
    limit_price: Decimal | None
    stop_price: Decimal | None
    time_in_force: str
    status: str
    filled_qty: Decimal
    avg_fill_price: Decimal | None
    strategy_id: str
    created_at: datetime
    updated_at: datetime


class TradeResponse(APIModel):
    symbol: str
    side: str
    quantity: Decimal
    entry_time: datetime | None
    exit_time: datetime | None
    entry_price: Decimal
    exit_price: Decimal
    pnl: Decimal
    slippage: Decimal
    fees: Decimal
    strategy_id: str


class CancelOrderResponse(APIModel):
    order_id: str
    broker_id: str | None
    status: str


class ClosePositionRequest(APIModel):
    reason: str = Field(default="manual_close", min_length=1, max_length=200)


class ClosePositionResponse(APIModel):
    symbol: str
    order_id: str
    status: str


class SystemStatusLevel(StrEnum):
    GREEN = "GREEN"
    YELLOW = "YELLOW"
    RED = "RED"


class SystemStatusResponse(APIModel):
    status: SystemStatusLevel
    details: dict[str, object]
    timestamp: datetime


class PortfolioUpdate(APIModel):
    account: AccountResponse
    positions: list[PositionResponse]


class KillSwitchActivateRequest(APIModel):
    reason: str = Field(default="manual_activation", min_length=1, max_length=200)
    operator: str | None = Field(default=None, max_length=100)
    mfa_code: str = Field(..., min_length=6, max_length=8)


class KillSwitchResetRequest(APIModel):
    reason: str = Field(default="manual_reset", min_length=1, max_length=200)
    operator: str = Field(default="api", min_length=1, max_length=100)
    mfa_code: str = Field(..., min_length=6, max_length=8)


class KillSwitchStatusResponse(APIModel):
    active: bool
    safe_mode: bool
    triggered_at: datetime | None
    triggered_by: str | None
    reason: str | None
    details: dict[str, object]
    reset_at: datetime | None
    reset_by: str | None
    reset_reason: str | None


class KillSwitchActivationResponse(APIModel):
    already_active: bool
    cancelled_orders: int
    close_orders: int
    status: KillSwitchStatusResponse


class KillSwitchResetResponse(APIModel):
    already_inactive: bool
    status: KillSwitchStatusResponse
