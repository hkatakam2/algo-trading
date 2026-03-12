"""Unit tests for KillSwitchService."""

from __future__ import annotations

from decimal import Decimal

from algo_trading.config.models import OrderType, PositionSizingConfig
from algo_trading.order import OrderManager
from algo_trading.order.models import Order, OrderSide, OrderStatus
from algo_trading.risk import KillSwitchService


class DummyAlerter:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def send_emergency_alert(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, object],
    ) -> None:
        self.calls.append(
            {
                "title": title,
                "message": message,
                "details": details,
            }
        )


def _make_order(*, qty: str, side: OrderSide = OrderSide.BUY) -> Order:
    return Order(
        symbol="AAPL",
        side=side,
        type=OrderType.MARKET,
        quantity=Decimal(qty),
        strategy_id="strat-1",
        status=OrderStatus.NEW,
    )


def test_activate_cancels_orders_and_closes_positions():
    order_manager = OrderManager(PositionSizingConfig())
    open_order = _make_order(qty="5")
    order_manager.order_book.add(open_order)

    filled_order = _make_order(qty="10")
    order_manager.order_book.add(filled_order)
    order_manager.apply_fill(
        filled_order.id,
        fill_qty=Decimal("10"),
        fill_price=Decimal("100"),
    )

    alerter = DummyAlerter()
    kill_switch = KillSwitchService(order_manager=order_manager, alerter=alerter)

    result = kill_switch.activate(triggered_by="test", reason="unit_test")

    assert result.already_active is False
    assert kill_switch.safe_mode is True
    assert kill_switch.is_active is True
    assert kill_switch.trading_enabled is False
    assert order_manager.order_book.get(open_order.id).status == OrderStatus.CANCELLED

    close_orders = [
        order
        for order in order_manager.order_book.all_orders()
        if order.tags.get("kill_switch") == "true"
    ]
    assert len(close_orders) == 1
    assert close_orders[0].side == OrderSide.SELL
    assert close_orders[0].quantity == Decimal("10")
    assert len(alerter.calls) == 1


def test_reset_reenables_trading():
    kill_switch = KillSwitchService()
    kill_switch.activate(triggered_by="test", reason="unit_test")

    result = kill_switch.reset(reset_by="test", reason="manual_reset")

    assert result.already_inactive is False
    assert kill_switch.is_active is False
    assert kill_switch.trading_enabled is True
