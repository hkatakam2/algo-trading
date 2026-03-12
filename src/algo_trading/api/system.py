"""System status endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from algo_trading.system.engine import TradingEngine

from .dependencies import get_engine, now_utc, require_access_token
from .models import SystemStatusLevel, SystemStatusResponse

router = APIRouter(tags=["system"], dependencies=[Depends(require_access_token)])


@router.get("/system/status", response_model=SystemStatusResponse)
def system_status(
    engine: Annotated[TradingEngine, Depends(get_engine)],
) -> SystemStatusResponse:
    kill_switch = engine.kill_switch.status()
    event_store_connected = engine.event_store.is_connected

    if not engine.is_running or kill_switch.active:
        level = SystemStatusLevel.RED
    elif not event_store_connected or kill_switch.safe_mode:
        level = SystemStatusLevel.YELLOW
    else:
        level = SystemStatusLevel.GREEN

    details = {
        "engine_running": engine.is_running,
        "kill_switch_active": kill_switch.active,
        "kill_switch_safe_mode": kill_switch.safe_mode,
        "event_store_connected": event_store_connected,
    }

    return SystemStatusResponse(status=level, details=details, timestamp=now_utc())
