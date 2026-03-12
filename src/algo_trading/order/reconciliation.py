"""Position reconciliation service.

Provides:
- Startup reconciliation against broker positions
- Periodic reconciliation during market hours
- End-of-day reconciliation after market close
- Discrepancy alerts and optional kill-switch trigger

The broker is always treated as the source of truth.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Protocol
from zoneinfo import ZoneInfo

from algo_trading.config.calendar import classify_date
from algo_trading.config.models import ReconciliationConfig, TradingConfig
from algo_trading.execution.broker import BrokerAdapter
from algo_trading.logging import get_logger
from algo_trading.order.manager import OrderManager
from algo_trading.order.models import Position
from algo_trading.risk.kill_switch import (
    KillSwitch,
    KillSwitchActivationResult,
    NullKillSwitch,
)

logger = get_logger("RISK")

_PRICE_QUANT = Decimal("0.0001")


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PositionDiscrepancy:
    """A single symbol-level position mismatch."""

    symbol: str
    issue: str  # e.g., quantity_mismatch, avg_entry_mismatch
    internal_quantity: Decimal
    broker_quantity: Decimal
    internal_avg_entry_price: Decimal
    broker_avg_entry_price: Decimal


@dataclass(frozen=True)
class ReconciliationResult:
    """Outcome of a reconciliation run."""

    timestamp: datetime
    reason: str
    discrepancies: list[PositionDiscrepancy]
    broker_positions: dict[str, Position]
    internal_positions: dict[str, Position]

    @property
    def ok(self) -> bool:
        return not self.discrepancies


# ---------------------------------------------------------------------------
# Alerting
# ---------------------------------------------------------------------------


class ReconciliationAlerter(Protocol):
    """Protocol for reconciliation alerts."""

    def send_reconciliation_alert(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, object],
    ) -> None: ...


class LoggerReconciliationAlerter:
    """Default alerter that logs discrepancies."""

    def __init__(self) -> None:
        self._logger = get_logger("SYSTEM")

    def send_reconciliation_alert(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, object],
    ) -> None:
        self._logger.error(
            "reconciliation_alert",
            title=title,
            message=message,
            details=details,
        )


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class PositionReconciler:
    """Compares broker positions against internal state.

    Parameters
    ----------
    adapter:
        Broker adapter used to fetch live positions.
    order_manager:
        Source of internal position state.
    trading:
        Trading calendar configuration (hours + timezone).
    config:
        Reconciliation policy and scheduling settings.
    kill_switch:
        Optional kill switch to trigger on discrepancies.
    alerter:
        Optional alert delivery implementation. Defaults to structured logging.
    now_fn:
        Optional clock function for testing; must return timezone-aware UTC datetime.
    """

    def __init__(
        self,
        adapter: BrokerAdapter,
        order_manager: OrderManager,
        trading: TradingConfig,
        *,
        config: ReconciliationConfig | None = None,
        kill_switch: KillSwitch | None = None,
        alerter: ReconciliationAlerter | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._adapter = adapter
        self._order_manager = order_manager
        self._trading = trading
        self._config = config or ReconciliationConfig()
        self._kill_switch = kill_switch or NullKillSwitch()
        self._alerter = alerter or LoggerReconciliationAlerter()
        self._now_fn = now_fn or (lambda: datetime.now(tz=UTC))

        self._running = False
        self._periodic_task: asyncio.Task[None] | None = None
        self._eod_task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        if self._running or not self._config.enabled:
            return
        self._running = True
        self._periodic_task = asyncio.create_task(self._run_periodic_loop())
        self._eod_task = asyncio.create_task(self._run_eod_loop())

    async def stop(self) -> None:
        self._running = False
        for task in (self._periodic_task, self._eod_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._periodic_task = None
        self._eod_task = None

    # ------------------------------------------------------------------
    # Public operations
    # ------------------------------------------------------------------

    async def reconcile_startup(self) -> ReconciliationResult | None:
        """Run reconciliation during system startup."""

        if not self._config.enabled:
            return None
        return await self.reconcile(reason="startup")

    async def reconcile(self, *, reason: str) -> ReconciliationResult:
        """Run reconciliation and return the result."""

        internal_positions = self._active_internal_positions()
        broker_positions_list = await self._adapter.get_positions()
        broker_positions = self._active_broker_positions(broker_positions_list)

        discrepancies = self._find_discrepancies(internal_positions, broker_positions)
        result = ReconciliationResult(
            timestamp=self._now(),
            reason=reason,
            discrepancies=discrepancies,
            broker_positions=broker_positions,
            internal_positions=internal_positions,
        )

        self._handle_result(result)
        return result

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _handle_result(self, result: ReconciliationResult) -> None:
        if not result.discrepancies:
            logger.info(
                "position_reconciliation_ok",
                reason=result.reason,
                broker_positions=len(result.broker_positions),
                internal_positions=len(result.internal_positions),
            )
            return

        count = len(result.discrepancies)
        discrepancy_payload = [self._serialize_discrepancy(d) for d in result.discrepancies]
        details: dict[str, object] = {
            "reason": result.reason,
            "discrepancies": discrepancy_payload,
        }

        logger.warning(
            "position_reconciliation_discrepancy",
            reason=result.reason,
            discrepancy_count=count,
            discrepancies=details["discrepancies"],
        )

        if self._config.alert_on_discrepancy:
            self._alerter.send_reconciliation_alert(
                title="Position reconciliation discrepancy",
                message=(f"{count} symbol(s) differ between broker and internal state"),
                details=details,
            )

        if self._config.trigger_kill_switch_on_discrepancy:
            self._activate_kill_switch(result)

    def _activate_kill_switch(self, result: ReconciliationResult) -> KillSwitchActivationResult:
        payload: dict[str, object] = {
            "reason": result.reason,
            "discrepancies": [self._serialize_discrepancy(d) for d in result.discrepancies],
        }
        activation = self._kill_switch.activate(
            triggered_by="reconciliation",
            reason=self._config.kill_switch_reason,
            details=payload,
        )
        logger.error(
            "kill_switch_triggered_by_reconciliation",
            reason=self._config.kill_switch_reason,
            discrepancy_count=len(result.discrepancies),
            kill_switch_status=self._kill_switch.status().__dict__,
        )
        return activation

    def _active_internal_positions(self) -> dict[str, Position]:
        return {
            sym: pos
            for sym, pos in self._order_manager.position_tracker.all_positions().items()
            if pos.quantity != 0
        }

    @staticmethod
    def _active_broker_positions(positions: list[Position]) -> dict[str, Position]:
        return {pos.symbol: pos for pos in positions if pos.quantity != 0}

    def _find_discrepancies(
        self,
        internal: dict[str, Position],
        broker: dict[str, Position],
    ) -> list[PositionDiscrepancy]:
        discrepancies: list[PositionDiscrepancy] = []
        symbols = set(internal) | set(broker)

        for symbol in sorted(symbols):
            internal_pos = internal.get(symbol)
            broker_pos = broker.get(symbol)

            internal_qty = internal_pos.quantity if internal_pos else Decimal("0")
            broker_qty = broker_pos.quantity if broker_pos else Decimal("0")

            internal_avg = internal_pos.avg_entry_price if internal_pos else Decimal("0")
            broker_avg = broker_pos.avg_entry_price if broker_pos else Decimal("0")

            if internal_qty != broker_qty:
                discrepancies.append(
                    PositionDiscrepancy(
                        symbol=symbol,
                        issue="quantity_mismatch",
                        internal_quantity=internal_qty,
                        broker_quantity=broker_qty,
                        internal_avg_entry_price=internal_avg,
                        broker_avg_entry_price=broker_avg,
                    )
                )
                continue

            if internal_qty == 0:
                continue

            if self._round_price(internal_avg) != self._round_price(broker_avg):
                discrepancies.append(
                    PositionDiscrepancy(
                        symbol=symbol,
                        issue="avg_entry_mismatch",
                        internal_quantity=internal_qty,
                        broker_quantity=broker_qty,
                        internal_avg_entry_price=internal_avg,
                        broker_avg_entry_price=broker_avg,
                    )
                )

        return discrepancies

    @staticmethod
    def _serialize_discrepancy(discrepancy: PositionDiscrepancy) -> dict[str, object]:
        return {
            "symbol": discrepancy.symbol,
            "issue": discrepancy.issue,
            "internal_quantity": discrepancy.internal_quantity,
            "broker_quantity": discrepancy.broker_quantity,
            "internal_avg_entry_price": discrepancy.internal_avg_entry_price,
            "broker_avg_entry_price": discrepancy.broker_avg_entry_price,
        }

    # ------------------------------------------------------------------
    # Scheduling helpers
    # ------------------------------------------------------------------

    def next_periodic_run(self, from_dt: datetime | None = None) -> datetime:
        now = from_dt or self._now()
        open_utc, close_utc, is_trading_day = self._trading_window_utc(now)

        if not is_trading_day:
            return self._next_trading_day_open_utc(now)

        if now < open_utc:
            return open_utc

        if now > close_utc:
            return self._next_trading_day_open_utc(now)

        next_run = now + timedelta(minutes=self._config.periodic_minutes)
        return next_run if next_run <= close_utc else self._next_trading_day_open_utc(close_utc)

    def next_end_of_day_run(self, from_dt: datetime | None = None) -> datetime:
        now = from_dt or self._now()
        close_utc = self._next_trading_day_close_utc(now)
        return close_utc + timedelta(minutes=self._config.eod_grace_minutes)

    # ------------------------------------------------------------------
    # Background loops
    # ------------------------------------------------------------------

    async def _run_periodic_loop(self) -> None:
        while self._running and self._config.enabled:
            now = self._now()
            if self._trading.enabled and self._within_trading_hours(now):
                try:
                    await self.reconcile(reason="periodic")
                except Exception as exc:  # pragma: no cover - safety net
                    logger.exception("position_reconciliation_periodic_failed", error=str(exc))

            next_run = self.next_periodic_run(now)
            await self._sleep_until(next_run)

    async def _run_eod_loop(self) -> None:
        while self._running and self._config.enabled:
            next_run = self.next_end_of_day_run(self._now())
            await self._sleep_until(next_run)
            if not self._running or not self._config.enabled:
                break

            if not self._trading.enabled:
                continue

            now = self._now()
            _, close_utc, is_trading_day = self._trading_window_utc(now)
            if not is_trading_day or now < close_utc:
                continue

            try:
                await self.reconcile(reason="end_of_day")
            except Exception as exc:  # pragma: no cover - safety net
                logger.exception("position_reconciliation_eod_failed", error=str(exc))

    # ------------------------------------------------------------------
    # Time helpers
    # ------------------------------------------------------------------

    def _within_trading_hours(self, now: datetime) -> bool:
        open_utc, close_utc, is_trading_day = self._trading_window_utc(now)
        return is_trading_day and open_utc <= now <= close_utc

    def _trading_window_utc(self, dt: datetime) -> tuple[datetime, datetime, bool]:
        tz = ZoneInfo(self._trading.timezone)
        local_date = dt.astimezone(tz).date()
        open_utc, close_utc, is_trading_day = self._get_open_close_for_date(local_date)
        return open_utc, close_utc, is_trading_day

    def _get_open_close_for_date(self, date_obj: date) -> tuple[datetime, datetime, bool]:
        trading_day = classify_date(date_obj)
        if not trading_day.is_trading_day:
            dummy = datetime.combine(date_obj, time(0, 0), tzinfo=UTC)
            return dummy, dummy, False

        tz = ZoneInfo(self._trading.timezone)
        open_local = datetime.combine(
            date_obj,
            self._parse_hhmm(self._trading.market_open),
            tzinfo=tz,
        )
        close_time = (
            time(13, 0) if trading_day.early_close else self._parse_hhmm(self._trading.market_close)
        )
        close_local = datetime.combine(date_obj, close_time, tzinfo=tz)

        return open_local.astimezone(UTC), close_local.astimezone(UTC), True

    def _next_trading_day_open_utc(self, from_dt: datetime) -> datetime:
        tz = ZoneInfo(self._trading.timezone)
        local_date = from_dt.astimezone(tz).date()
        for offset in range(0, 10):
            candidate_date = local_date + timedelta(days=offset)
            open_utc, _, is_trading_day = self._get_open_close_for_date(candidate_date)
            if is_trading_day and open_utc > from_dt:
                return open_utc
        return from_dt

    def _next_trading_day_close_utc(self, from_dt: datetime) -> datetime:
        tz = ZoneInfo(self._trading.timezone)
        local_date = from_dt.astimezone(tz).date()
        for offset in range(0, 10):
            candidate_date = local_date + timedelta(days=offset)
            open_utc, close_utc, is_trading_day = self._get_open_close_for_date(candidate_date)
            if not is_trading_day:
                continue
            if close_utc > from_dt or (open_utc <= from_dt <= close_utc):
                return close_utc
        return from_dt

    @staticmethod
    def _parse_hhmm(value: str) -> time:
        hour, minute = value.split(":")
        return time(int(hour), int(minute))

    @staticmethod
    def _round_price(value: Decimal) -> Decimal:
        return value.quantize(_PRICE_QUANT)

    async def _sleep_until(self, when: datetime) -> None:
        while self._running:
            now = self._now()
            delta = (when - now).total_seconds()
            if delta <= 0:
                return
            await asyncio.sleep(min(delta, 60))

    def _now(self) -> datetime:
        return self._now_fn()


__all__ = [
    "LoggerReconciliationAlerter",
    "PositionDiscrepancy",
    "PositionReconciler",
    "ReconciliationAlerter",
    "ReconciliationResult",
]
