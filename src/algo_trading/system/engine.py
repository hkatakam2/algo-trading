"""System wiring for the trading engine hot path."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from algo_trading.config import Settings
from algo_trading.config.calendar import classify_date
from algo_trading.config.models import OrderType
from algo_trading.event_bus.hot_path import HotPathEventBus
from algo_trading.event_bus.in_process import InProcessEventBus
from algo_trading.event_bus.redis_streams import RedisStreamsEventBus
from algo_trading.event_store.base import EventStore
from algo_trading.event_store.postgres import PostgresEventStore
from algo_trading.event_store.writer import EventWriter
from algo_trading.execution.alpaca import AlpacaAdapter
from algo_trading.execution.broker import BrokerAdapter, BrokerOrderResult, OrderUpdate
from algo_trading.logging import get_logger
from algo_trading.market_data.handler import MARKET_DATA_STREAM, MarketDataHandler
from algo_trading.metrics.collectors import MetricsCollector
from algo_trading.order.manager import OrderManager
from algo_trading.order.models import (
    AccountInfo,
    Order,
    OrderSide,
    OrderStatus,
    Position,
    TimeInForce,
)
from algo_trading.order.reconciliation import PositionReconciler
from algo_trading.risk import PortfolioState, RiskDecision, RiskManager
from algo_trading.risk.kill_switch import KillSwitchService
from algo_trading.shared.models import Event, EventType
from algo_trading.strategy.engine import ORDERS_STREAM, SIGNALS_STREAM, StrategyEngine
from algo_trading.strategy.models import PositionInfo, Signal, SignalType, SignalUrgency

logger = get_logger("SYSTEM")

_RISK_STREAM = "risk"
_SYSTEM_STREAM = "system"


@dataclass(frozen=True)
class AccountSnapshot:
    """Account + daily P&L snapshot for API consumers."""

    account: AccountInfo
    daily_realized_pnl: Decimal
    daily_unrealized_pnl: Decimal
    daily_pnl: Decimal
    as_of: datetime


class TradingEngine:
    """Wires the synchronous trading hot path and async persistence."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._tz = ZoneInfo(settings.trading.timezone)

        self._local_bus = InProcessEventBus()
        self._durable_bus = RedisStreamsEventBus(settings.redis)
        self._event_bus = HotPathEventBus(self._local_bus, self._durable_bus)

        self._event_store = PostgresEventStore(settings.database)
        self._event_writer = EventWriter(self._durable_bus, self._event_store)

        self._order_manager = OrderManager(settings.position_sizing)
        self._kill_switch = KillSwitchService(
            order_manager=self._order_manager,
            on_cancel_order=self._schedule_cancel,
            on_submit_order=self._schedule_submit,
        )
        self._risk_manager = RiskManager(
            risk=settings.risk,
            symbols=settings.symbols,
            trading=settings.trading,
            kill_switch=self._kill_switch,
        )

        self._broker = self._build_broker(settings)
        self._strategy_engine = StrategyEngine(
            self._event_bus,
            settings.strategy.plugins,
            max_concurrent_strategies=settings.strategy.max_concurrent_strategies,
            warmup_bars=settings.trading.warmup_bars,
        )
        self._market_data = MarketDataHandler(settings, self._event_bus)
        self._reconciler = PositionReconciler(
            self._broker,
            self._order_manager,
            settings.trading,
            config=settings.reconciliation,
            kill_switch=self._kill_switch,
        )

        self._metrics = MetricsCollector(self._order_manager)

        self._market_prices: dict[str, Decimal] = {}
        self._halted_symbols: set[str] = set()
        self._trades_today = 0
        self._trade_day: date | None = None
        self._realized_pnl_offset = Decimal("0")

        self._broker_order_map: dict[str, str] = {}
        self._client_order_map: dict[str, str] = {}
        self._cancelled_broker_orders: set[str] = set()

        self._started = False
        self._booted = False
        self._background_tasks: set[asyncio.Task[None]] = set()

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def kill_switch(self) -> KillSwitchService:
        return self._kill_switch

    @property
    def event_store(self) -> EventStore:
        return self._event_store

    @property
    def is_running(self) -> bool:
        return self._booted

    # ------------------------------------------------------------------
    # API snapshots
    # ------------------------------------------------------------------

    async def get_account_snapshot(self) -> AccountSnapshot | None:
        """Return account balances with intraday P&L, or None if unavailable."""
        state = await self._build_portfolio_state()
        if state is None:
            return None
        now = state.now or datetime.now(tz=UTC)
        daily_pnl = state.daily_realized_pnl + state.daily_unrealized_pnl
        return AccountSnapshot(
            account=state.account,
            daily_realized_pnl=state.daily_realized_pnl,
            daily_unrealized_pnl=state.daily_unrealized_pnl,
            daily_pnl=daily_pnl,
            as_of=now,
        )

    def get_positions(self, *, open_only: bool = True) -> list[Position]:
        """Return current positions."""
        positions = list(self._order_manager.position_tracker.all_positions().values())
        if not open_only:
            return positions
        return [pos for pos in positions if pos.quantity != 0]

    def get_open_orders(self) -> list[Order]:
        """Return active (open) orders."""
        return list(self._order_manager.order_book.open_orders())

    def get_order(self, order_id: str) -> Order | None:
        """Return an order by ID if it exists."""
        try:
            return self._order_manager.order_book.get(order_id)
        except KeyError:
            return None

    async def cancel_order(
        self,
        order_id: str,
        *,
        reason: str,
    ) -> Order:
        """Cancel an order by ID and emit an order event."""
        order = self._order_manager.order_book.get(order_id)
        if order.status in {
            OrderStatus.CANCELLED,
            OrderStatus.REJECTED,
            OrderStatus.EXPIRED,
            OrderStatus.FILLED,
        }:
            return order

        if order.broker_id:
            await self._broker.cancel_order(order.broker_id)

        self._order_manager.cancel_order(order.id)
        await self._publish_order_event(order, OrderStatus.CANCELLED, reason=reason)
        return order

    async def close_position(
        self,
        symbol: str,
        *,
        requested_by: str,
        reason: str,
    ) -> Order:
        """Close an open position via a market order."""
        position = self._order_manager.position_tracker.get(symbol)
        if position is None or position.quantity == 0:
            msg = f"No open position for {symbol}"
            raise ValueError(msg)

        side = OrderSide.SELL if position.quantity > 0 else OrderSide.BUY
        quantity = abs(position.quantity)
        order = Order(
            symbol=symbol,
            side=side,
            type=OrderType.MARKET,
            quantity=quantity,
            time_in_force=TimeInForce.DAY,
            strategy_id="manual",
            tags={
                "action": "close_position",
                "requested_by": requested_by,
                "reason": reason,
            },
        )
        self._order_manager.order_book.add(order)
        self._client_order_map[order.client_order_id] = order.id
        await self._evaluate_and_submit(order)
        return order

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Start shared infrastructure (event bus, event store, event writer)."""
        if self._started:
            return

        await self._event_bus.start()
        try:
            await self._event_store.start()
        except Exception:
            logger.warning("event_store_start_degraded", exc_info=True)

        try:
            await self._event_writer.start()
        except Exception:
            logger.warning("event_writer_start_degraded", exc_info=True)

        await self._event_bus.subscribe(
            SIGNALS_STREAM,
            self._handle_signal_event,
            group=self._settings.redis.consumer_group,
        )
        await self._event_bus.subscribe(
            MARKET_DATA_STREAM,
            self._handle_market_data_event,
            group=self._settings.redis.consumer_group,
        )

        self._started = True
        logger.info("trading_engine_started")

    async def stop(self) -> None:
        """Stop shared infrastructure."""
        if not self._started:
            return
        await self.shutdown(reason="stop")
        await self._event_writer.stop()
        await self._event_store.stop()
        await self._event_bus.stop()
        self._started = False
        logger.info("trading_engine_stopped")

    async def boot(self) -> None:
        """Boot: authenticate, reconcile, recover state, subscribe, start."""
        if self._booted:
            return
        if not self._settings.trading.enabled:
            logger.warning("trading_disabled")
            return

        connected = await self._broker.connect()
        if not connected:
            logger.error("broker_connect_failed")
            return

        await self._broker.subscribe_order_updates(self._handle_order_update)

        broker_positions = await self._broker.get_positions()
        self._seed_positions(broker_positions)
        await self._reconciler.reconcile_startup()

        # Recover intraday session state from the event store so that
        # daily loss limits, trade counts, and kill switch survive restarts.
        await self._recover_session_state()

        # Fetch warmup bars before starting strategies so they have history
        warmup_bars = await self._market_data.fetch_warmup_bars(self._settings.trading.warmup_bars)

        await self._market_data.start()

        positions_info = self._positions_for_strategies()
        await self._strategy_engine.start(
            warmup_bars=warmup_bars,
            positions=positions_info,
        )

        await self._publish_system_event(EventType.SYSTEM_STARTED, details={"reason": "boot"})

        self._booted = True
        logger.info("trading_engine_booted")

    async def shutdown(self, *, reason: str) -> None:
        """Gracefully stop the trading loop."""
        if not self._booted:
            return

        try:
            await self._reconciler.reconcile(reason="shutdown")
        except Exception:
            logger.warning("shutdown_reconcile_failed", exc_info=True)

        await self._strategy_engine.stop()
        await self._market_data.stop()
        await self._broker.disconnect()

        await self._publish_system_event(
            EventType.SYSTEM_STOPPED,
            details={"reason": reason},
        )

        self._booted = False
        logger.info("trading_engine_shutdown", reason=reason)

    async def reconcile(self, *, reason: str, require_market_open: bool = False) -> None:
        if not self._booted:
            return
        if require_market_open and not self._is_market_open(datetime.now(tz=UTC)):
            return
        await self._reconciler.reconcile(reason=reason)

    def should_boot_now(self) -> bool:
        now = datetime.now(tz=UTC)
        if not self._settings.trading.enabled:
            return False
        if not self._is_trading_day(now):
            return False
        return self._is_within_boot_window(now)

    # ------------------------------------------------------------------
    # Session state recovery
    # ------------------------------------------------------------------

    async def _recover_session_state(self) -> None:
        """Rebuild intraday counters and kill switch state from the event store.

        Queries today's ORDER_FILLED, ORDER_PARTIALLY_FILLED,
        KILL_SWITCH_ACTIVATED, and KILL_SWITCH_RESET events so that
        ``_trades_today``, ``_realized_pnl_offset``, and the kill switch
        survive Docker / process restarts.
        """
        if not self._event_store.is_connected:
            logger.warning("session_recovery_skipped", reason="event_store_not_connected")
            return

        now = datetime.now(tz=UTC)
        self._roll_trade_day(now)
        local_now = now.astimezone(self._tz)
        today_start = datetime.combine(local_now.date(), time.min, tzinfo=self._tz).astimezone(UTC)

        try:
            events = await self._event_store.replay_multi(
                start=today_start,
                event_types=[
                    EventType.ORDER_FILLED,
                    EventType.ORDER_PARTIALLY_FILLED,
                    EventType.KILL_SWITCH_ACTIVATED,
                    EventType.KILL_SWITCH_RESET,
                ],
            )
        except Exception:
            logger.warning("session_recovery_query_failed", exc_info=True)
            return

        recovered_trades, recovered_pnl = self._replay_fill_events(events)
        kill_switch_active = self._replay_kill_switch_events(events)

        if recovered_trades > 0 or kill_switch_active:
            logger.info(
                "session_state_recovered",
                trades_today=self._trades_today,
                recovered_realized_pnl=str(recovered_pnl),
                kill_switch_reactivated=kill_switch_active,
            )

    def _replay_fill_events(self, events: list[Event]) -> tuple[int, Decimal]:
        """Count today's fills and compute realized P&L from fill events.

        Returns (trade_count, realized_pnl_from_fills).
        """
        fill_types = {EventType.ORDER_FILLED, EventType.ORDER_PARTIALLY_FILLED}
        trade_count = sum(1 for e in events if e.event_type in fill_types)
        self._trades_today = trade_count

        # Adjust the realized-pnl offset so that daily_realized = total_realized - offset
        # reflects only *today's* realized P&L.  The position tracker was already
        # seeded from the broker (which includes all-time realized), so the offset
        # should exclude today's contribution.  Compute: offset = total - today's.
        positions = self._order_manager.position_tracker.all_positions()
        total_realized = sum((pos.realized_pnl for pos in positions.values()), Decimal("0"))
        # We don't have a precise per-fill realized from the event payload alone.
        # Instead, we trust the broker-seeded realized_pnl and back out the offset
        # so that the daily P&L equals total_realized minus the offset that was
        # correct at the *start* of today (before any fills).  We know the number
        # of fills and can query the event payloads, but the most robust approach
        # is: total_realized already includes today's fills (broker truth), so
        # the pre-today offset = total_realized - daily_realized.
        # We derive daily_realized by summing individual fill realized amounts.
        daily_realized = self._compute_daily_realized_from_events(events)
        self._realized_pnl_offset = total_realized - daily_realized

        return trade_count, daily_realized

    def _compute_daily_realized_from_events(self, events: list[Event]) -> Decimal:
        """Reconstruct today's realized P&L by replaying fill events against positions.

        We track a virtual position per symbol and compute realized P&L the same
        way PositionTracker does, using fill_price and fill_quantity from the
        event payloads along with the order side.
        """
        fill_types = {EventType.ORDER_FILLED, EventType.ORDER_PARTIALLY_FILLED}
        # Virtual per-symbol tracking: (quantity, avg_entry)
        virtual: dict[str, tuple[Decimal, Decimal]] = {}
        daily_realized = Decimal("0")

        for event in events:
            if event.event_type not in fill_types:
                continue
            payload = event.payload
            symbol = (event.symbol or str(payload.get("symbol", ""))).upper()
            if not symbol:
                continue

            fill_price = self._dec(payload.get("fill_price"))
            fill_qty_raw = payload.get("fill_quantity", payload.get("filled_qty", "0"))
            fill_qty = self._dec(fill_qty_raw)
            if fill_price <= 0 or fill_qty <= 0:
                continue

            side_str = str(payload.get("side", "")).lower()
            delta = fill_qty if side_str == "buy" else -fill_qty

            qty, avg_entry = virtual.get(symbol, (Decimal("0"), Decimal("0")))

            if qty == 0:
                # Opening new virtual position
                virtual[symbol] = (delta, fill_price)
                continue

            if (qty > 0 and delta > 0) or (qty < 0 and delta < 0):
                # Adding to position — no realized P&L
                new_qty = qty + delta
                total_cost = abs(qty) * avg_entry + abs(delta) * fill_price
                new_avg = total_cost / abs(new_qty) if new_qty != 0 else Decimal("0")
                virtual[symbol] = (new_qty, new_avg)
                continue

            # Reducing / closing / reversing
            close_qty = min(abs(delta), abs(qty))
            if qty > 0:
                realized = (fill_price - avg_entry) * close_qty
            else:
                realized = (avg_entry - fill_price) * close_qty
            daily_realized += realized

            remaining = abs(qty) - close_qty
            if remaining > 0:
                # Partial close, keep direction
                new_qty = remaining if qty > 0 else -remaining
                virtual[symbol] = (new_qty, avg_entry)
            elif abs(delta) > close_qty:
                # Reversal
                leftover = abs(delta) - close_qty
                new_qty = leftover if delta > 0 else -leftover
                virtual[symbol] = (new_qty, fill_price)
            else:
                # Fully closed
                virtual[symbol] = (Decimal("0"), Decimal("0"))

        return daily_realized

    def _replay_kill_switch_events(self, events: list[Event]) -> bool:
        """Check if the kill switch should still be active based on today's events.

        Returns True if the kill switch was re-activated.
        """
        last_activation: Event | None = None
        last_reset: Event | None = None

        for event in events:
            if event.event_type == EventType.KILL_SWITCH_ACTIVATED:
                last_activation = event
            elif event.event_type == EventType.KILL_SWITCH_RESET:
                last_reset = event

        if last_activation is None:
            return False

        # If there's a reset after the last activation, kill switch was cleared
        if last_reset is not None and last_reset.timestamp >= last_activation.timestamp:
            return False

        # Kill switch was activated and not reset — re-activate it
        payload = last_activation.payload
        self._kill_switch.activate(
            triggered_by=str(payload.get("triggered_by", "session_recovery")),
            reason=str(payload.get("reason", "re-activated after restart")),
            details={"recovered_from_event_store": True},
        )
        return True

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    async def _handle_market_data_event(self, event: Event) -> None:
        payload = event.payload
        symbol = event.symbol or str(payload.get("symbol", "")).upper()
        if not symbol:
            return

        if event.event_type == EventType.BAR_ARRIVED:
            price = self._dec(payload.get("close"))
            self._update_market_price(symbol, price)
            return

        if event.event_type == EventType.QUOTE_UPDATED:
            bid = self._dec(payload.get("bid"))
            ask = self._dec(payload.get("ask"))
            if bid > 0 and ask > 0:
                price = (bid + ask) / Decimal("2")
            else:
                price = bid if bid > 0 else ask
            self._update_market_price(symbol, price)
            return

        if event.event_type == EventType.TRADE_ARRIVED:
            price = self._dec(payload.get("price"))
            self._update_market_price(symbol, price)
            return

        if event.event_type in (EventType.DATA_DISCONNECTED, EventType.DATA_STALE):
            self._metrics.record_error_event(event)
            return

        if event.event_type == EventType.TRADING_HALT:
            self._halted_symbols.add(symbol)
            return

        if event.event_type == EventType.TRADING_RESUME:
            self._halted_symbols.discard(symbol)

    async def _handle_signal_event(self, event: Event) -> None:
        self._metrics.record_signal_generated(event)
        signal = self._parse_signal_event(event)
        if signal is None:
            return
        await self._process_signal(signal)

    async def _handle_order_update(self, update: OrderUpdate) -> None:
        order = self._resolve_order(update)
        if order is None:
            logger.warning(
                "order_update_unmatched",
                broker_order_id=update.broker_order_id,
                client_order_id=update.client_order_id,
                status=update.status.value,
            )
            return

        if order.broker_id is None and update.broker_order_id:
            order.broker_id = update.broker_order_id
            self._broker_order_map[update.broker_order_id] = order.id

        if update.status == OrderStatus.NEW and order.status == OrderStatus.PENDING_NEW:
            self._order_manager.acknowledge_order(order.id)

        if update.status in (OrderStatus.CANCELLED, OrderStatus.REJECTED, OrderStatus.EXPIRED):
            self._cancelled_broker_orders.add(update.broker_order_id)
            self._apply_terminal_status(order, update.status)
            await self._publish_order_event(order, update.status)
            return

        if update.status in (OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED):
            if order.status == OrderStatus.PENDING_NEW:
                self._order_manager.acknowledge_order(order.id)
            fill_qty = update.filled_qty - order.filled_qty
            if fill_qty <= 0:
                return
            fill_price = update.avg_fill_price or order.intended_price or Decimal("0")
            if fill_price <= 0:
                logger.warning(
                    "fill_price_missing",
                    order_id=order.id,
                    broker_order_id=update.broker_order_id,
                )
                return
            order = self._order_manager.apply_fill(order.id, fill_qty, fill_price)
            self._note_trade_fill()
            await self._publish_fill_event(order, fill_qty, fill_price)
            self._metrics.update_pnl_and_positions()
            await self._submit_bracket_children(order)
            await self._cancel_oco_orders()
            return

    # ------------------------------------------------------------------
    # Signal processing
    # ------------------------------------------------------------------

    async def _process_signal(self, signal: Signal) -> None:
        market_price = self._market_prices.get(signal.symbol)

        try:
            account = await self._broker.get_account()
        except Exception:
            logger.exception("account_fetch_failed", signal_id=signal.id)
            return

        try:
            orders = self._order_manager.create_orders_from_signal(
                signal,
                account,
                market_price,
            )
        except Exception:
            logger.exception("signal_to_order_failed", signal_id=signal.id)
            return

        for order in orders:
            self._client_order_map[order.client_order_id] = order.id

        for order in orders:
            if order.parent_order_id:
                logger.info(
                    "bracket_child_deferred",
                    order_id=order.id,
                    parent_order_id=order.parent_order_id,
                )
                continue
            await self._evaluate_and_submit(order)

    async def _evaluate_and_submit(self, order: Order) -> None:
        # Record signal-to-order latency
        if order.signal_id:
            self._metrics.record_signal_to_order_latency(order.signal_id, datetime.now(tz=UTC))

        state = await self._build_portfolio_state()
        if state is None:
            self._order_manager.reject_order(order.id)
            await self._publish_order_event(
                order,
                OrderStatus.REJECTED,
                reason="account_unavailable",
            )
            return

        decision = self._risk_manager.evaluate(order, state)
        await self._publish_risk_event(order, decision)

        if not decision.approved:
            self._order_manager.reject_order(order.id)
            await self._publish_order_event(order, OrderStatus.REJECTED, reason=decision.reason)
            return

        try:
            result = await self._broker.submit_order(order)
        except Exception as exc:
            logger.exception("order_submit_failed", order_id=order.id, error=str(exc))
            self._metrics.record_broker_error()
            self._order_manager.reject_order(order.id)
            await self._publish_order_event(order, OrderStatus.REJECTED, reason=str(exc))
            return

        self._apply_submission_result(order, result)
        if result.status in (OrderStatus.CANCELLED, OrderStatus.REJECTED, OrderStatus.EXPIRED):
            await self._publish_order_event(order, result.status, reason="broker_response")
            return

        if result.status in (OrderStatus.NEW, OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED):
            if order.status == OrderStatus.PENDING_NEW:
                self._order_manager.acknowledge_order(order.id)
        await self._publish_order_event(order, OrderStatus.NEW)

        if result.status in (OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED):
            fill_qty = result.filled_qty - order.filled_qty
            if fill_qty > 0 and result.avg_fill_price:
                order = self._order_manager.apply_fill(order.id, fill_qty, result.avg_fill_price)
                self._note_trade_fill()
                await self._publish_fill_event(order, fill_qty, result.avg_fill_price)
                await self._submit_bracket_children(order)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _build_broker(self, settings: Settings) -> BrokerAdapter:
        if settings.broker.primary != "alpaca":
            logger.warning("broker_not_supported", broker=settings.broker.primary)
        return AlpacaAdapter(settings)

    def _seed_positions(self, positions: list[Position]) -> None:
        self._order_manager.position_tracker.sync_positions(positions)

    def _positions_for_strategies(self) -> dict[str, PositionInfo]:
        positions = self._order_manager.position_tracker.all_positions()
        result: dict[str, PositionInfo] = {}
        for symbol, pos in positions.items():
            result[symbol] = PositionInfo(
                symbol=symbol,
                quantity=int(pos.quantity),
                avg_entry_price=pos.avg_entry_price,
                current_price=pos.current_price,
                unrealized_pnl=pos.unrealized_pnl,
            )
        return result

    async def _build_portfolio_state(self) -> PortfolioState | None:
        try:
            account = await self._broker.get_account()
        except Exception:
            logger.exception("account_fetch_failed")
            return None

        now = datetime.now(tz=UTC)
        self._roll_trade_day(now)

        positions = self._order_manager.position_tracker.all_positions()
        total_realized = sum((pos.realized_pnl for pos in positions.values()), Decimal("0"))
        daily_realized = total_realized - self._realized_pnl_offset
        daily_unrealized = sum((pos.unrealized_pnl for pos in positions.values()), Decimal("0"))

        return PortfolioState(
            account=account,
            positions=positions,
            open_orders=self._order_manager.order_book.open_orders(),
            recent_orders=self._order_manager.order_book.all_orders(),
            daily_realized_pnl=daily_realized,
            daily_unrealized_pnl=daily_unrealized,
            trades_today=self._trades_today,
            halted_symbols=set(self._halted_symbols),
            market_prices=dict(self._market_prices),
            now=now,
        )

    def _roll_trade_day(self, now: datetime) -> None:
        local_day = now.astimezone(self._tz).date()
        if self._trade_day == local_day:
            return
        self._trade_day = local_day
        positions = self._order_manager.position_tracker.all_positions()
        total_realized = sum((pos.realized_pnl for pos in positions.values()), Decimal("0"))
        self._realized_pnl_offset = total_realized
        self._trades_today = 0

    def _note_trade_fill(self) -> None:
        self._trades_today += 1

    def _update_market_price(self, symbol: str, price: Decimal) -> None:
        if price <= 0:
            return
        self._market_prices[symbol] = price
        self._order_manager.mark_price(symbol, price)
        self._metrics.update_pnl_and_positions()

    def _resolve_order(self, update: OrderUpdate) -> Order | None:
        order_id = None
        if update.client_order_id:
            order_id = self._client_order_map.get(update.client_order_id)
        if order_id is None and update.broker_order_id:
            order_id = self._broker_order_map.get(update.broker_order_id)
        if order_id is None:
            return None
        try:
            return self._order_manager.order_book.get(order_id)
        except KeyError:
            logger.warning("order_id_not_found", order_id=order_id)
            return None

    def _apply_terminal_status(self, order: Order, status: OrderStatus) -> None:
        try:
            if status == OrderStatus.CANCELLED:
                self._order_manager.cancel_order(order.id)
            elif status == OrderStatus.REJECTED:
                self._order_manager.reject_order(order.id)
            elif status == OrderStatus.EXPIRED:
                self._order_manager.expire_order(order.id)
        except Exception:
            logger.exception(
                "order_terminal_transition_failed",
                order_id=order.id,
                status=status.value,
            )

    async def _submit_bracket_children(self, order: Order) -> None:
        if order.status != OrderStatus.FILLED:
            return
        children = [
            child
            for child in self._order_manager.order_book.all_orders()
            if child.parent_order_id == order.id and child.broker_id is None
        ]
        for child in children:
            await self._evaluate_and_submit(child)

    async def _cancel_oco_orders(self) -> None:
        for order in self._order_manager.order_book.all_orders():
            if order.status != OrderStatus.CANCELLED:
                continue
            if not order.broker_id or order.broker_id in self._cancelled_broker_orders:
                continue
            try:
                await self._broker.cancel_order(order.broker_id)
                self._cancelled_broker_orders.add(order.broker_id)
            except Exception:
                logger.exception("oco_cancel_failed", order_id=order.id)

    def _apply_submission_result(self, order: Order, result: BrokerOrderResult) -> None:
        order.broker_id = result.broker_order_id
        self._broker_order_map[result.broker_order_id] = order.id
        self._client_order_map[order.client_order_id] = order.id
        order.updated_at = datetime.now(tz=UTC)
        self._order_manager.order_book.update(order)

        if result.status in (OrderStatus.CANCELLED, OrderStatus.REJECTED, OrderStatus.EXPIRED):
            self._apply_terminal_status(order, result.status)

    async def _publish_risk_event(self, order: Order, decision: RiskDecision) -> None:
        event_type = (
            EventType.RISK_CHECK_PASSED if decision.approved else EventType.RISK_CHECK_FAILED
        )
        event = Event(
            event_type=event_type,
            source="risk_manager",
            strategy_id=order.strategy_id,
            symbol=order.symbol,
            payload={
                "order_id": order.id,
                "signal_id": order.signal_id,
                "approved": decision.approved,
                "reason": decision.reason,
                "checks": [
                    {
                        "name": check.name,
                        "status": check.status.value,
                        "reason": check.reason,
                        "details": check.details,
                    }
                    for check in decision.checks
                ],
            },
        )
        await self._event_bus.publish(_RISK_STREAM, event)

    async def _publish_order_event(
        self,
        order: Order,
        status: OrderStatus,
        *,
        reason: str | None = None,
    ) -> None:
        event_type = _map_order_event(status)
        event = Event(
            event_type=event_type,
            source="order_manager",
            strategy_id=order.strategy_id,
            symbol=order.symbol,
            payload={
                "order_id": order.id,
                "broker_order_id": order.broker_id,
                "client_order_id": order.client_order_id,
                "signal_id": order.signal_id,
                "status": status.value,
                "side": order.side.value,
                "order_type": order.type.value,
                "quantity": str(order.quantity),
                "filled_qty": str(order.filled_qty),
                "avg_fill_price": str(order.avg_fill_price) if order.avg_fill_price else None,
                "reason": reason,
                "strategy_id": order.strategy_id,
            },
        )
        self._metrics.record_order_event(event)
        await self._event_bus.publish(ORDERS_STREAM, event)

    async def _publish_fill_event(
        self,
        order: Order,
        fill_qty: Decimal,
        fill_price: Decimal,
    ) -> None:
        event_type = (
            EventType.ORDER_FILLED
            if order.status == OrderStatus.FILLED
            else EventType.ORDER_PARTIALLY_FILLED
        )
        event = Event(
            event_type=event_type,
            source="execution_gateway",
            strategy_id=order.strategy_id,
            symbol=order.symbol,
            payload={
                "order_id": order.id,
                "broker_order_id": order.broker_id,
                "client_order_id": order.client_order_id,
                "signal_id": order.signal_id,
                "strategy_id": order.strategy_id,
                "symbol": order.symbol,
                "side": order.side.value,
                "fill_price": str(fill_price),
                "fill_quantity": int(fill_qty),
                "filled_qty": str(order.filled_qty),
                "avg_fill_price": str(order.avg_fill_price) if order.avg_fill_price else None,
                "intended_price": str(order.intended_price) if order.intended_price else None,
                "status": order.status.value,
            },
        )
        self._metrics.record_order_event(event)
        await self._event_bus.publish(ORDERS_STREAM, event)

    async def _publish_system_event(
        self,
        event_type: EventType,
        *,
        details: dict[str, Any],
    ) -> None:
        event = Event(
            event_type=event_type,
            source="system",
            payload=details,
        )
        if event_type == EventType.SYSTEM_ERROR:
            self._metrics.record_error_event(event)
        await self._event_bus.publish(_SYSTEM_STREAM, event)

    def _parse_signal_event(self, event: Event) -> Signal | None:
        payload = event.payload
        try:
            return Signal(
                id=str(payload.get("signal_id") or event.id),
                signal_type=SignalType(str(payload["signal_type"])),
                symbol=str(payload.get("symbol") or event.symbol or ""),
                quantity=self._coerce_int(payload.get("quantity"), default=0),
                price=self._dec_or_none(payload.get("price")),
                stop_loss=self._dec_or_none(payload.get("stop_loss")),
                take_profit=self._dec_or_none(payload.get("take_profit")),
                reason=str(payload.get("reason", "")),
                urgency=SignalUrgency(str(payload.get("urgency", SignalUrgency.NORMAL.value))),
                strategy_id=str(payload.get("strategy_id") or event.strategy_id or ""),
                timestamp=(
                    datetime.fromisoformat(str(payload["timestamp"]))
                    if payload.get("timestamp")
                    else event.timestamp
                ),
                metadata=self._coerce_metadata(payload.get("metadata")),
            )
        except Exception:
            logger.exception("signal_parse_failed", event_id=event.id, payload=payload)
            return None

    @staticmethod
    def _coerce_int(value: object | None, *, default: int = 0) -> int:
        if isinstance(value, int):
            return value
        if value is None or value == "":
            return default
        try:
            return int(str(value))
        except (ValueError, TypeError):
            return default

    @staticmethod
    def _coerce_metadata(value: object | None) -> dict[str, object]:
        if isinstance(value, Mapping):
            return {str(key): val for key, val in value.items()}
        if value is None:
            return {}
        return {}

    def _is_trading_day(self, now: datetime) -> bool:
        local_day = now.astimezone(self._tz).date()
        return classify_date(local_day).is_trading_day

    def _is_market_open(self, now: datetime) -> bool:
        local_now = now.astimezone(self._tz)
        trading_day = classify_date(local_now.date())
        if not trading_day.is_trading_day:
            return False
        open_time = self._parse_hhmm(self._settings.trading.market_open)
        close_time = (
            time(hour=13, minute=0)
            if trading_day.early_close
            else self._parse_hhmm(self._settings.trading.market_close)
        )
        open_dt = datetime.combine(local_now.date(), open_time, tzinfo=self._tz)
        close_dt = datetime.combine(local_now.date(), close_time, tzinfo=self._tz)
        return open_dt <= local_now <= close_dt

    def _is_within_boot_window(self, now: datetime) -> bool:
        local_now = now.astimezone(self._tz)
        trading_day = classify_date(local_now.date())
        if not trading_day.is_trading_day:
            return False

        open_time = self._parse_hhmm(self._settings.trading.market_open)
        pre_minutes = self._settings.trading.pre_market_boot_minutes
        boot_time = _shift_time(open_time, -pre_minutes)
        boot_dt = datetime.combine(local_now.date(), boot_time, tzinfo=self._tz)
        close_time = (
            time(hour=13, minute=0)
            if trading_day.early_close
            else self._parse_hhmm(self._settings.trading.market_close)
        )
        post_minutes = self._settings.trading.post_market_shutdown_minutes
        shutdown_time = _shift_time(close_time, post_minutes)
        shutdown_dt = datetime.combine(local_now.date(), shutdown_time, tzinfo=self._tz)
        return boot_dt <= local_now <= shutdown_dt

    @staticmethod
    def _parse_hhmm(value: str) -> time:
        hours, minutes = value.split(":")
        return time(hour=int(hours), minute=int(minutes))

    @staticmethod
    def _dec(value: object) -> Decimal:
        if value is None:
            return Decimal("0")
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))

    @staticmethod
    def _dec_or_none(value: object | None) -> Decimal | None:
        if value is None or value == "":
            return None
        return TradingEngine._dec(value)

    def _schedule_cancel(self, order: Order) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.warning("kill_switch_cancel_no_loop")
            return
        task = loop.create_task(self._cancel_order(order))
        self._track_background_task(task)

    def _schedule_submit(self, order: Order) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.warning("kill_switch_submit_no_loop")
            return
        task = loop.create_task(self._submit_order_direct(order))
        self._track_background_task(task)

    async def _cancel_order(self, order: Order) -> None:
        if not order.broker_id:
            return
        try:
            await self._broker.cancel_order(order.broker_id)
        except Exception:
            logger.exception("kill_switch_cancel_failed", order_id=order.id)

    async def _submit_order_direct(self, order: Order) -> None:
        try:
            result = await self._broker.submit_order(order)
        except Exception:
            logger.exception("kill_switch_submit_failed", order_id=order.id)
            return
        self._apply_submission_result(order, result)
        await self._publish_order_event(order, OrderStatus.NEW, reason="kill_switch")

    def _track_background_task(self, task: asyncio.Task[None]) -> None:
        self._background_tasks.add(task)

        def _cleanup(done_task: asyncio.Task[None]) -> None:
            self._background_tasks.discard(done_task)

        task.add_done_callback(_cleanup)


def _shift_time(base: time, minutes: int) -> time:
    total = (base.hour * 60 + base.minute) + minutes
    total = max(0, min(1439, total))
    return time(hour=total // 60, minute=total % 60)


def _map_order_event(status: OrderStatus) -> EventType:
    if status == OrderStatus.REJECTED:
        return EventType.ORDER_REJECTED
    if status == OrderStatus.CANCELLED:
        return EventType.ORDER_CANCELLED
    if status == OrderStatus.EXPIRED:
        return EventType.ORDER_EXPIRED
    if status == OrderStatus.PARTIALLY_FILLED:
        return EventType.ORDER_PARTIALLY_FILLED
    if status == OrderStatus.FILLED:
        return EventType.ORDER_FILLED
    return EventType.ORDER_SUBMITTED
