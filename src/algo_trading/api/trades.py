"""Trade endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from algo_trading.config import get_settings
from algo_trading.reports.eod import EODReportGenerator, TradeRecord
from algo_trading.system.engine import TradingEngine

from .dependencies import get_engine, require_access_token
from .models import TradeResponse

router = APIRouter(tags=["trades"], dependencies=[Depends(require_access_token)])


@router.get("/trades", response_model=list[TradeResponse])
async def get_trades(
    engine: Annotated[TradingEngine, Depends(get_engine)],
) -> list[TradeResponse]:
    settings = get_settings()
    if not engine.event_store.is_connected:
        raise HTTPException(status_code=503, detail="event_store_unavailable")
    generator = EODReportGenerator(engine.event_store, timezone=settings.trading.timezone)
    try:
        report = await generator.generate()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"trades_unavailable: {exc}") from exc

    return [_to_response(trade) for trade in report.trades]


def _to_response(trade: TradeRecord) -> TradeResponse:
    return TradeResponse(
        symbol=trade.symbol,
        side=trade.side,
        quantity=trade.quantity,
        entry_time=trade.entry_time,
        exit_time=trade.exit_time,
        entry_price=trade.entry_price,
        exit_price=trade.exit_price,
        pnl=trade.pnl,
        slippage=trade.slippage,
        fees=trade.fees,
        strategy_id=trade.strategy_id,
    )
