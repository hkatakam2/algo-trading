"""Kill switch API endpoints for manual activation and reset."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request

from algo_trading.risk.kill_switch import KillSwitchService, KillSwitchStatus

from .dependencies import get_mfa_service, require_access_token
from .models import (
    KillSwitchActivateRequest,
    KillSwitchActivationResponse,
    KillSwitchResetRequest,
    KillSwitchResetResponse,
    KillSwitchStatusResponse,
)
from .security import MFAService

router = APIRouter(tags=["kill-switch"], dependencies=[Depends(require_access_token)])


def _get_kill_switch(request: Request) -> KillSwitchService:
    service = cast(KillSwitchService | None, getattr(request.app.state, "kill_switch", None))
    if service is None:
        raise HTTPException(status_code=503, detail="Kill switch not configured")
    return service


def _status_response(status: KillSwitchStatus) -> KillSwitchStatusResponse:
    return KillSwitchStatusResponse(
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


@router.get("/kill-switch", response_model=KillSwitchStatusResponse)
def get_kill_switch_status(request: Request) -> KillSwitchStatusResponse:
    service = _get_kill_switch(request)
    return _status_response(service.status())


@router.post("/kill-switch", response_model=KillSwitchActivationResponse)
def activate_kill_switch(
    request: Request,
    payload: KillSwitchActivateRequest,
    mfa_service: Annotated[MFAService, Depends(get_mfa_service)],
) -> KillSwitchActivationResponse:
    if not mfa_service.verify(payload.mfa_code, consume=True):
        raise HTTPException(status_code=403, detail="mfa_required")

    service = _get_kill_switch(request)
    details: dict[str, object] = {}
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
        status=_status_response(result.status),
    )


@router.post("/kill-switch/activate", response_model=KillSwitchActivationResponse)
def activate_kill_switch_alias(
    request: Request,
    payload: KillSwitchActivateRequest,
    mfa_service: Annotated[MFAService, Depends(get_mfa_service)],
) -> KillSwitchActivationResponse:
    return activate_kill_switch(request, payload, mfa_service)


@router.post("/kill-switch/reset", response_model=KillSwitchResetResponse)
def reset_kill_switch(
    request: Request,
    payload: KillSwitchResetRequest,
    mfa_service: Annotated[MFAService, Depends(get_mfa_service)],
) -> KillSwitchResetResponse:
    if not mfa_service.verify(payload.mfa_code, consume=True):
        raise HTTPException(status_code=403, detail="mfa_required")

    service = _get_kill_switch(request)
    result = service.reset(
        reset_by=payload.operator,
        reason=payload.reason,
    )
    return KillSwitchResetResponse(
        already_inactive=result.already_inactive,
        status=_status_response(result.status),
    )


def register_kill_switch_routes(app: FastAPI) -> None:
    """Mount kill switch routes on a FastAPI application."""
    app.include_router(router)
