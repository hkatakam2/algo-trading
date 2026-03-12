from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from algo_trading.config.models import (
    PositionSizingConfig,
    ReconciliationConfig,
    TradingConfig,
)
from algo_trading.order import OrderManager
from algo_trading.order.models import OrderSide, Position
from algo_trading.order.reconciliation import PositionReconciler
from algo_trading.risk.kill_switch import (
    KillSwitchActivationResult,
    KillSwitchResetResult,
    KillSwitchStatus,
)


class RecordingAlerter:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def send_reconciliation_alert(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, object],
    ) -> None:
        self.calls.append({"title": title, "message": message, "details": details})


class RecordingKillSwitch:
    def __init__(self) -> None:
        self.activation_calls: list[dict[str, object]] = []
        self._status = KillSwitchStatus(
            active=False,
            safe_mode=False,
            triggered_at=None,
            triggered_by=None,
            reason=None,
            details={},
            reset_at=None,
            reset_by=None,
            reset_reason=None,
        )

    @property
    def enabled(self) -> bool:  # pragma: no cover - protocol compliance
        return True

    @property
    def is_active(self) -> bool:  # pragma: no cover - protocol compliance
        return self._status.active

    @property
    def safe_mode(self) -> bool:  # pragma: no cover - protocol compliance
        return False

    @property
    def trading_enabled(self) -> bool:  # pragma: no cover - protocol compliance
        return not self._status.active

    def status(self) -> KillSwitchStatus:
        return self._status

    def activate(
        self,
        *,
        triggered_by: str,
        reason: str,
        details: dict[str, object] | None = None,
    ) -> KillSwitchActivationResult:
        self._status = KillSwitchStatus(
            active=True,
            safe_mode=False,
            triggered_at=None,
            triggered_by=triggered_by,
            reason=reason,
            details=details or {},
            reset_at=None,
            reset_by=None,
            reset_reason=None,
        )
        self.activation_calls.append(
            {
                "triggered_by": triggered_by,
                "reason": reason,
                "details": details,
            }
        )
        return KillSwitchActivationResult(
            already_active=False,
            cancelled_order_ids=[],
            close_order_ids=[],
            status=self._status,
        )

    def reset(self, *, reset_by: str, reason: str) -> KillSwitchResetResult:  # pragma: no cover
        self._status = KillSwitchStatus(
            active=False,
            safe_mode=False,
            triggered_at=None,
            triggered_by=None,
            reason=None,
            details={},
            reset_at=None,
            reset_by=reset_by,
            reset_reason=reason,
        )
        return KillSwitchResetResult(already_inactive=False, status=self._status)


def _build_reconciler(
    now: datetime,
    config: ReconciliationConfig | None = None,
) -> PositionReconciler:
    adapter = AsyncMock()
    adapter.get_positions = AsyncMock(return_value=[])
    om = OrderManager(PositionSizingConfig())
    return PositionReconciler(
        adapter,
        om,
        trading=TradingConfig(enabled=True),
        config=config,
        now_fn=lambda: now,
    )


@pytest.mark.asyncio()
async def test_reconcile_matches_positions() -> None:
    om = OrderManager(PositionSizingConfig())
    om.position_tracker.update_on_fill("AAPL", OrderSide.BUY, Decimal("100"), Decimal("10"))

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

    recon = PositionReconciler(
        adapter,
        om,
        trading=TradingConfig(enabled=True),
        now_fn=lambda: datetime(2026, 3, 11, 15, 0, tzinfo=UTC),
    )

    result = await recon.reconcile(reason="startup")

    assert result.ok is True
    assert result.discrepancies == []
    adapter.get_positions.assert_awaited_once()


@pytest.mark.asyncio()
async def test_reconcile_detects_quantity_mismatch_and_triggers_handlers() -> None:
    om = OrderManager(PositionSizingConfig())
    om.position_tracker.update_on_fill("MSFT", OrderSide.BUY, Decimal("50"), Decimal("5"))

    broker_position = Position(
        symbol="MSFT",
        quantity=Decimal("100"),
        avg_entry_price=Decimal("5"),
        current_price=Decimal("5"),
        unrealized_pnl=Decimal("0"),
        realized_pnl=Decimal("0"),
        strategy_id=None,
    )

    adapter = AsyncMock()
    adapter.get_positions = AsyncMock(return_value=[broker_position])

    alerter = RecordingAlerter()
    kill_switch = RecordingKillSwitch()
    config = ReconciliationConfig(trigger_kill_switch_on_discrepancy=True)

    recon = PositionReconciler(
        adapter,
        om,
        trading=TradingConfig(enabled=True),
        config=config,
        kill_switch=kill_switch,
        alerter=alerter,
        now_fn=lambda: datetime(2026, 3, 11, 15, 0, tzinfo=UTC),
    )

    result = await recon.reconcile(reason="periodic")

    assert result.ok is False
    assert result.discrepancies[0].issue == "quantity_mismatch"
    assert alerter.calls
    assert kill_switch.activation_calls


def test_next_periodic_run_respects_market_hours() -> None:
    tz = ZoneInfo("US/Eastern")

    # Before market open → expect open time
    now_pre_open = datetime(2026, 3, 11, 8, 15, tzinfo=tz).astimezone(UTC)
    recon = _build_reconciler(now_pre_open)
    next_run = recon.next_periodic_run(now_pre_open)
    expected = datetime(2026, 3, 11, 9, 30, tzinfo=tz).astimezone(UTC)
    assert next_run == expected

    # During market hours → interval forward
    now_during = datetime(2026, 3, 11, 11, 10, tzinfo=tz).astimezone(UTC)
    recon = _build_reconciler(now_during)
    next_run = recon.next_periodic_run(now_during)
    assert next_run == now_during + timedelta(minutes=60)

    # After market close → next trading day open
    now_after_close = datetime(2026, 3, 11, 18, 0, tzinfo=tz).astimezone(UTC)
    recon = _build_reconciler(now_after_close)
    next_run = recon.next_periodic_run(now_after_close)
    expected_next_day_open = datetime(2026, 3, 12, 9, 30, tzinfo=tz).astimezone(UTC)
    assert next_run == expected_next_day_open


def test_next_end_of_day_run_uses_close_plus_grace() -> None:
    tz = ZoneInfo("US/Eastern")
    now = datetime(2026, 3, 11, 12, 0, tzinfo=tz).astimezone(UTC)
    config = ReconciliationConfig(eod_grace_minutes=5)
    recon = _build_reconciler(now, config=config)

    next_run = recon.next_end_of_day_run(now)
    expected = datetime(2026, 3, 11, 16, 0, tzinfo=tz).astimezone(UTC) + timedelta(minutes=5)
    assert next_run == expected
