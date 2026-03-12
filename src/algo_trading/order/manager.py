"""Order manager: signal-to-order translation, order lifecycle, and positions.

Implements:
- Signal -> Order translation (type, size, price, TIF)
- Order lifecycle state machine
- Partial fills
- Bracket + OCO support
- Internal order book
- Position tracking with realized/unrealized P&L
- Position sizing (fixed fractional)
- Slippage tracking
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_FLOOR, Decimal
from typing import ClassVar

from algo_trading.config.models import OrderType, PositionSizingConfig, PositionSizingMethod
from algo_trading.order.models import (
    AccountInfo,
    Order,
    OrderSide,
    OrderStatus,
    Position,
    TimeInForce,
)
from algo_trading.strategy.models import Signal, SignalType, SignalUrgency

_ACTIVE_STATUSES: frozenset[OrderStatus] = frozenset(
    {
        OrderStatus.PENDING_NEW,
        OrderStatus.NEW,
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.PENDING_CANCEL,
    }
)


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _dec(value: int | str | Decimal) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _sign(value: Decimal) -> int:
    return 1 if value > 0 else -1 if value < 0 else 0


# ---------------------------------------------------------------------------
# Order State Machine
# ---------------------------------------------------------------------------


class OrderStateMachine:
    """Validate and apply order status transitions."""

    _allowed: ClassVar[dict[OrderStatus, set[OrderStatus]]] = {
        OrderStatus.PENDING_NEW: {
            OrderStatus.NEW,
            OrderStatus.REJECTED,
            OrderStatus.CANCELLED,
        },
        OrderStatus.NEW: {
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.PENDING_CANCEL,
            OrderStatus.CANCELLED,
            OrderStatus.REJECTED,
            OrderStatus.EXPIRED,
        },
        OrderStatus.PARTIALLY_FILLED: {
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.FILLED,
            OrderStatus.PENDING_CANCEL,
            OrderStatus.CANCELLED,
            OrderStatus.EXPIRED,
        },
        OrderStatus.PENDING_CANCEL: {
            OrderStatus.CANCELLED,
            OrderStatus.NEW,
            OrderStatus.PARTIALLY_FILLED,
        },
        OrderStatus.FILLED: set(),
        OrderStatus.CANCELLED: set(),
        OrderStatus.REJECTED: set(),
        OrderStatus.EXPIRED: set(),
    }

    def transition(self, order: Order, new_status: OrderStatus) -> None:
        if new_status == order.status:
            return
        allowed = self._allowed.get(order.status, set())
        if new_status not in allowed:
            msg = f"Invalid transition: {order.status} -> {new_status}"
            raise ValueError(msg)
        order.status = new_status
        order.updated_at = _utc_now()


# ---------------------------------------------------------------------------
# Order Book
# ---------------------------------------------------------------------------


class OrderBook:
    """Tracks all orders and current open orders."""

    def __init__(self) -> None:
        self._orders: dict[str, Order] = {}
        self._open_orders: set[str] = set()

    def add(self, order: Order) -> None:
        self._orders[order.id] = order
        self._sync_open(order)

    def get(self, order_id: str) -> Order:
        if order_id not in self._orders:
            msg = f"Unknown order_id: {order_id}"
            raise KeyError(msg)
        return self._orders[order_id]

    def update(self, order: Order) -> None:
        self._orders[order.id] = order
        self._sync_open(order)

    def _sync_open(self, order: Order) -> None:
        if order.status in _ACTIVE_STATUSES:
            self._open_orders.add(order.id)
        else:
            self._open_orders.discard(order.id)

    def open_orders(self) -> list[Order]:
        return [self._orders[order_id] for order_id in self._open_orders]

    def open_orders_for_symbol(self, symbol: str) -> list[Order]:
        symbol = symbol.upper().strip()
        return [order for order in self.open_orders() if order.symbol == symbol]

    def all_orders(self) -> list[Order]:
        return list(self._orders.values())


# ---------------------------------------------------------------------------
# Position Sizing
# ---------------------------------------------------------------------------


class PositionSizer:
    """Position sizing logic (fixed fractional)."""

    def __init__(self, config: PositionSizingConfig) -> None:
        self._config = config

    def size(
        self,
        signal: Signal,
        account: AccountInfo,
        entry_price: Decimal | None,
    ) -> int:
        if self._config.method == PositionSizingMethod.FIXED_QUANTITY:
            return int(self._config.fixed_quantity)

        # Fixed fractional: risk_per_trade_pct * equity / per-share risk
        stop_loss = signal.stop_loss
        if entry_price is None or stop_loss is None:
            return int(signal.quantity)

        per_share_risk = abs(entry_price - stop_loss)
        if per_share_risk <= 0:
            return int(signal.quantity)

        risk_amount = account.equity * self._config.risk_per_trade_pct
        if risk_amount <= 0:
            return int(signal.quantity)

        raw_size = (risk_amount / per_share_risk).to_integral_value(rounding=ROUND_FLOOR)
        size = int(raw_size)
        return max(size, 1)


# ---------------------------------------------------------------------------
# Position Tracking
# ---------------------------------------------------------------------------


@dataclass
class _PositionState:
    symbol: str
    quantity: Decimal = Decimal("0")
    avg_entry_price: Decimal = Decimal("0")
    current_price: Decimal = Decimal("0")
    unrealized_pnl: Decimal = Decimal("0")
    realized_pnl: Decimal = Decimal("0")
    strategy_id: str | None = None


class PositionTracker:
    """Tracks positions and P&L for all symbols."""

    def __init__(self) -> None:
        self._positions: dict[str, _PositionState] = {}

    def get(self, symbol: str) -> _PositionState | None:
        return self._positions.get(symbol.upper().strip())

    def all_positions(self) -> dict[str, Position]:
        return {
            sym: Position(
                symbol=state.symbol,
                quantity=state.quantity,
                avg_entry_price=state.avg_entry_price,
                current_price=state.current_price,
                unrealized_pnl=state.unrealized_pnl,
                realized_pnl=state.realized_pnl,
                strategy_id=state.strategy_id,
            )
            for sym, state in self._positions.items()
        }

    def sync_positions(self, positions: list[Position]) -> None:
        """Replace internal position state with broker positions."""
        self._positions.clear()
        for position in positions:
            sym = position.symbol.upper().strip()
            self._positions[sym] = _PositionState(
                symbol=sym,
                quantity=position.quantity,
                avg_entry_price=position.avg_entry_price,
                current_price=position.current_price,
                unrealized_pnl=position.unrealized_pnl,
                realized_pnl=position.realized_pnl,
                strategy_id=position.strategy_id,
            )

    def mark_price(self, symbol: str, price: Decimal) -> None:
        sym = symbol.upper().strip()
        state = self._positions.get(sym)
        if state is None:
            return
        state.current_price = price
        state.unrealized_pnl = self._calc_unrealized(state.quantity, state.avg_entry_price, price)

    def update_on_fill(
        self,
        symbol: str,
        side: OrderSide,
        fill_price: Decimal,
        fill_qty: Decimal,
        strategy_id: str | None = None,
    ) -> None:
        sym = symbol.upper().strip()
        state = self._positions.get(sym)
        if state is None:
            state = _PositionState(symbol=sym)
            self._positions[sym] = state

        delta = fill_qty if side == OrderSide.BUY else -fill_qty
        if state.quantity == 0:
            state.quantity = delta
            state.avg_entry_price = fill_price
            state.current_price = fill_price
            state.strategy_id = strategy_id
            state.unrealized_pnl = Decimal("0")
            return

        if _sign(state.quantity) == _sign(delta):
            # Adding to existing position
            total_qty = abs(state.quantity) + abs(delta)
            total_cost = (abs(state.quantity) * state.avg_entry_price) + (abs(delta) * fill_price)
            state.quantity += delta
            state.avg_entry_price = total_cost / total_qty
            state.current_price = fill_price
            state.unrealized_pnl = self._calc_unrealized(
                state.quantity, state.avg_entry_price, state.current_price
            )
            return

        # Reducing or reversing
        close_qty = min(abs(delta), abs(state.quantity))
        realized = self._calc_realized(state.quantity, state.avg_entry_price, fill_price, close_qty)
        state.realized_pnl += realized

        remaining_position = abs(state.quantity) - close_qty
        if remaining_position > 0:
            # Partial close: keep original direction and avg entry price.
            state.quantity = (
                _dec(remaining_position) if state.quantity > 0 else -_dec(remaining_position)
            )
            state.current_price = fill_price
            state.unrealized_pnl = self._calc_unrealized(
                state.quantity, state.avg_entry_price, state.current_price
            )
            return

        remaining_open = abs(delta) - close_qty
        if remaining_open == 0:
            # Fully closed.
            state.quantity = Decimal("0")
            state.avg_entry_price = Decimal("0")
            state.current_price = fill_price
            state.unrealized_pnl = Decimal("0")
            return

        # Reversal: open new position in opposite direction.
        state.quantity = _dec(remaining_open) if delta > 0 else -_dec(remaining_open)
        state.avg_entry_price = fill_price
        state.current_price = fill_price
        state.unrealized_pnl = Decimal("0")

    @staticmethod
    def _calc_realized(
        current_qty: Decimal,
        avg_entry: Decimal,
        fill_price: Decimal,
        close_qty: Decimal,
    ) -> Decimal:
        if current_qty > 0:
            return (fill_price - avg_entry) * close_qty
        return (avg_entry - fill_price) * close_qty

    @staticmethod
    def _calc_unrealized(
        quantity: Decimal,
        avg_entry: Decimal,
        current_price: Decimal,
    ) -> Decimal:
        if quantity > 0:
            return (current_price - avg_entry) * quantity
        if quantity < 0:
            return (avg_entry - current_price) * abs(quantity)
        return Decimal("0")


# ---------------------------------------------------------------------------
# Slippage Tracking
# ---------------------------------------------------------------------------


@dataclass
class SlippageRecord:
    order_id: str
    signal_id: str | None
    symbol: str
    side: OrderSide
    intended_price: Decimal
    fill_price: Decimal
    quantity: Decimal
    slippage_per_share: Decimal
    slippage_total: Decimal
    timestamp: datetime = field(default_factory=_utc_now)


class SlippageTracker:
    def __init__(self) -> None:
        self._records: list[SlippageRecord] = []

    def record(self, order: Order, fill_price: Decimal, fill_qty: Decimal) -> None:
        if order.intended_price is None:
            return
        if order.side == OrderSide.BUY:
            per_share = fill_price - order.intended_price
        else:
            per_share = order.intended_price - fill_price
        total = per_share * fill_qty
        self._records.append(
            SlippageRecord(
                order_id=order.id,
                signal_id=order.signal_id,
                symbol=order.symbol,
                side=order.side,
                intended_price=order.intended_price,
                fill_price=fill_price,
                quantity=fill_qty,
                slippage_per_share=per_share,
                slippage_total=total,
            )
        )

    def records(self) -> list[SlippageRecord]:
        return list(self._records)


# ---------------------------------------------------------------------------
# Order Manager
# ---------------------------------------------------------------------------


@dataclass
class BracketOrderGroup:
    entry_order_id: str
    stop_loss_order_id: str | None = None
    take_profit_order_id: str | None = None


class OrderManager:
    """Coordinates signal translation, order lifecycle, and positions."""

    def __init__(self, position_sizing: PositionSizingConfig) -> None:
        self._state_machine = OrderStateMachine()
        self._order_book = OrderBook()
        self._positions = PositionTracker()
        self._slippage = SlippageTracker()
        self._sizer = PositionSizer(position_sizing)
        self._brackets: dict[str, BracketOrderGroup] = {}
        self._oco_groups: dict[str, set[str]] = {}

    # -- Public accessors -------------------------------------------------

    @property
    def order_book(self) -> OrderBook:
        return self._order_book

    @property
    def position_tracker(self) -> PositionTracker:
        return self._positions

    @property
    def slippage_tracker(self) -> SlippageTracker:
        return self._slippage

    # -- Signal translation ----------------------------------------------

    def create_orders_from_signal(
        self,
        signal: Signal,
        account: AccountInfo,
        market_price: Decimal | None = None,
    ) -> list[Order]:
        side = self._resolve_side(signal)
        entry_price = signal.price or market_price
        quantity = self._resolve_quantity(signal, account, entry_price)
        if quantity <= 0:
            msg = f"Computed non-positive quantity for signal {signal.id}"
            raise ValueError(msg)

        order_type, tif = self._resolve_order_type_and_tif(signal)
        entry_order = self._build_order(
            signal=signal,
            side=side,
            order_type=order_type,
            quantity=_dec(quantity),
            limit_price=(
                signal.price if order_type in (OrderType.LIMIT, OrderType.STOP_LIMIT) else None
            ),
            stop_price=None,
            tif=tif,
            intended_price=entry_price,
        )

        orders = [entry_order]
        if signal.stop_loss or signal.take_profit:
            bracket_id = str(uuid.uuid4())
            entry_order.bracket_id = bracket_id
            bracket = BracketOrderGroup(entry_order_id=entry_order.id)

            stop_order = None
            if signal.stop_loss is not None:
                stop_order = self._build_order(
                    signal=signal,
                    side=OrderSide.SELL if side == OrderSide.BUY else OrderSide.BUY,
                    order_type=OrderType.STOP,
                    quantity=_dec(quantity),
                    limit_price=None,
                    stop_price=signal.stop_loss,
                    tif=TimeInForce.GTC,
                    intended_price=signal.stop_loss,
                    parent_order_id=entry_order.id,
                    bracket_id=bracket_id,
                )
                bracket.stop_loss_order_id = stop_order.id
                orders.append(stop_order)

            take_profit = None
            if signal.take_profit is not None:
                take_profit = self._build_order(
                    signal=signal,
                    side=OrderSide.SELL if side == OrderSide.BUY else OrderSide.BUY,
                    order_type=OrderType.LIMIT,
                    quantity=_dec(quantity),
                    limit_price=signal.take_profit,
                    stop_price=None,
                    tif=TimeInForce.GTC,
                    intended_price=signal.take_profit,
                    parent_order_id=entry_order.id,
                    bracket_id=bracket_id,
                )
                bracket.take_profit_order_id = take_profit.id
                orders.append(take_profit)

            self._brackets[entry_order.id] = bracket

            if stop_order and take_profit:
                oco_id = str(uuid.uuid4())
                stop_order.oco_group_id = oco_id
                take_profit.oco_group_id = oco_id
                self._oco_groups[oco_id] = {stop_order.id, take_profit.id}

        for order in orders:
            self._order_book.add(order)
        return orders

    # -- Order lifecycle --------------------------------------------------

    def acknowledge_order(self, order_id: str) -> None:
        order = self._order_book.get(order_id)
        self._state_machine.transition(order, OrderStatus.NEW)
        self._order_book.update(order)

    def cancel_order(self, order_id: str) -> None:
        order = self._order_book.get(order_id)
        self._state_machine.transition(order, OrderStatus.CANCELLED)
        self._order_book.update(order)

    def reject_order(self, order_id: str) -> None:
        order = self._order_book.get(order_id)
        self._state_machine.transition(order, OrderStatus.REJECTED)
        self._order_book.update(order)

    def expire_order(self, order_id: str) -> None:
        order = self._order_book.get(order_id)
        self._state_machine.transition(order, OrderStatus.EXPIRED)
        self._order_book.update(order)

    def apply_fill(
        self,
        order_id: str,
        fill_qty: Decimal,
        fill_price: Decimal,
    ) -> Order:
        order = self._order_book.get(order_id)
        if fill_qty <= 0:
            msg = "fill_qty must be positive"
            raise ValueError(msg)
        if fill_price <= 0:
            msg = "fill_price must be positive"
            raise ValueError(msg)

        new_filled = order.filled_qty + fill_qty
        if new_filled > order.quantity:
            msg = f"Fill exceeds order quantity: {new_filled} > {order.quantity}"
            raise ValueError(msg)

        if order.avg_fill_price is None:
            new_avg = fill_price
        else:
            total_cost = (order.avg_fill_price * order.filled_qty) + (fill_price * fill_qty)
            new_avg = total_cost / new_filled

        order.filled_qty = new_filled
        order.avg_fill_price = new_avg

        if new_filled == order.quantity:
            self._state_machine.transition(order, OrderStatus.FILLED)
        else:
            self._state_machine.transition(order, OrderStatus.PARTIALLY_FILLED)

        self._order_book.update(order)
        self._positions.update_on_fill(
            symbol=order.symbol,
            side=order.side,
            fill_price=fill_price,
            fill_qty=fill_qty,
            strategy_id=order.strategy_id,
        )
        self._slippage.record(order, fill_price, fill_qty)
        self._handle_brackets(order)
        self._handle_oco(order)
        return order

    # -- Pricing / P&L ----------------------------------------------------

    def mark_price(self, symbol: str, price: Decimal) -> None:
        self._positions.mark_price(symbol, price)

    # -- Helpers -----------------------------------------------------------

    def _handle_brackets(self, order: Order) -> None:
        if order.id not in self._brackets:
            return
        bracket = self._brackets[order.id]
        if order.status != OrderStatus.FILLED:
            return

        for child_id in (bracket.stop_loss_order_id, bracket.take_profit_order_id):
            if child_id is None:
                continue
            child = self._order_book.get(child_id)
            # Activate child orders when entry fills
            if child.status == OrderStatus.PENDING_NEW:
                self._state_machine.transition(child, OrderStatus.NEW)
                self._order_book.update(child)

    def _handle_oco(self, order: Order) -> None:
        if order.status != OrderStatus.FILLED:
            return
        if order.oco_group_id is None:
            return
        group = self._oco_groups.get(order.oco_group_id, set())
        for other_id in group:
            if other_id == order.id:
                continue
            other = self._order_book.get(other_id)
            if other.status in _ACTIVE_STATUSES:
                self._state_machine.transition(other, OrderStatus.CANCELLED)
                self._order_book.update(other)

    def _resolve_side(self, signal: Signal) -> OrderSide:
        if signal.signal_type == SignalType.ENTRY_LONG:
            return OrderSide.BUY
        if signal.signal_type == SignalType.ENTRY_SHORT:
            return OrderSide.SELL

        position = self._positions.get(signal.symbol)
        if position is None or position.quantity == 0:
            msg = f"Cannot resolve side for {signal.signal_type} without position"
            raise ValueError(msg)
        if signal.signal_type in (SignalType.EXIT, SignalType.SCALE_OUT):
            return OrderSide.SELL if position.quantity > 0 else OrderSide.BUY
        return OrderSide.BUY if position.quantity > 0 else OrderSide.SELL

    def _resolve_quantity(
        self,
        signal: Signal,
        account: AccountInfo,
        entry_price: Decimal | None,
    ) -> int:
        if signal.signal_type in (SignalType.EXIT, SignalType.SCALE_OUT):
            position = self._positions.get(signal.symbol)
            if position is None:
                msg = f"No position for {signal.signal_type} on {signal.symbol}"
                raise ValueError(msg)
            return min(int(signal.quantity), int(abs(position.quantity)))

        return self._sizer.size(signal, account, entry_price)

    @staticmethod
    def _resolve_order_type_and_tif(signal: Signal) -> tuple[OrderType, TimeInForce]:
        if signal.urgency == SignalUrgency.HIGH:
            return OrderType.MARKET, TimeInForce.IOC
        if signal.urgency == SignalUrgency.LOW:
            if signal.price is None:
                return OrderType.MARKET, TimeInForce.GTC
            return OrderType.LIMIT, TimeInForce.GTC
        # NORMAL
        if signal.price is None:
            return OrderType.MARKET, TimeInForce.DAY
        return OrderType.LIMIT, TimeInForce.DAY

    @staticmethod
    def _build_order(
        signal: Signal,
        side: OrderSide,
        order_type: OrderType,
        quantity: Decimal,
        limit_price: Decimal | None,
        stop_price: Decimal | None,
        tif: TimeInForce,
        intended_price: Decimal | None,
        parent_order_id: str | None = None,
        bracket_id: str | None = None,
    ) -> Order:
        return Order(
            symbol=signal.symbol,
            side=side,
            type=order_type,
            quantity=quantity,
            limit_price=limit_price,
            stop_price=stop_price,
            time_in_force=tif,
            status=OrderStatus.PENDING_NEW,
            strategy_id=signal.strategy_id,
            signal_id=signal.id,
            intended_price=intended_price,
            parent_order_id=parent_order_id,
            bracket_id=bracket_id,
            tags={"signal_type": signal.signal_type.value},
        )
