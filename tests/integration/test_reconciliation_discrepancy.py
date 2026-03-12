"""Integration test for reconciliation discrepancy detection."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from algo_trading.config.models import PositionSizingConfig, TradingConfig
from algo_trading.order import OrderManager
from algo_trading.order.models import OrderSide, Position
from algo_trading.order.reconciliation import PositionReconciler

pytestmark = pytest.mark.integration


@pytest.mark.asyncio()
async def test_reconciliation_detects_discrepancy() -> None:
    order_manager = OrderManager(PositionSizingConfig())
    order_manager.position_tracker.update_on_fill(
        "AAPL", OrderSide.BUY, Decimal("100"), Decimal("10")
    )

    broker_position = Position(
        symbol="AAPL",
        quantity=Decimal("12"),
        avg_entry_price=Decimal("100"),
        current_price=Decimal("101"),
        unrealized_pnl=Decimal("12"),
        realized_pnl=Decimal("0"),
        strategy_id=None,
    )

    adapter = AsyncMock()
    adapter.get_positions = AsyncMock(return_value=[broker_position])

    reconciler = PositionReconciler(
        adapter,
        order_manager,
        trading=TradingConfig(enabled=True),
        now_fn=lambda: datetime(2026, 3, 11, 15, 0, tzinfo=UTC),
    )

    result = await reconciler.reconcile(reason="integration")

    assert result.ok is False
    assert result.discrepancies
    assert result.discrepancies[0].issue == "quantity_mismatch"
