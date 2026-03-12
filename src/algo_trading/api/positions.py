"""Position endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from algo_trading.order.models import Position
from algo_trading.system.engine import TradingEngine

from .dependencies import get_engine, require_access_token
from .models import ClosePositionRequest, ClosePositionResponse, PositionResponse

router = APIRouter(tags=["positions"], dependencies=[Depends(require_access_token)])


@router.get("/positions", response_model=list[PositionResponse])
def get_positions(
    engine: Annotated[TradingEngine, Depends(get_engine)],
) -> list[PositionResponse]:
    positions = engine.get_positions(open_only=True)
    return [_to_response(pos) for pos in positions]


@router.post("/positions/{symbol}/close", response_model=ClosePositionResponse)
async def close_position(
    symbol: str,
    payload: ClosePositionRequest,
    engine: Annotated[TradingEngine, Depends(get_engine)],
) -> ClosePositionResponse:
    try:
        order = await engine.close_position(
            symbol,
            requested_by="api",
            reason=payload.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return ClosePositionResponse(
        symbol=symbol.upper().strip(),
        order_id=order.id,
        status=order.status.value,
    )


def _to_response(position: Position) -> PositionResponse:
    return PositionResponse(
        symbol=position.symbol,
        quantity=position.quantity,
        avg_entry_price=position.avg_entry_price,
        current_price=position.current_price,
        unrealized_pnl=position.unrealized_pnl,
        realized_pnl=position.realized_pnl,
        strategy_id=position.strategy_id,
    )
