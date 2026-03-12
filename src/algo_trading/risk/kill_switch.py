"""Kill switch service for emergency trading shutdowns.

Provides:
- Cancel all open orders
- Close all positions via market orders
- Disable new order submissions (safe mode)
- Emit emergency alerts
- Manual re-enable (explicit reset required)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from threading import Lock
from typing import Protocol

from algo_trading.config.models import OrderType
from algo_trading.logging import get_logger
from algo_trading.order import OrderManager
from algo_trading.order.models import Order, OrderSide, Position, TimeInForce


class EmergencyAlerter(Protocol):
    """Protocol for emergency alert delivery."""

    def send_emergency_alert(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, object],
    ) -> None: ...


class LoggerAlerter:
    """Default emergency alerter that logs alerts."""

    def __init__(self) -> None:
        self._logger = get_logger("SYSTEM")

    def send_emergency_alert(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, object],
    ) -> None:
        self._logger.error(
            "emergency_alert",
            title=title,
            message=message,
            details=details,
        )


class KillSwitch(Protocol):
    """Protocol for kill switch controllers."""

    @property
    def enabled(self) -> bool: ...

    @property
    def is_active(self) -> bool: ...

    @property
    def safe_mode(self) -> bool: ...

    @property
    def trading_enabled(self) -> bool: ...

    def status(self) -> KillSwitchStatus: ...

    def activate(
        self,
        *,
        triggered_by: str,
        reason: str,
        details: dict[str, object] | None = None,
    ) -> KillSwitchActivationResult: ...

    def reset(self, *, reset_by: str, reason: str) -> KillSwitchResetResult: ...


@dataclass(frozen=True)
class KillSwitchStatus:
    """Snapshot of kill switch state."""

    active: bool
    safe_mode: bool
    triggered_at: datetime | None
    triggered_by: str | None
    reason: str | None
    details: dict[str, object]
    reset_at: datetime | None
    reset_by: str | None
    reset_reason: str | None


@dataclass(frozen=True)
class KillSwitchActivationResult:
    """Outcome of kill switch activation."""

    already_active: bool
    cancelled_order_ids: list[str]
    close_order_ids: list[str]
    status: KillSwitchStatus


@dataclass(frozen=True)
class KillSwitchResetResult:
    """Outcome of kill switch reset."""

    already_inactive: bool
    status: KillSwitchStatus


class KillSwitchService:
    """In-memory kill switch controller."""

    def __init__(
        self,
        *,
        order_manager: OrderManager | None = None,
        alerter: EmergencyAlerter | None = None,
        on_cancel_order: Callable[[Order], None] | None = None,
        on_submit_order: Callable[[Order], None] | None = None,
    ) -> None:
        self._order_manager = order_manager
        self._alerter = alerter or LoggerAlerter()
        self._on_cancel_order = on_cancel_order
        self._on_submit_order = on_submit_order
        self._logger = get_logger("RISK")

        self._lock = Lock()
        self._active = False
        self._safe_mode = False
        self._triggered_at: datetime | None = None
        self._triggered_by: str | None = None
        self._reason: str | None = None
        self._details: dict[str, object] = {}
        self._reset_at: datetime | None = None
        self._reset_by: str | None = None
        self._reset_reason: str | None = None

    @property
    def enabled(self) -> bool:
        return True

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def safe_mode(self) -> bool:
        return self._safe_mode

    @property
    def trading_enabled(self) -> bool:
        return not self._active

    def status(self) -> KillSwitchStatus:
        return KillSwitchStatus(
            active=self._active,
            safe_mode=self._safe_mode,
            triggered_at=self._triggered_at,
            triggered_by=self._triggered_by,
            reason=self._reason,
            details=dict(self._details),
            reset_at=self._reset_at,
            reset_by=self._reset_by,
            reset_reason=self._reset_reason,
        )

    def activate(
        self,
        *,
        triggered_by: str,
        reason: str,
        details: dict[str, object] | None = None,
    ) -> KillSwitchActivationResult:
        with self._lock:
            if self._active:
                return KillSwitchActivationResult(
                    already_active=True,
                    cancelled_order_ids=[],
                    close_order_ids=[],
                    status=self.status(),
                )

            self._active = True
            self._safe_mode = True
            self._triggered_at = datetime.now(tz=UTC)
            self._triggered_by = triggered_by
            self._reason = reason
            self._details = details or {}

        cancelled_ids, close_ids = self._execute_emergency_actions(reason=reason)

        self._alerter.send_emergency_alert(
            title="Kill switch activated",
            message=reason,
            details={
                "triggered_by": triggered_by,
                "cancelled_orders": len(cancelled_ids),
                "close_orders": len(close_ids),
                "details": self._details,
            },
        )

        self._logger.error(
            "kill_switch_activated",
            triggered_by=triggered_by,
            reason=reason,
            cancelled_orders=len(cancelled_ids),
            close_orders=len(close_ids),
        )

        return KillSwitchActivationResult(
            already_active=False,
            cancelled_order_ids=cancelled_ids,
            close_order_ids=close_ids,
            status=self.status(),
        )

    def reset(
        self,
        *,
        reset_by: str,
        reason: str,
    ) -> KillSwitchResetResult:
        with self._lock:
            if not self._active:
                return KillSwitchResetResult(already_inactive=True, status=self.status())

            self._active = False
            self._safe_mode = False
            self._reset_at = datetime.now(tz=UTC)
            self._reset_by = reset_by
            self._reset_reason = reason

        self._logger.info(
            "kill_switch_reset",
            reset_by=reset_by,
            reason=reason,
        )

        return KillSwitchResetResult(already_inactive=False, status=self.status())

    # ------------------------------------------------------------------
    # Emergency actions
    # ------------------------------------------------------------------

    def _execute_emergency_actions(self, *, reason: str) -> tuple[list[str], list[str]]:
        cancelled_ids: list[str] = []
        close_order_ids: list[str] = []

        if self._order_manager is None:
            self._logger.warning("kill_switch_no_order_manager")
            return cancelled_ids, close_order_ids

        for order in self._order_manager.order_book.open_orders():
            try:
                self._order_manager.cancel_order(order.id)
                cancelled_ids.append(order.id)
                if self._on_cancel_order is not None:
                    self._on_cancel_order(order)
            except Exception as exc:
                self._logger.exception(
                    "kill_switch_cancel_failed",
                    order_id=order.id,
                    error=str(exc),
                )

        for position in self._order_manager.position_tracker.all_positions().values():
            if position.quantity == 0:
                continue
            close_order = self._build_close_order(position, reason=reason)
            self._order_manager.order_book.add(close_order)
            close_order_ids.append(close_order.id)
            if self._on_submit_order is not None:
                self._on_submit_order(close_order)

        return cancelled_ids, close_order_ids

    @staticmethod
    def _build_close_order(position: Position, *, reason: str) -> Order:
        quantity = position.quantity
        side = OrderSide.SELL if quantity > 0 else OrderSide.BUY
        order_qty = abs(quantity)
        intended = position.current_price if position.current_price > 0 else None
        tags = {
            "kill_switch": "true",
            "reason": reason,
        }
        return Order(
            symbol=position.symbol,
            side=side,
            type=OrderType.MARKET,
            quantity=order_qty,
            time_in_force=TimeInForce.DAY,
            strategy_id="kill-switch",
            intended_price=intended,
            tags=tags,
        )


class NullKillSwitch:
    """No-op kill switch used when the service is not configured."""

    @property
    def enabled(self) -> bool:
        return False

    @property
    def is_active(self) -> bool:
        return False

    @property
    def safe_mode(self) -> bool:
        return False

    @property
    def trading_enabled(self) -> bool:
        return True

    def status(self) -> KillSwitchStatus:
        return KillSwitchStatus(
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

    def activate(
        self,
        *,
        triggered_by: str,
        reason: str,
        details: dict[str, object] | None = None,
    ) -> KillSwitchActivationResult:
        return KillSwitchActivationResult(
            already_active=False,
            cancelled_order_ids=[],
            close_order_ids=[],
            status=self.status(),
        )

    def reset(self, *, reset_by: str, reason: str) -> KillSwitchResetResult:
        return KillSwitchResetResult(already_inactive=True, status=self.status())


def format_loss_pct(value: Decimal) -> str:
    """Format loss percentage for logging and event payloads."""
    return f"{(value * Decimal('100')).quantize(Decimal('0.01'))}%"
