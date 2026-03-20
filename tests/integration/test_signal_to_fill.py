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


def test_risk_rejects_when_buying_power_insufficient() -> None:
    order_manager = OrderManager(PositionSizingConfig())
    risk_manager = RiskManager(
        risk=RiskConfig(),
        symbols=SymbolsConfig(watchlist=["AAPL"]),
        trading=TradingConfig(enabled=True),
    )

    # Use high equity so portfolio exposure check passes, but low buying_power
    # so the buying_power_check specifically fails.
    account = AccountInfo(
        equity=Decimal("100000"),
        buying_power=Decimal("100"),
        cash=Decimal("100"),
        positions_value=Decimal("0"),
    )

    signal = Signal(
        signal_type=SignalType.ENTRY_LONG,
        symbol="AAPL",
        quantity=10,
        price=Decimal("150"),
        reason="test buying power rejection",
        urgency=SignalUrgency.NORMAL,
        strategy_id="strat-1",
    )

    orders = order_manager.create_orders_from_signal(
        signal=signal,
        account=account,
        market_price=Decimal("150"),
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
        market_prices={"AAPL": Decimal("150")},
        now=datetime(2026, 3, 11, 10, 0, tzinfo=ZoneInfo("US/Eastern")),
    )

    decision = risk_manager.evaluate(entry_order, state)
    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "buying_power_check"


def test_risk_rejects_when_position_limit_exceeded() -> None:
    order_manager = OrderManager(PositionSizingConfig())
    risk_manager = RiskManager(
        risk=RiskConfig(max_position_size_per_symbol=5),
        symbols=SymbolsConfig(watchlist=["AAPL"]),
        trading=TradingConfig(enabled=True),
    )

    account = AccountInfo(
        equity=Decimal("100000"),
        buying_power=Decimal("100000"),
        cash=Decimal("100000"),
        positions_value=Decimal("0"),
    )

    # First, buy 5 shares and fill them to establish a position
    signal1 = Signal(
        signal_type=SignalType.ENTRY_LONG,
        symbol="AAPL",
        quantity=5,
        price=None,
        reason="first entry",
        urgency=SignalUrgency.NORMAL,
        strategy_id="strat-1",
    )

    orders1 = order_manager.create_orders_from_signal(
        signal=signal1,
        account=account,
        market_price=Decimal("100"),
    )
    order_manager.acknowledge_order(orders1[0].id)
    order_manager.apply_fill(orders1[0].id, fill_qty=Decimal("5"), fill_price=Decimal("100"))

    # Now try to buy another 5 shares
    signal2 = Signal(
        signal_type=SignalType.ENTRY_LONG,
        symbol="AAPL",
        quantity=5,
        price=None,
        reason="second entry exceeding limit",
        urgency=SignalUrgency.NORMAL,
        strategy_id="strat-1",
    )

    orders2 = order_manager.create_orders_from_signal(
        signal=signal2,
        account=account,
        market_price=Decimal("100"),
    )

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

    decision = risk_manager.evaluate(orders2[0], state)
    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "position_limit_check"


def test_risk_rejects_when_daily_loss_exceeded() -> None:
    order_manager = OrderManager(PositionSizingConfig())
    risk_manager = RiskManager(
        risk=RiskConfig(max_daily_loss=Decimal("500")),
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
        reason="test daily loss rejection",
        urgency=SignalUrgency.NORMAL,
        strategy_id="strat-1",
    )

    orders = order_manager.create_orders_from_signal(
        signal=signal,
        account=account,
        market_price=Decimal("100"),
    )

    state = PortfolioState(
        account=account,
        positions=order_manager.position_tracker.all_positions(),
        open_orders=[],
        recent_orders=[],
        daily_realized_pnl=Decimal("-600"),
        daily_unrealized_pnl=Decimal("0"),
        trades_today=0,
        halted_symbols=set(),
        market_prices={"AAPL": Decimal("100")},
        now=datetime(2026, 3, 11, 10, 0, tzinfo=ZoneInfo("US/Eastern")),
    )

    decision = risk_manager.evaluate(orders[0], state)
    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "daily_loss_check"


