"""Integration tests for the signal → risk → order → fill pipeline."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from algo_trading.config.models import (
    PositionSizingConfig,
    RiskConfig,
    SymbolsConfig,
    TradingConfig,
)
from algo_trading.order import OrderManager
from algo_trading.order.models import AccountInfo
from algo_trading.risk import PortfolioState, RiskManager
from algo_trading.strategy.models import Signal, SignalType, SignalUrgency

pytestmark = pytest.mark.integration


def test_signal_to_fill_updates_position() -> None:
    order_manager = OrderManager(PositionSizingConfig())
    risk_manager = RiskManager(
        risk=RiskConfig(),
        symbols=SymbolsConfig(watchlist=["AAPL"]),
        trading=TradingConfig(enabled=True),
    )

    account = AccountInfo(
        equity=Decimal("100000"),
        buying_power=Decimal("100000"),
        cash=Decimal("100000"),
        positions_value=Decimal("0"),
    )

    signal = Signal(
        signal_type=SignalType.ENTRY_LONG,
        symbol="AAPL",
        quantity=10,
        price=None,
        reason="integration test",
        urgency=SignalUrgency.NORMAL,
        strategy_id="strat-1",
    )

    orders = order_manager.create_orders_from_signal(
        signal=signal,
        account=account,
        market_price=Decimal("100"),
    )
    entry_order = orders[0]

    state = PortfolioState(
        account=account,
        positions=order_manager.position_tracker.all_positions(),
        open_orders=[],
        recent_orders=[],
        daily_realized_pnl=Decimal("0"),
        daily_unrealized_pnl=Decimal("0"),
        trades_today=0,
        halted_symbols=set(),
        market_prices={"AAPL": Decimal("100")},
        now=datetime(2026, 3, 11, 10, 0, tzinfo=ZoneInfo("US/Eastern")),
    )

    decision = risk_manager.evaluate(entry_order, state)
    assert decision.approved is True

    order_manager.acknowledge_order(entry_order.id)
    order_manager.apply_fill(entry_order.id, fill_qty=Decimal("10"), fill_price=Decimal("101"))

    position = order_manager.position_tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("10")
    assert position.avg_entry_price == Decimal("101")
    assert position.realized_pnl == Decimal("0")
