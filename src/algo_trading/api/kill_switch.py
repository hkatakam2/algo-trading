"""Kill switch API endpoints for manual activation and reset."""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from algo_trading.risk.kill_switch import KillSwitchService, KillSwitchStatus

router = APIRouter(tags=["kill-switch"])


class KillSwitchStatusResponse(BaseModel):
    active: bool
    safe_mode: bool
    triggered_at: datetime | None
    triggered_by: str | None
    reason: str | None
    details: dict[str, Any]
    reset_at: datetime | None
    reset_by: str | None
    reset_reason: str | None

    @classmethod
    def from_status(cls, status: KillSwitchStatus) -> KillSwitchStatusResponse:
        return cls(
            active=status.active,
            safe_mode=status.safe_mode,
            triggered_at=status.triggered_at,
            triggered_by=status.triggered_by,
            reason=status.reason,
            details=status.details,
            reset_at=status.reset_at,
            reset_by=status.reset_by,
            reset_reason=status.reset_reason,
        )


class KillSwitchActivateRequest(BaseModel):
    reason: str = Field(default="manual_activation", min_length=1, max_length=200)
    operator: str | None = Field(default=None, max_length=100)


class KillSwitchResetRequest(BaseModel):
    reason: str = Field(default="manual_reset", min_length=1, max_length=200)
    operator: str = Field(default="api", min_length=1, max_length=100)


class KillSwitchActivationResponse(BaseModel):
    already_active: bool
    cancelled_orders: int
    close_orders: int
    status: KillSwitchStatusResponse


class KillSwitchResetResponse(BaseModel):
    already_inactive: bool
    status: KillSwitchStatusResponse


def _get_kill_switch(request: Request) -> KillSwitchService:
    service = cast(KillSwitchService | None, getattr(request.app.state, "kill_switch", None))
    if service is None:
        raise HTTPException(status_code=503, detail="Kill switch not configured")
    return service


@router.get("/kill-switch", response_model=KillSwitchStatusResponse)
def get_kill_switch_status(request: Request) -> KillSwitchStatusResponse:
    service = _get_kill_switch(request)
    return KillSwitchStatusResponse.from_status(service.status())


@router.post("/kill-switch/activate", response_model=KillSwitchActivationResponse)
def activate_kill_switch(
    request: Request,
    payload: KillSwitchActivateRequest,
) -> KillSwitchActivationResponse:
    service = _get_kill_switch(request)
    details: dict[str, Any] = {}
    if payload.operator:
        details["operator"] = payload.operator
    result = service.activate(
        triggered_by="api",
        reason=payload.reason,
        details=details,
    )
    return KillSwitchActivationResponse(
        already_active=result.already_active,
        cancelled_orders=len(result.cancelled_order_ids),
        close_orders=len(result.close_order_ids),
        status=KillSwitchStatusResponse.from_status(result.status),
    )


@router.post("/kill-switch/reset", response_model=KillSwitchResetResponse)
def reset_kill_switch(
    request: Request,
    payload: KillSwitchResetRequest,
) -> KillSwitchResetResponse:
    service = _get_kill_switch(request)
    result = service.reset(
        reset_by=payload.operator,
        reason=payload.reason,
    )
    return KillSwitchResetResponse(
        already_inactive=result.already_inactive,
        status=KillSwitchStatusResponse.from_status(result.status),
    )


def register_kill_switch_routes(app: FastAPI) -> None:
    """Mount kill switch routes on a FastAPI application."""
    app.include_router(router)
