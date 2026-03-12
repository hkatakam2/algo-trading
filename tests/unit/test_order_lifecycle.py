"""Unit tests for order lifecycle state transitions."""

from __future__ import annotations

from decimal import Decimal

import pytest

from algo_trading.config.models import OrderType, PositionSizingConfig
from algo_trading.order import OrderManager
from algo_trading.order.models import Order, OrderSide, OrderStatus


def _make_order(*, quantity: Decimal = Decimal("5")) -> Order:
    return Order(
        symbol="AAPL",
        side=OrderSide.BUY,
        type=OrderType.MARKET,
        quantity=quantity,
        strategy_id="strat-1",
        status=OrderStatus.PENDING_NEW,
    )


def test_order_lifecycle_partial_and_full_fill() -> None:
    om = OrderManager(PositionSizingConfig())
    order = _make_order()
    om.order_book.add(order)

    om.acknowledge_order(order.id)
    assert order.status == OrderStatus.NEW

    om.apply_fill(order.id, fill_qty=Decimal("2"), fill_price=Decimal("100"))
    assert order.status == OrderStatus.PARTIALLY_FILLED
    assert order.filled_qty == Decimal("2")
    assert order.avg_fill_price == Decimal("100")

    om.apply_fill(order.id, fill_qty=Decimal("3"), fill_price=Decimal("110"))
    assert order.status == OrderStatus.FILLED
    assert order.filled_qty == Decimal("5")
    assert order.avg_fill_price == Decimal("106")


def test_order_reject_transition() -> None:
    om = OrderManager(PositionSizingConfig())
    order = _make_order(quantity=Decimal("1"))
    om.order_book.add(order)

    om.acknowledge_order(order.id)
    om.reject_order(order.id)

    assert order.status == OrderStatus.REJECTED


def test_invalid_transition_after_filled() -> None:
    om = OrderManager(PositionSizingConfig())
    order = _make_order(quantity=Decimal("1"))
    om.order_book.add(order)

    om.acknowledge_order(order.id)
    om.apply_fill(order.id, fill_qty=Decimal("1"), fill_price=Decimal("100"))

    with pytest.raises(ValueError):
        om.cancel_order(order.id)
