"""Order endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from algo_trading.order.models import Order
from algo_trading.system.engine import TradingEngine

from .dependencies import get_engine, require_access_token
from .models import CancelOrderResponse, OrderResponse

router = APIRouter(tags=["orders"], dependencies=[Depends(require_access_token)])


@router.get("/orders", response_model=list[OrderResponse])
def get_orders(
    engine: Annotated[TradingEngine, Depends(get_engine)],
) -> list[OrderResponse]:
    orders = engine.get_open_orders()
    return [_to_response(order) for order in orders]


@router.post("/orders/{order_id}/cancel", response_model=CancelOrderResponse)
async def cancel_order(
    order_id: str,
    engine: Annotated[TradingEngine, Depends(get_engine)],
) -> CancelOrderResponse:
    order = engine.get_order(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="order_not_found")

    try:
        order = await engine.cancel_order(order_id, reason="manual_cancel")
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"cancel_failed: {exc}") from exc

    return CancelOrderResponse(
        order_id=order.id,
        broker_id=order.broker_id,
        status=order.status.value,
    )


def _to_response(order: Order) -> OrderResponse:
    return OrderResponse(
        id=order.id,
        broker_id=order.broker_id,
        client_order_id=order.client_order_id,
        symbol=order.symbol,
        side=order.side.value,
        type=order.type.value,
        quantity=order.quantity,
        limit_price=order.limit_price,
        stop_price=order.stop_price,
        time_in_force=order.time_in_force.value,
        status=order.status.value,
        filled_qty=order.filled_qty,
        avg_fill_price=order.avg_fill_price,
        strategy_id=order.strategy_id,
        created_at=order.created_at,
        updated_at=order.updated_at,
    )
