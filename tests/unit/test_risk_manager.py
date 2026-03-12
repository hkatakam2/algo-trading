"""Unit tests for RiskManager."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from algo_trading.config.models import OrderType, RiskConfig, SymbolsConfig, TradingConfig
from algo_trading.order.models import AccountInfo, Order, OrderSide, Position
from algo_trading.risk import KillSwitchService, PortfolioState, RiskCheckStatus, RiskManager


def _make_order(
    *,
    symbol: str = "AAPL",
    side: OrderSide = OrderSide.BUY,
    order_type: OrderType = OrderType.MARKET,
    quantity: Decimal = Decimal("10"),
    limit_price: Decimal | None = None,
) -> Order:
    return Order(
        symbol=symbol,
        side=side,
        type=order_type,
        quantity=quantity,
        limit_price=limit_price,
        strategy_id="strat-1",
    )


def _make_state(
    *,
    now: datetime,
    account: AccountInfo | None = None,
    positions: dict[str, Position] | None = None,
    market_price: Decimal = Decimal("100"),
    trades_today: int = 0,
    daily_realized_pnl: Decimal = Decimal("0"),
    daily_unrealized_pnl: Decimal = Decimal("0"),
    halted: set[str] | None = None,
    recent_orders: list[Order] | None = None,
) -> PortfolioState:
    account = account or AccountInfo(
        equity=Decimal("100000"),
        buying_power=Decimal("50000"),
        cash=Decimal("50000"),
        positions_value=Decimal("20000"),
    )
    return PortfolioState(
        account=account,
        positions=positions or {},
        market_prices={"AAPL": market_price},
        trades_today=trades_today,
        daily_realized_pnl=daily_realized_pnl,
        daily_unrealized_pnl=daily_unrealized_pnl,
        halted_symbols=halted or set(),
        recent_orders=recent_orders or [],
        now=now,
    )


def _make_manager(
    *,
    risk: RiskConfig | None = None,
    symbols: SymbolsConfig | None = None,
    kill_switch: KillSwitchService | None = None,
) -> RiskManager:
    return RiskManager(
        risk=risk or RiskConfig(),
        symbols=symbols or SymbolsConfig(watchlist=["AAPL"]),
        trading=TradingConfig(enabled=True),
        kill_switch=kill_switch,
    )


def _market_open_time() -> datetime:
    return datetime(2026, 3, 11, 10, 0, tzinfo=ZoneInfo("US/Eastern"))


def _check(decision, name: str):
    return next(check for check in decision.checks if check.name == name)


def test_approve_order():
    manager = _make_manager()
    order = _make_order()
    state = _make_state(now=_market_open_time())

    decision = manager.evaluate(order, state)

    assert decision.approved is True
    assert decision.failed_check is None
    assert all(check.status == RiskCheckStatus.PASSED for check in decision.checks)


@pytest.mark.parametrize("check_name", list(RiskManager._CHECKS))
def test_each_risk_check_passes_when_conditions_met(check_name: str) -> None:
    manager = _make_manager()
    order = _make_order()
    state = _make_state(now=_market_open_time())

    decision = manager.evaluate(order, state)

    check = _check(decision, check_name)
    assert check.status == RiskCheckStatus.PASSED


def test_time_check_blocks_outside_hours():
    manager = _make_manager()
    order = _make_order()
    state = _make_state(now=datetime(2026, 3, 11, 8, 0, tzinfo=ZoneInfo("US/Eastern")))

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "time_check"
    assert decision.checks[1].status == RiskCheckStatus.SKIPPED


def test_symbol_forbidden():
    manager = _make_manager(symbols=SymbolsConfig(watchlist=["AAPL"], forbidden=["TSLA"]))
    order = _make_order(symbol="TSLA")
    state = _make_state(now=_market_open_time())

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "symbol_check"
    assert decision.failed_check.reason == "symbol_forbidden"


def test_symbol_not_in_watchlist():
    manager = _make_manager(symbols=SymbolsConfig(watchlist=["MSFT"]))
    order = _make_order()
    state = _make_state(now=_market_open_time())

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.reason == "symbol_not_in_watchlist"


def test_symbol_halted():
    manager = _make_manager()
    order = _make_order()
    state = _make_state(now=_market_open_time(), halted={"AAPL"})

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.reason == "symbol_halted"


def test_order_sanity_limit_price_deviation():
    manager = _make_manager(risk=RiskConfig(max_limit_price_deviation_pct=Decimal("0.05")))
    order = _make_order(order_type=OrderType.LIMIT, limit_price=Decimal("120"))
    state = _make_state(now=_market_open_time(), market_price=Decimal("100"))

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "order_sanity_check"
    assert decision.failed_check.reason == "limit_price_deviation"


def test_position_limit_check():
    manager = _make_manager(risk=RiskConfig(max_position_size_per_symbol=100))
    order = _make_order(quantity=Decimal("20"))
    positions = {
        "AAPL": Position(symbol="AAPL", quantity=Decimal("90"), avg_entry_price=Decimal("100"))
    }
    state = _make_state(now=_market_open_time(), positions=positions)

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "position_limit_check"


def test_portfolio_exposure_check():
    manager = _make_manager(
        risk=RiskConfig(max_portfolio_exposure=Decimal("0.8"), max_position_size_per_symbol=1000)
    )
    order = _make_order(quantity=Decimal("200"))
    account = AccountInfo(
        equity=Decimal("100000"),
        buying_power=Decimal("50000"),
        cash=Decimal("50000"),
        positions_value=Decimal("70000"),
    )
    state = _make_state(now=_market_open_time(), account=account, market_price=Decimal("100"))

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "portfolio_exposure_check"


def test_daily_loss_check():
    manager = _make_manager(risk=RiskConfig(max_daily_loss=Decimal("1000")))
    order = _make_order()
    state = _make_state(
        now=_market_open_time(),
        daily_realized_pnl=Decimal("-1100"),
        daily_unrealized_pnl=Decimal("0"),
    )

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "daily_loss_check"


def test_trade_count_check():
    manager = _make_manager(risk=RiskConfig(max_trades_per_day=20))
    order = _make_order()
    state = _make_state(now=_market_open_time(), trades_today=20)

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "trade_count_check"


def test_buying_power_check():
    manager = _make_manager(
        risk=RiskConfig(max_position_size_per_symbol=1000, max_portfolio_exposure=Decimal("1.0"))
    )
    order = _make_order(quantity=Decimal("200"))
    account = AccountInfo(
        equity=Decimal("100000"),
        buying_power=Decimal("5000"),
        cash=Decimal("5000"),
        positions_value=Decimal("20000"),
    )
    state = _make_state(now=_market_open_time(), account=account, market_price=Decimal("100"))

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "buying_power_check"


def test_max_order_value_check():
    manager = _make_manager(
        risk=RiskConfig(
            max_order_value=Decimal("5000"),
            max_position_size_per_symbol=1000,
            max_portfolio_exposure=Decimal("1.0"),
        )
    )
    order = _make_order(quantity=Decimal("200"))
    state = _make_state(now=_market_open_time(), market_price=Decimal("100"))

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "max_order_value_check"


def test_duplicate_order_check():
    manager = _make_manager(risk=RiskConfig(duplicate_order_window_seconds=10))
    order = _make_order()
    now = _market_open_time()
    prior = _make_order()
    prior = prior.model_copy(update={"created_at": now})
    state = _make_state(now=now, recent_orders=[prior])

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "duplicate_order_check"


def test_kill_switch_triggers_on_daily_loss_pct():
    kill_switch = KillSwitchService()
    manager = _make_manager(kill_switch=kill_switch)
    order = _make_order()
    state = _make_state(
        now=_market_open_time(),
        daily_realized_pnl=Decimal("-6000"),
        daily_unrealized_pnl=Decimal("0"),
    )

    decision = manager.evaluate(order, state)

    assert decision.approved is False
    assert decision.failed_check is not None
    assert decision.failed_check.name == "kill_switch_check"
    assert decision.failed_check.reason == "kill_switch_triggered"
    assert kill_switch.is_active is True
