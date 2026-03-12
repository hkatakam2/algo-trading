"""Risk manager: synchronous risk checks for proposed orders.

Implements a 10-step risk check pipeline with short-circuiting and
structured logging. All prices and monetary values use Decimal.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, time
from decimal import Decimal
from enum import StrEnum
from zoneinfo import ZoneInfo

from algo_trading.config.models import OrderType, RiskConfig, SymbolsConfig, TradingConfig
from algo_trading.logging import get_logger
from algo_trading.order.models import AccountInfo, Order, OrderSide, Position
from algo_trading.risk.kill_switch import KillSwitch, NullKillSwitch

# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class RiskCheckStatus(StrEnum):
    """Status for an individual risk check."""

    PASSED = "PASSED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


@dataclass(frozen=True)
class RiskCheckResult:
    """Result of a single risk check."""

    name: str
    status: RiskCheckStatus
    reason: str
    details: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class RiskDecision:
    """Outcome of a risk evaluation."""

    approved: bool
    reason: str
    checks: list[RiskCheckResult]

    @property
    def failed_check(self) -> RiskCheckResult | None:
        for check in self.checks:
            if check.status == RiskCheckStatus.FAILED:
                return check
        return None


@dataclass(frozen=True)
class PortfolioState:
    """Snapshot of portfolio state used for risk checks."""

    account: AccountInfo
    positions: dict[str, Position] = field(default_factory=dict)
    open_orders: list[Order] = field(default_factory=list)
    recent_orders: list[Order] = field(default_factory=list)
    daily_realized_pnl: Decimal = Decimal("0")
    daily_unrealized_pnl: Decimal = Decimal("0")
    trades_today: int = 0
    halted_symbols: set[str] = field(default_factory=set)
    market_prices: dict[str, Decimal] = field(default_factory=dict)
    now: datetime | None = None


# ---------------------------------------------------------------------------
# Risk Manager
# ---------------------------------------------------------------------------


class RiskManager:
    """Synchronous risk manager for proposed orders."""

    _CHECKS: tuple[str, ...] = (
        "time_check",
        "kill_switch_check",
        "symbol_check",
        "order_sanity_check",
        "position_limit_check",
        "portfolio_exposure_check",
        "daily_loss_check",
        "trade_count_check",
        "buying_power_check",
        "max_order_value_check",
        "duplicate_order_check",
    )

    def __init__(
        self,
        *,
        risk: RiskConfig,
        symbols: SymbolsConfig,
        trading: TradingConfig,
        kill_switch: KillSwitch | None = None,
    ) -> None:
        self._risk = risk
        self._symbols = symbols
        self._trading = trading
        self._kill_switch = kill_switch or NullKillSwitch()
        self._logger = get_logger("RISK")

    def evaluate(self, order: Order, state: PortfolioState) -> RiskDecision:
        """Evaluate a proposed order against the risk envelope."""
        checks = self._run_checks(order, state)
        failed = next((c for c in checks if c.status == RiskCheckStatus.FAILED), None)
        approved = failed is None
        if failed is None:
            reason = "approved"
        else:
            reason = failed.reason
        decision = RiskDecision(approved=approved, reason=reason, checks=checks)

        self._log_decision(order, state, decision)
        return decision

    # ------------------------------------------------------------------
    # Pipeline
    # ------------------------------------------------------------------

    def _run_checks(self, order: Order, state: PortfolioState) -> list[RiskCheckResult]:
        results: list[RiskCheckResult] = []
        for check in (
            self._check_time,
            self._check_kill_switch,
            self._check_symbol,
            self._check_order_sanity,
            self._check_position_limit,
            self._check_portfolio_exposure,
            self._check_daily_loss,
            self._check_trade_count,
            self._check_buying_power,
            self._check_max_order_value,
            self._check_duplicate_order,
        ):
            result = check(order, state)
            results.append(result)
            if result.status == RiskCheckStatus.FAILED:
                break

        if len(results) < len(self._CHECKS):
            results.extend(
                self._skipped_results(self._CHECKS[len(results) :]),
            )

        return results

    @staticmethod
    def _skipped_results(names: Iterable[str]) -> list[RiskCheckResult]:
        return [
            RiskCheckResult(
                name=name,
                status=RiskCheckStatus.SKIPPED,
                reason="skipped_after_failure",
            )
            for name in names
        ]

    # ------------------------------------------------------------------
    # Individual checks
    # ------------------------------------------------------------------

    def _check_time(self, order: Order, state: PortfolioState) -> RiskCheckResult:
        now = self._resolve_now(order, state)
        tz = ZoneInfo(self._trading.timezone)
        local_now = now.astimezone(tz)
        open_time = self._parse_hhmm(self._trading.market_open)
        close_time = self._parse_hhmm(self._trading.market_close)
        open_dt = datetime.combine(local_now.date(), open_time, tzinfo=tz)
        close_dt = datetime.combine(local_now.date(), close_time, tzinfo=tz)
        is_weekday = local_now.weekday() < 5
        within_window = open_dt <= local_now <= close_dt

        if not self._risk.trading_hours_only:
            return RiskCheckResult(
                name="time_check",
                status=RiskCheckStatus.PASSED,
                reason="trading_hours_only_disabled",
                details={
                    "local_now": local_now.isoformat(),
                    "open": open_dt.isoformat(),
                    "close": close_dt.isoformat(),
                    "is_weekday": is_weekday,
                    "within_window": within_window,
                },
            )

        if not is_weekday:
            return RiskCheckResult(
                name="time_check",
                status=RiskCheckStatus.FAILED,
                reason="market_closed_weekend",
                details={
                    "local_now": local_now.isoformat(),
                    "open": open_dt.isoformat(),
                    "close": close_dt.isoformat(),
                    "is_weekday": is_weekday,
                    "within_window": within_window,
                },
            )

        if not within_window:
            return RiskCheckResult(
                name="time_check",
                status=RiskCheckStatus.FAILED,
                reason="market_closed",
                details={
                    "local_now": local_now.isoformat(),
                    "open": open_dt.isoformat(),
                    "close": close_dt.isoformat(),
                    "is_weekday": is_weekday,
                    "within_window": within_window,
                },
            )

        return RiskCheckResult(
            name="time_check",
            status=RiskCheckStatus.PASSED,
            reason="market_open",
            details={
                "local_now": local_now.isoformat(),
                "open": open_dt.isoformat(),
                "close": close_dt.isoformat(),
                "is_weekday": is_weekday,
                "within_window": within_window,
            },
        )

    def _check_kill_switch(self, order: Order, state: PortfolioState) -> RiskCheckResult:
        if not self._kill_switch.enabled:
            return RiskCheckResult(
                name="kill_switch_check",
                status=RiskCheckStatus.PASSED,
                reason="kill_switch_disabled",
            )

        if self._kill_switch.is_active:
            status = self._kill_switch.status()
            return RiskCheckResult(
                name="kill_switch_check",
                status=RiskCheckStatus.FAILED,
                reason="kill_switch_active",
                details={
                    "triggered_by": status.triggered_by,
                    "reason": status.reason,
                },
            )

        total_pnl = state.daily_realized_pnl + state.daily_unrealized_pnl
        if total_pnl >= 0:
            return RiskCheckResult(
                name="kill_switch_check",
                status=RiskCheckStatus.PASSED,
                reason="kill_switch_ok",
                details={
                    "total_pnl": str(total_pnl),
                    "threshold_pct": str(self._risk.kill_switch_daily_loss_pct),
                },
            )

        starting_equity = state.account.equity - total_pnl
        if starting_equity <= 0:
            return RiskCheckResult(
                name="kill_switch_check",
                status=RiskCheckStatus.PASSED,
                reason="kill_switch_skipped_invalid_equity",
                details={
                    "total_pnl": str(total_pnl),
                    "starting_equity": str(starting_equity),
                },
            )

        loss_pct = (-total_pnl) / starting_equity
        if loss_pct < self._risk.kill_switch_daily_loss_pct:
            return RiskCheckResult(
                name="kill_switch_check",
                status=RiskCheckStatus.PASSED,
                reason="kill_switch_ok",
                details={
                    "total_pnl": str(total_pnl),
                    "loss_pct": str(loss_pct),
                    "threshold_pct": str(self._risk.kill_switch_daily_loss_pct),
                },
            )

        self._kill_switch.activate(
            triggered_by="daily_loss",
            reason="daily_loss_circuit_breaker",
            details={
                "total_pnl": str(total_pnl),
                "loss_pct": str(loss_pct),
                "threshold_pct": str(self._risk.kill_switch_daily_loss_pct),
                "equity": str(state.account.equity),
            },
        )

        return RiskCheckResult(
            name="kill_switch_check",
            status=RiskCheckStatus.FAILED,
            reason="kill_switch_triggered",
            details={
                "total_pnl": str(total_pnl),
                "loss_pct": str(loss_pct),
                "threshold_pct": str(self._risk.kill_switch_daily_loss_pct),
            },
        )

    def _check_symbol(self, order: Order, state: PortfolioState) -> RiskCheckResult:
        symbol = order.symbol
        watchlist = set(self._symbols.watchlist)
        forbidden = set(self._symbols.forbidden)
        halted = {s.upper().strip() for s in state.halted_symbols}

        if symbol in forbidden:
            return RiskCheckResult(
                name="symbol_check",
                status=RiskCheckStatus.FAILED,
                reason="symbol_forbidden",
                details={
                    "symbol": symbol,
                    "forbidden": True,
                    "halted": symbol in halted,
                    "in_watchlist": symbol in watchlist,
                },
            )

        if symbol in halted:
            return RiskCheckResult(
                name="symbol_check",
                status=RiskCheckStatus.FAILED,
                reason="symbol_halted",
                details={
                    "symbol": symbol,
                    "forbidden": False,
                    "halted": True,
                    "in_watchlist": symbol in watchlist,
                },
            )

        if watchlist and symbol not in watchlist:
            return RiskCheckResult(
                name="symbol_check",
                status=RiskCheckStatus.FAILED,
                reason="symbol_not_in_watchlist",
                details={
                    "symbol": symbol,
                    "forbidden": False,
                    "halted": False,
                    "in_watchlist": False,
                },
            )

        return RiskCheckResult(
            name="symbol_check",
            status=RiskCheckStatus.PASSED,
            reason="symbol_allowed",
            details={
                "symbol": symbol,
                "forbidden": False,
                "halted": False,
                "in_watchlist": True,
            },
        )

    def _check_order_sanity(self, order: Order, state: PortfolioState) -> RiskCheckResult:
        if order.quantity <= 0:
            return RiskCheckResult(
                name="order_sanity_check",
                status=RiskCheckStatus.FAILED,
                reason="non_positive_quantity",
                details={"quantity": str(order.quantity)},
            )

        if order.type in (OrderType.LIMIT, OrderType.STOP_LIMIT):
            limit_price = order.limit_price
            market_price = self._resolve_market_price(order.symbol, state)
            if limit_price is None:
                return RiskCheckResult(
                    name="order_sanity_check",
                    status=RiskCheckStatus.FAILED,
                    reason="missing_limit_price",
                    details={"symbol": order.symbol},
                )
            if market_price is None or market_price <= 0:
                return RiskCheckResult(
                    name="order_sanity_check",
                    status=RiskCheckStatus.FAILED,
                    reason="missing_market_price",
                    details={"symbol": order.symbol},
                )
            deviation = abs(limit_price - market_price) / market_price
            if deviation > self._risk.max_limit_price_deviation_pct:
                return RiskCheckResult(
                    name="order_sanity_check",
                    status=RiskCheckStatus.FAILED,
                    reason="limit_price_deviation",
                    details={
                        "limit_price": str(limit_price),
                        "market_price": str(market_price),
                        "deviation": str(deviation),
                        "max_deviation": str(self._risk.max_limit_price_deviation_pct),
                    },
                )

        return RiskCheckResult(
            name="order_sanity_check",
            status=RiskCheckStatus.PASSED,
            reason="order_sane",
            details={"quantity": str(order.quantity)},
        )

    def _check_position_limit(self, order: Order, state: PortfolioState) -> RiskCheckResult:
        symbol = order.symbol
        current_qty = self._position_quantity(symbol, state)
        pending_qty = self._pending_quantity(symbol, state.open_orders)
        delta_qty = order.quantity if order.side == OrderSide.BUY else -order.quantity
        projected_qty = current_qty + pending_qty + delta_qty
        max_qty = Decimal(self._risk.max_position_size_per_symbol)

        if abs(projected_qty) > max_qty:
            return RiskCheckResult(
                name="position_limit_check",
                status=RiskCheckStatus.FAILED,
                reason="position_limit_exceeded",
                details={
                    "symbol": symbol,
                    "current_qty": str(current_qty),
                    "pending_qty": str(pending_qty),
                    "delta_qty": str(delta_qty),
                    "projected_qty": str(projected_qty),
                    "max_qty": str(max_qty),
                },
            )

        return RiskCheckResult(
            name="position_limit_check",
            status=RiskCheckStatus.PASSED,
            reason="position_within_limit",
            details={
                "symbol": symbol,
                "current_qty": str(current_qty),
                "pending_qty": str(pending_qty),
                "delta_qty": str(delta_qty),
                "projected_qty": str(projected_qty),
                "max_qty": str(max_qty),
            },
        )

    def _check_portfolio_exposure(self, order: Order, state: PortfolioState) -> RiskCheckResult:
        account = state.account
        if account.equity <= 0:
            return RiskCheckResult(
                name="portfolio_exposure_check",
                status=RiskCheckStatus.FAILED,
                reason="invalid_equity",
                details={"equity": str(account.equity)},
            )

        order_price = self._resolve_order_price(order, state)
        if order_price is None or order_price <= 0:
            return RiskCheckResult(
                name="portfolio_exposure_check",
                status=RiskCheckStatus.FAILED,
                reason="missing_market_price",
                details={"symbol": order.symbol},
            )

        current_qty = self._position_quantity(order.symbol, state)
        delta_exposure = self._delta_exposure(order, current_qty, order_price)
        projected_exposure = account.positions_value + delta_exposure
        max_exposure = account.equity * self._risk.max_portfolio_exposure

        if projected_exposure > max_exposure:
            return RiskCheckResult(
                name="portfolio_exposure_check",
                status=RiskCheckStatus.FAILED,
                reason="portfolio_exposure_exceeded",
                details={
                    "current_exposure": str(account.positions_value),
                    "delta_exposure": str(delta_exposure),
                    "projected_exposure": str(projected_exposure),
                    "max_exposure": str(max_exposure),
                },
            )

        return RiskCheckResult(
            name="portfolio_exposure_check",
            status=RiskCheckStatus.PASSED,
            reason="portfolio_exposure_ok",
            details={
                "current_exposure": str(account.positions_value),
                "delta_exposure": str(delta_exposure),
                "projected_exposure": str(projected_exposure),
                "max_exposure": str(max_exposure),
            },
        )

    def _check_daily_loss(self, order: Order, state: PortfolioState) -> RiskCheckResult:
        total_pnl = state.daily_realized_pnl + state.daily_unrealized_pnl
        limit = -self._risk.max_daily_loss
        if total_pnl <= limit:
            return RiskCheckResult(
                name="daily_loss_check",
                status=RiskCheckStatus.FAILED,
                reason="daily_loss_exceeded",
                details={
                    "realized": str(state.daily_realized_pnl),
                    "unrealized": str(state.daily_unrealized_pnl),
                    "total": str(total_pnl),
                    "limit": str(limit),
                },
            )

        return RiskCheckResult(
            name="daily_loss_check",
            status=RiskCheckStatus.PASSED,
            reason="daily_loss_ok",
            details={
                "realized": str(state.daily_realized_pnl),
                "unrealized": str(state.daily_unrealized_pnl),
                "total": str(total_pnl),
                "limit": str(limit),
            },
        )

    def _check_trade_count(self, order: Order, state: PortfolioState) -> RiskCheckResult:
        projected = state.trades_today + 1
        if projected > self._risk.max_trades_per_day:
            return RiskCheckResult(
                name="trade_count_check",
                status=RiskCheckStatus.FAILED,
                reason="trade_count_exceeded",
                details={
                    "trades_today": state.trades_today,
                    "projected": projected,
                    "max_trades_per_day": self._risk.max_trades_per_day,
                },
            )

        return RiskCheckResult(
            name="trade_count_check",
            status=RiskCheckStatus.PASSED,
            reason="trade_count_ok",
            details={
                "trades_today": state.trades_today,
                "projected": projected,
                "max_trades_per_day": self._risk.max_trades_per_day,
            },
        )

    def _check_buying_power(self, order: Order, state: PortfolioState) -> RiskCheckResult:
        order_price = self._resolve_order_price(order, state)
        if order_price is None or order_price <= 0:
            return RiskCheckResult(
                name="buying_power_check",
                status=RiskCheckStatus.FAILED,
                reason="missing_market_price",
                details={"symbol": order.symbol},
            )

        current_qty = self._position_quantity(order.symbol, state)
        required = self._required_buying_power(order, current_qty, order_price)
        if state.account.buying_power < required:
            return RiskCheckResult(
                name="buying_power_check",
                status=RiskCheckStatus.FAILED,
                reason="insufficient_buying_power",
                details={
                    "buying_power": str(state.account.buying_power),
                    "required": str(required),
                },
            )

        return RiskCheckResult(
            name="buying_power_check",
            status=RiskCheckStatus.PASSED,
            reason="buying_power_ok",
            details={
                "buying_power": str(state.account.buying_power),
                "required": str(required),
            },
        )

    def _check_max_order_value(self, order: Order, state: PortfolioState) -> RiskCheckResult:
        order_price = self._resolve_order_price(order, state)
        if order_price is None or order_price <= 0:
            return RiskCheckResult(
                name="max_order_value_check",
                status=RiskCheckStatus.FAILED,
                reason="missing_market_price",
                details={"symbol": order.symbol},
            )

        order_value = order_price * order.quantity
        if order_value > self._risk.max_order_value:
            return RiskCheckResult(
                name="max_order_value_check",
                status=RiskCheckStatus.FAILED,
                reason="order_value_exceeded",
                details={
                    "order_value": str(order_value),
                    "max_order_value": str(self._risk.max_order_value),
                },
            )

        return RiskCheckResult(
            name="max_order_value_check",
            status=RiskCheckStatus.PASSED,
            reason="order_value_ok",
            details={
                "order_value": str(order_value),
                "max_order_value": str(self._risk.max_order_value),
            },
        )

    def _check_duplicate_order(self, order: Order, state: PortfolioState) -> RiskCheckResult:
        now = self._resolve_now(order, state)
        window = self._risk.duplicate_order_window_seconds
        candidates = list(state.recent_orders) or list(state.open_orders)

        for prior in candidates:
            if prior.id == order.id:
                continue
            delta = abs((now - prior.created_at).total_seconds())
            if delta <= window and self._same_order(order, prior):
                return RiskCheckResult(
                    name="duplicate_order_check",
                    status=RiskCheckStatus.FAILED,
                    reason="duplicate_order",
                    details={
                        "window_seconds": window,
                        "prior_order_id": prior.id,
                        "delta_seconds": delta,
                    },
                )

        return RiskCheckResult(
            name="duplicate_order_check",
            status=RiskCheckStatus.PASSED,
            reason="no_duplicate",
            details={"window_seconds": window},
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_now(order: Order, state: PortfolioState) -> datetime:
        now = state.now or order.created_at
        if now.tzinfo is None:
            msg = "Timestamp must be timezone-aware"
            raise ValueError(msg)
        return now.astimezone(UTC)

    @staticmethod
    def _parse_hhmm(value: str) -> time:
        parts = value.split(":")
        if len(parts) != 2:
            msg = f"Invalid time format: {value}"
            raise ValueError(msg)
        return time(hour=int(parts[0]), minute=int(parts[1]))

    @staticmethod
    def _position_quantity(symbol: str, state: PortfolioState) -> Decimal:
        position = state.positions.get(symbol.upper().strip())
        return position.quantity if position is not None else Decimal("0")

    @staticmethod
    def _pending_quantity(symbol: str, open_orders: Iterable[Order]) -> Decimal:
        sym = symbol.upper().strip()
        pending = Decimal("0")
        for order in open_orders:
            if order.symbol != sym:
                continue
            pending += order.quantity if order.side == OrderSide.BUY else -order.quantity
        return pending

    def _resolve_market_price(self, symbol: str, state: PortfolioState) -> Decimal | None:
        sym = symbol.upper().strip()
        price = state.market_prices.get(sym)
        if price is not None and price > 0:
            return price
        position = state.positions.get(sym)
        if position is not None and position.current_price > 0:
            return position.current_price
        return None

    def _resolve_order_price(self, order: Order, state: PortfolioState) -> Decimal | None:
        if order.intended_price is not None and order.intended_price > 0:
            return order.intended_price
        if order.type in (OrderType.LIMIT, OrderType.STOP_LIMIT) and order.limit_price is not None:
            return order.limit_price
        if order.type == OrderType.STOP and order.stop_price is not None:
            return order.stop_price
        return self._resolve_market_price(order.symbol, state)

    @staticmethod
    def _same_order(left: Order, right: Order) -> bool:
        return (
            left.symbol == right.symbol
            and left.side == right.side
            and left.type == right.type
            and left.quantity == right.quantity
            and left.limit_price == right.limit_price
            and left.stop_price == right.stop_price
            and left.time_in_force == right.time_in_force
            and left.strategy_id == right.strategy_id
        )

    @staticmethod
    def _delta_exposure(order: Order, current_qty: Decimal, price: Decimal) -> Decimal:
        order_qty = order.quantity
        if order.side == OrderSide.BUY:
            if current_qty < 0:
                closing = min(order_qty, abs(current_qty))
                extra = order_qty - closing
                return -(closing * price) + (extra * price)
            return order_qty * price

        if current_qty > 0:
            closing = min(order_qty, current_qty)
            extra = order_qty - closing
            return -(closing * price) + (extra * price)
        return order_qty * price

    @staticmethod
    def _required_buying_power(order: Order, current_qty: Decimal, price: Decimal) -> Decimal:
        order_qty = order.quantity
        if order.side == OrderSide.BUY:
            if current_qty < 0:
                closing = min(order_qty, abs(current_qty))
                extra = order_qty - closing
                return extra * price
            return order_qty * price

        if current_qty > 0:
            closing = min(order_qty, current_qty)
            extra = order_qty - closing
            return extra * price
        return order_qty * price

    def _log_decision(self, order: Order, state: PortfolioState, decision: RiskDecision) -> None:
        checks_payload = [
            {
                "name": check.name,
                "status": check.status.value,
                "reason": check.reason,
                "details": check.details,
            }
            for check in decision.checks
        ]

        self._logger.info(
            "risk_decision",
            approved=decision.approved,
            reason=decision.reason,
            order_id=order.id,
            symbol=order.symbol,
            side=order.side.value,
            order_type=order.type.value,
            quantity=str(order.quantity),
            checks=checks_payload,
        )
