"""Account endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from algo_trading.system.engine import AccountSnapshot, TradingEngine

from .dependencies import get_engine, require_access_token
from .models import AccountResponse

router = APIRouter(tags=["account"], dependencies=[Depends(require_access_token)])


@router.get("/account", response_model=AccountResponse)
async def get_account(
    engine: Annotated[TradingEngine, Depends(get_engine)],
) -> AccountResponse:
    snapshot = await engine.get_account_snapshot()
    if snapshot is None:
        raise HTTPException(status_code=503, detail="account_unavailable")
    return _to_response(snapshot)


def _to_response(snapshot: AccountSnapshot) -> AccountResponse:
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