def test_partial_fill_updates_position_correctly() -> None:
    order_manager = OrderManager(PositionSizingConfig())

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
        reason="test partial fills",
        urgency=SignalUrgency.NORMAL,
        strategy_id="strat-1",
    )

    orders = order_manager.create_orders_from_signal(
        signal=signal,
        account=account,
        market_price=Decimal("100"),
    )
    entry_order = orders[0]
    order_manager.acknowledge_order(entry_order.id)

    # First partial fill: 3 shares at $101
    updated_order = order_manager.apply_fill(
        entry_order.id, fill_qty=Decimal("3"), fill_price=Decimal("101")
    )
    position = order_manager.position_tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("3")
    assert updated_order.status == "PARTIALLY_FILLED"

    # Second fill: remaining 7 shares at $102
    updated_order = order_manager.apply_fill(
        entry_order.id, fill_qty=Decimal("7"), fill_price=Decimal("102")
    )
    position = order_manager.position_tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("10")
    assert updated_order.status == "FILLED"

    # Verify weighted average entry price: (3*101 + 7*102) / 10 = 101.7
    assert position.avg_entry_price == Decimal("101.7")


def test_risk_rejects_halted_symbol() -> None:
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
        reason="test halted symbol rejection",
        urgency=SignalUrgency.NORMAL,
        strategy_id="strat-1",
    )

    orders = order_manager.create_orders_from_signal(
        signal=signal,
        account=account,
        market_price=Decimal("100"),
    )

    state = PortfolioState(
        account=account,
        positions=order_manager.position_tracker.all_positions(),
        open_orders=[],
        recent_orders=[],
        daily_realized_pnl=Decimal("0"),
        daily_unrealized_pnl=Decimal("0"),
        trades_today=0,
        halted_symbols={"AAPL"},
        market_prices={"AAPL": Decimal("100")},
        now=datetime(2026, 3, 11, 10, 0, tzinfo=ZoneInfo("US/Eastern")),
    )

    decision = risk_manager.evaluate(orders[0], state)
    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "symbol_check"


def test_full_pipeline_buy_then_exit() -> None:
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

    # Step 1: Buy 10 AAPL
    buy_signal = Signal(
        signal_type=SignalType.ENTRY_LONG,
        symbol="AAPL",
        quantity=10,
        price=None,
        reason="entry for exit test",
        urgency=SignalUrgency.NORMAL,
        strategy_id="strat-1",
    )

    buy_orders = order_manager.create_orders_from_signal(
        signal=buy_signal,
        account=account,
        market_price=Decimal("100"),
    )
    buy_order = buy_orders[0]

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

    decision = risk_manager.evaluate(buy_order, state)
    assert decision.approved is True

    order_manager.acknowledge_order(buy_order.id)
    order_manager.apply_fill(buy_order.id, fill_qty=Decimal("10"), fill_price=Decimal("101"))

    position = order_manager.position_tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("10")
    assert position.avg_entry_price == Decimal("101")

    # Step 2: Exit all 10 AAPL at $110
    exit_signal = Signal(
        signal_type=SignalType.EXIT,
        symbol="AAPL",
        quantity=10,
        price=None,
        reason="take profit",
        urgency=SignalUrgency.NORMAL,
        strategy_id="strat-1",
    )

    exit_orders = order_manager.create_orders_from_signal(
        signal=exit_signal,
        account=account,
        market_price=Decimal("110"),
    )
    exit_order = exit_orders[0]

    state_after_buy = PortfolioState(
        account=account,
        positions=order_manager.position_tracker.all_positions(),
        open_orders=[],
        recent_orders=[],
        daily_realized_pnl=Decimal("0"),
        daily_unrealized_pnl=Decimal("0"),
        trades_today=1,
        halted_symbols=set(),
        market_prices={"AAPL": Decimal("110")},
        now=datetime(2026, 3, 11, 10, 0, tzinfo=ZoneInfo("US/Eastern")),
    )

    decision = risk_manager.evaluate(exit_order, state_after_buy)
    assert decision.approved is True

    order_manager.acknowledge_order(exit_order.id)
    order_manager.apply_fill(exit_order.id, fill_qty=Decimal("10"), fill_price=Decimal("110"))

    position = order_manager.position_tracker.get("AAPL")
    assert position is not None
    assert position.quantity == Decimal("0")
    # realized_pnl = (110 - 101) * 10 = 90
    assert position.realized_pnl == Decimal("90")
