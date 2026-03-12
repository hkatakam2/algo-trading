"""WebSocket endpoints for real-time updates."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from algo_trading.config import get_settings
from algo_trading.system.engine import AccountSnapshot, TradingEngine

from .models import AccountResponse, PortfolioUpdate, PositionResponse
from .security import TokenService, TokenValidationError

router = APIRouter(tags=["ws"])


@router.websocket("/ws/positions")
async def positions_ws(websocket: WebSocket) -> None:
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4401)
        return

    token_service = getattr(websocket.app.state, "token_service", None)
    if token_service is None:
        try:
            token_service = TokenService(get_settings())
        except RuntimeError:
            await websocket.close(code=1011)
            return

    try:
        token_service.decode(token, expected_type="access")
    except TokenValidationError:
        await websocket.close(code=4401)
        return

    engine = getattr(websocket.app.state, "engine", None)
    if not isinstance(engine, TradingEngine):
        await websocket.close(code=1011)
        return

    await websocket.accept()

    try:
        while True:
            snapshot = await engine.get_account_snapshot()
            if snapshot is None:
                await websocket.send_json({"status": "account_unavailable"})
                await asyncio.sleep(2)
                continue

            positions = engine.get_positions(open_only=True)
            payload = PortfolioUpdate(
                account=_account_response(snapshot),
                positions=[
                    PositionResponse(
                        symbol=pos.symbol,
                        quantity=pos.quantity,
                        avg_entry_price=pos.avg_entry_price,
                        current_price=pos.current_price,
                        unrealized_pnl=pos.unrealized_pnl,
                        realized_pnl=pos.realized_pnl,
                        strategy_id=pos.strategy_id,
                    )
                    for pos in positions
                ],
            )
            await websocket.send_json(payload.model_dump(mode="json"))
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        return


def _account_response(snapshot: AccountSnapshot) -> AccountResponse:
    account = snapshot.account
    return AccountResponse(
        account_value=account.equity,
        buying_power=account.buying_power,
        cash=account.cash,
        positions_value=account.positions_value,
        daily_pnl=snapshot.daily_pnl,
        daily_realized_pnl=snapshot.daily_realized_pnl,
        daily_unrealized_pnl=snapshot.daily_unrealized_pnl,
        as_of=snapshot.as_of,
    )
