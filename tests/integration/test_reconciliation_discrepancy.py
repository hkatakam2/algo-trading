"""Integration test for reconciliation discrepancy detection."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from algo_trading.config.models import PositionSizingConfig, ReconciliationConfig, TradingConfig
from algo_trading.order import OrderManager
from algo_trading.order.models import OrderSide, Position
from algo_trading.order.reconciliation import PositionReconciler
from algo_trading.risk.kill_switch import KillSwitchService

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


@pytest.mark.asyncio()
async def test_reconciliation_passes_when_positions_match() -> None:
    order_manager = OrderManager(PositionSizingConfig())
    order_manager.position_tracker.update_on_fill(
        "AAPL", OrderSide.BUY, Decimal("100"), Decimal("10")
    )

    broker_position = Position(
        symbol="AAPL",
        quantity=Decimal("10"),
        avg_entry_price=Decimal("100"),
        current_price=Decimal("101"),
        unrealized_pnl=Decimal("10"),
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

    assert result.ok is True
    assert len(result.discrepancies) == 0


@pytest.mark.asyncio()
async def test_reconciliation_detects_avg_entry_price_mismatch() -> None:
    order_manager = OrderManager(PositionSizingConfig())
    order_manager.position_tracker.update_on_fill(
        "AAPL", OrderSide.BUY, Decimal("100"), Decimal("10")
    )

    broker_position = Position(
        symbol="AAPL",
        quantity=Decimal("10"),
        avg_entry_price=Decimal("105"),
        current_price=Decimal("101"),
        unrealized_pnl=Decimal("-40"),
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
    assert len(result.discrepancies) == 1
    assert result.discrepancies[0].issue == "avg_entry_mismatch"
    assert result.discrepancies[0].symbol == "AAPL"
    assert result.discrepancies[0].internal_avg_entry_price == Decimal("100")
    assert result.discrepancies[0].broker_avg_entry_price == Decimal("105")


@pytest.mark.asyncio()
async def test_reconciliation_detects_missing_broker_position() -> None:
    order_manager = OrderManager(PositionSizingConfig())
    order_manager.position_tracker.update_on_fill(
        "AAPL", OrderSide.BUY, Decimal("100"), Decimal("10")
    )

    adapter = AsyncMock()
    adapter.get_positions = AsyncMock(return_value=[])

    reconciler = PositionReconciler(
        adapter,
        order_manager,
        trading=TradingConfig(enabled=True),
        now_fn=lambda: datetime(2026, 3, 11, 15, 0, tzinfo=UTC),
    )

    result = await reconciler.reconcile(reason="integration")

    assert result.ok is False
    assert len(result.discrepancies) == 1
    assert result.discrepancies[0].issue == "quantity_mismatch"
    assert result.discrepancies[0].symbol == "AAPL"
    assert result.discrepancies[0].internal_quantity == Decimal("10")
    assert result.discrepancies[0].broker_quantity == Decimal("0")


@pytest.mark.asyncio()
async def test_reconciliation_detects_extra_broker_position() -> None:
    order_manager = OrderManager(PositionSizingConfig())

    broker_position = Position(
        symbol="AAPL",
        quantity=Decimal("5"),
        avg_entry_price=Decimal("100"),
        current_price=Decimal("101"),
        unrealized_pnl=Decimal("5"),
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
    assert len(result.discrepancies) == 1
    assert result.discrepancies[0].issue == "quantity_mismatch"
    assert result.discrepancies[0].symbol == "AAPL"
    assert result.discrepancies[0].internal_quantity == Decimal("0")
    assert result.discrepancies[0].broker_quantity == Decimal("5")


@pytest.mark.asyncio()
async def test_reconciliation_multi_symbol() -> None:
    order_manager = OrderManager(PositionSizingConfig())
    order_manager.position_tracker.update_on_fill(
        "AAPL", OrderSide.BUY, Decimal("150"), Decimal("10")
    )
    order_manager.position_tracker.update_on_fill(
        "MSFT", OrderSide.BUY, Decimal("300"), Decimal("20")
    )

    broker_aapl = Position(
        symbol="AAPL",
        quantity=Decimal("10"),
        avg_entry_price=Decimal("150"),
        current_price=Decimal("155"),
        unrealized_pnl=Decimal("50"),
        realized_pnl=Decimal("0"),
        strategy_id=None,
    )
    broker_msft = Position(
        symbol="MSFT",
        quantity=Decimal("25"),
        avg_entry_price=Decimal("300"),
        current_price=Decimal("305"),
        unrealized_pnl=Decimal("125"),
        realized_pnl=Decimal("0"),
        strategy_id=None,
    )

    adapter = AsyncMock()
    adapter.get_positions = AsyncMock(return_value=[broker_aapl, broker_msft])

    reconciler = PositionReconciler(
        adapter,
        order_manager,
        trading=TradingConfig(enabled=True),
        now_fn=lambda: datetime(2026, 3, 11, 15, 0, tzinfo=UTC),
    )

    result = await reconciler.reconcile(reason="integration")

    assert result.ok is False
    assert len(result.discrepancies) == 1
    assert result.discrepancies[0].symbol == "MSFT"
    assert result.discrepancies[0].issue == "quantity_mismatch"
    assert result.discrepancies[0].internal_quantity == Decimal("20")
    assert result.discrepancies[0].broker_quantity == Decimal("25")


@pytest.mark.asyncio()
async def test_reconciliation_triggers_kill_switch_on_discrepancy() -> None:
    order_manager = OrderManager(PositionSizingConfig())
    order_manager.position_tracker.update_on_fill(
        "AAPL", OrderSide.BUY, Decimal("100"), Decimal("10")
    )

    broker_position = Position(
        symbol="AAPL",
        quantity=Decimal("15"),
        avg_entry_price=Decimal("100"),
        current_price=Decimal("101"),
        unrealized_pnl=Decimal("15"),
        realized_pnl=Decimal("0"),
        strategy_id=None,
    )

    adapter = AsyncMock()
    adapter.get_positions = AsyncMock(return_value=[broker_position])

    ks = KillSwitchService()

    reconciler = PositionReconciler(
        adapter,
        order_manager,
        trading=TradingConfig(enabled=True),
        now_fn=lambda: datetime(2026, 3, 11, 15, 0, tzinfo=UTC),
        config=ReconciliationConfig(trigger_kill_switch_on_discrepancy=True),
        kill_switch=ks,
    )

    result = await reconciler.reconcile(reason="integration")

    assert result.ok is False
    assert result.discrepancies[0].issue == "quantity_mismatch"
    assert ks.is_active is True
