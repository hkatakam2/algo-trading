"""Alpaca broker adapter implementation using alpaca-py SDK."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import TypeVar

from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide as AlpacaOrderSide
from alpaca.trading.enums import OrderStatus as AlpacaOrderStatus
from alpaca.trading.enums import OrderType as AlpacaOrderType
from alpaca.trading.enums import TimeInForce as AlpacaTimeInForce
from alpaca.trading.enums import TradeEvent
from alpaca.trading.models import Order as AlpacaOrder
from alpaca.trading.models import TradeUpdate
from alpaca.trading.requests import (
    LimitOrderRequest,
    MarketOrderRequest,
    OrderRequest,
    StopLimitOrderRequest,
    StopOrderRequest,
)
from alpaca.trading.stream import TradingStream

from algo_trading.config.models import AlpacaConfig, Environment, OrderType, Settings
from algo_trading.execution.broker import (
    BrokerAdapter,
    BrokerOrderResult,
    CircuitBreaker,
    OrderUpdate,
    OrderUpdateHandler,
    RateLimiter,
)
from algo_trading.logging import get_logger
from algo_trading.order.models import (
    AccountInfo,
    Order,
    OrderSide,
    OrderStatus,
    Position,
    TimeInForce,
)

logger = get_logger("ORDER")

# Stream reconnection backoff
_RECONNECT_BASE_DELAY = 1.0
_RECONNECT_MAX_DELAY = 30.0

_T = TypeVar("_T")


class AlpacaAdapter(BrokerAdapter):
    """Alpaca broker adapter (trading + order updates)."""

    def __init__(
        self,
        settings: Settings,
        *,
        rate_limiter: RateLimiter | None = None,
        circuit_breaker: CircuitBreaker | None = None,
    ) -> None:
        self._settings = settings
        self._alpaca_config: AlpacaConfig = settings.broker.alpaca
        self._rate_limiter = rate_limiter or RateLimiter(
            max_calls=self._alpaca_config.max_orders_per_minute,
            interval_seconds=60.0,
        )
        self._circuit_breaker = circuit_breaker or CircuitBreaker(name="alpaca")

        self._client: TradingClient | None = None
        self._stream: TradingStream | None = None
        self._stream_task: asyncio.Task[None] | None = None
        self._stream_running = False
        self._order_update_cb: OrderUpdateHandler | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> bool:
        if self._client is not None:
            return True

        api_key, api_secret = self._resolve_credentials()
        if not api_key or not api_secret:
            logger.warning("alpaca_credentials_missing")
            return False

        paper = self._settings.env != Environment.LIVE
        self._client = TradingClient(
            api_key=api_key,
            secret_key=api_secret,
            paper=paper,
            url_override=self._alpaca_config.base_url,
        )
        self._stream = TradingStream(
            api_key=api_key,
            secret_key=api_secret,
            paper=paper,
            url_override=self._alpaca_config.base_url,
        )

        logger.info("alpaca_adapter_connected", paper=paper, base_url=self._alpaca_config.base_url)
        return True

    async def disconnect(self) -> None:
        if self._stream_task and not self._stream_task.done():
            self._stream_task.cancel()
            try:
                await self._stream_task
            except asyncio.CancelledError:
                pass

        if self._stream:
            try:
                self._stream.stop()
            except Exception:
                logger.debug("alpaca_stream_stop_failed", exc_info=True)

        self._stream_running = False
        self._stream_task = None
        self._stream = None
        self._client = None
        self._order_update_cb = None

        logger.info("alpaca_adapter_disconnected")

    # ------------------------------------------------------------------
    # Account + positions
    # ------------------------------------------------------------------

    async def get_account(self) -> AccountInfo:
        client = self._require_client()
        account = await self._call_broker(client.get_account, context="get_account")

        equity = _dec(getattr(account, "equity", 0))
        buying_power = _dec(getattr(account, "buying_power", 0))
        cash = _dec(getattr(account, "cash", 0))

        long_value = _dec(getattr(account, "long_market_value", 0))
        short_value = _dec(getattr(account, "short_market_value", 0))
        positions_value = long_value + short_value

        portfolio_value = _dec(getattr(account, "portfolio_value", 0))
        if positions_value <= 0 and portfolio_value >= cash:
            positions_value = portfolio_value - cash

        if positions_value < 0:
            positions_value = Decimal("0")

        return AccountInfo(
            equity=equity,
            buying_power=buying_power,
            cash=cash,
            positions_value=positions_value,
        )

    async def get_positions(self) -> list[Position]:
        client = self._require_client()
        positions = await self._call_broker(client.get_all_positions, context="get_positions")

        result: list[Position] = []
        for pos in positions:
            qty = _dec(getattr(pos, "qty", 0))
            side = str(getattr(pos, "side", "long")).lower()
            if side == "short" and qty > 0:
                qty = -qty

            result.append(
                Position(
                    symbol=str(getattr(pos, "symbol", "")).upper(),
                    quantity=qty,
                    avg_entry_price=_dec(getattr(pos, "avg_entry_price", 0)),
                    current_price=_dec(getattr(pos, "current_price", 0)),
                    unrealized_pnl=_dec(getattr(pos, "unrealized_pl", 0)),
                    realized_pnl=Decimal("0"),
                    strategy_id=None,
                )
            )

        return result

    # ------------------------------------------------------------------
    # Orders
    # ------------------------------------------------------------------

    async def submit_order(self, order: Order) -> BrokerOrderResult:
        self._circuit_breaker.assert_closed()
        client = self._require_client()

        await self._rate_limiter.acquire()
        order_request = _build_order_request(order)

        def _submit() -> AlpacaOrder:
            return client.submit_order(order_request)

        alpaca_order = await self._call_broker(_submit, context="submit_order")

        status = _map_order_status(alpaca_order.status)
        order.broker_id = str(alpaca_order.id)
        order.status = status
        order.updated_at = datetime.now(tz=UTC)
        order.filled_qty = _dec(getattr(alpaca_order, "filled_qty", order.filled_qty))
        order.avg_fill_price = _dec_or_none(getattr(alpaca_order, "filled_avg_price", None))

        return BrokerOrderResult(
            broker_order_id=str(alpaca_order.id),
            status=status,
            submitted_at=getattr(alpaca_order, "submitted_at", None),
            filled_qty=order.filled_qty,
            avg_fill_price=order.avg_fill_price,
            raw=alpaca_order,
        )

    async def cancel_order(self, broker_order_id: str) -> bool:
        self._circuit_breaker.assert_closed()
        client = self._require_client()

        await self._rate_limiter.acquire()

        def _cancel() -> None:
            client.cancel_order_by_id(broker_order_id)

        await self._call_broker(_cancel, context="cancel_order")
        return True

    async def get_order_status(self, broker_order_id: str) -> OrderStatus:
        client = self._require_client()

        await self._rate_limiter.acquire()

        def _get() -> AlpacaOrder:
            return client.get_order_by_id(broker_order_id)

        alpaca_order = await self._call_broker(_get, context="get_order_status")
        return _map_order_status(alpaca_order.status)

    # ------------------------------------------------------------------
    # Order updates stream
    # ------------------------------------------------------------------

    async def subscribe_order_updates(self, callback: OrderUpdateHandler) -> None:
        self._order_update_cb = callback
        stream = self._require_stream()
        stream.subscribe_trade_updates(self._on_trade_update)

        if self._stream_task and not self._stream_task.done():
            return

        self._stream_running = True
        self._stream_task = asyncio.create_task(self._run_stream_loop())
        logger.info("alpaca_order_updates_subscribed")

    async def _run_stream_loop(self) -> None:
        delay = _RECONNECT_BASE_DELAY
        while self._stream_running:
            try:
                stream = self._require_stream()
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, stream.run)
                delay = _RECONNECT_BASE_DELAY
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(
                    "alpaca_order_stream_disconnected",
                    error=str(exc),
                    retry_in_seconds=delay,
                )
                if not self._stream_running:
                    break
                await asyncio.sleep(delay)
                delay = min(delay * 2, _RECONNECT_MAX_DELAY)
                self._recreate_stream()

    async def _on_trade_update(self, trade_update: TradeUpdate) -> None:
        if self._order_update_cb is None:
            return

        update = _build_order_update(trade_update)
        result = self._order_update_cb(update)
        if asyncio.iscoroutine(result):
            await result

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _resolve_credentials(self) -> tuple[str, str]:
        api_key = os.environ.get(self._alpaca_config.api_key_env, "")
        api_secret = os.environ.get(self._alpaca_config.api_secret_env, "")
        return api_key, api_secret

    def _require_client(self) -> TradingClient:
        if self._client is None:
            msg = "AlpacaAdapter not connected"
            raise RuntimeError(msg)
        return self._client

    def _require_stream(self) -> TradingStream:
        if self._stream is None:
            msg = "AlpacaAdapter stream not initialized"
            raise RuntimeError(msg)
        return self._stream

    def _recreate_stream(self) -> None:
        api_key, api_secret = self._resolve_credentials()
        if not api_key or not api_secret:
            logger.warning("alpaca_credentials_missing")
            return

        paper = self._settings.env != Environment.LIVE
        self._stream = TradingStream(
            api_key=api_key,
            secret_key=api_secret,
            paper=paper,
            url_override=self._alpaca_config.base_url,
        )
        if self._order_update_cb is not None:
            self._stream.subscribe_trade_updates(self._on_trade_update)

    async def _call_broker(self, fn: Callable[[], _T], *, context: str) -> _T:
        loop = asyncio.get_running_loop()
        try:
            result = await loop.run_in_executor(None, fn)
        except Exception as exc:
            self._circuit_breaker.record_error(exc, context=context)
            raise
        else:
            self._circuit_breaker.record_success()
            return result


# ---------------------------------------------------------------------------
# Mapping helpers
# ---------------------------------------------------------------------------


def _dec(value: object, default: Decimal | None = None) -> Decimal:
    if value is None:
        return default if default is not None else Decimal("0")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except Exception:
        return default if default is not None else Decimal("0")


def _dec_or_none(value: object | None) -> Decimal | None:
    if value is None:
        return None
    return _dec(value)


def _map_order_status(status: AlpacaOrderStatus | str) -> OrderStatus:
    value = status.value if isinstance(status, AlpacaOrderStatus) else str(status)
    value = value.lower()

    if value in {"pending_new"}:
        return OrderStatus.PENDING_NEW
    if value in {"pending_cancel"}:
        return OrderStatus.PENDING_CANCEL
    if value in {"partially_filled"}:
        return OrderStatus.PARTIALLY_FILLED
    if value in {"filled"}:
        return OrderStatus.FILLED
    if value in {"canceled", "cancelled"}:
        return OrderStatus.CANCELLED
    if value in {"expired", "done_for_day"}:
        return OrderStatus.EXPIRED
    if value in {"rejected"}:
        return OrderStatus.REJECTED
    if value in {
        "new",
        "accepted",
        "accepted_for_bidding",
        "pending_review",
        "pending_replace",
        "replaced",
    }:
        return OrderStatus.NEW

    return OrderStatus.NEW


def _map_trade_event(event: TradeEvent | str) -> OrderStatus | None:
    value = event.value if isinstance(event, TradeEvent) else str(event)
    value = value.lower()

    mapping = {
        "fill": OrderStatus.FILLED,
        "partial_fill": OrderStatus.PARTIALLY_FILLED,
        "canceled": OrderStatus.CANCELLED,
        "rejected": OrderStatus.REJECTED,
        "expired": OrderStatus.EXPIRED,
        "pending_cancel": OrderStatus.PENDING_CANCEL,
        "pending_new": OrderStatus.PENDING_NEW,
        "accepted": OrderStatus.NEW,
        "new": OrderStatus.NEW,
        "replaced": OrderStatus.NEW,
        "pending_replace": OrderStatus.NEW,
        "restated": OrderStatus.NEW,
    }
    return mapping.get(value)


def _map_side(side: OrderSide) -> AlpacaOrderSide:
    return AlpacaOrderSide.BUY if side == OrderSide.BUY else AlpacaOrderSide.SELL


def _map_tif(tif: TimeInForce) -> AlpacaTimeInForce:
    mapping = {
        TimeInForce.DAY: AlpacaTimeInForce.DAY,
        TimeInForce.GTC: AlpacaTimeInForce.GTC,
        TimeInForce.IOC: AlpacaTimeInForce.IOC,
        TimeInForce.FOK: AlpacaTimeInForce.FOK,
    }
    return mapping.get(tif, AlpacaTimeInForce.DAY)


def _build_order_request(order: Order) -> OrderRequest:
    side = _map_side(order.side)
    tif = _map_tif(order.time_in_force)
    qty = float(order.quantity)

    if order.type == OrderType.MARKET:
        return MarketOrderRequest(
            symbol=order.symbol,
            qty=qty,
            side=side,
            type=AlpacaOrderType.MARKET,
            time_in_force=tif,
            client_order_id=order.client_order_id,
        )

    if order.type == OrderType.LIMIT:
        return LimitOrderRequest(
            symbol=order.symbol,
            qty=qty,
            side=side,
            type=AlpacaOrderType.LIMIT,
            time_in_force=tif,
            limit_price=float(order.limit_price or 0),
            client_order_id=order.client_order_id,
        )

    if order.type == OrderType.STOP:
        return StopOrderRequest(
            symbol=order.symbol,
            qty=qty,
            side=side,
            type=AlpacaOrderType.STOP,
            time_in_force=tif,
            stop_price=float(order.stop_price or 0),
            client_order_id=order.client_order_id,
        )

    if order.type == OrderType.STOP_LIMIT:
        return StopLimitOrderRequest(
            symbol=order.symbol,
            qty=qty,
            side=side,
            type=AlpacaOrderType.STOP_LIMIT,
            time_in_force=tif,
            stop_price=float(order.stop_price or 0),
            limit_price=float(order.limit_price or 0),
            client_order_id=order.client_order_id,
        )

    msg = f"Unsupported order type: {order.type}"
    raise ValueError(msg)


def _build_order_update(trade_update: TradeUpdate) -> OrderUpdate:
    alpaca_order = trade_update.order
    event_status = _map_trade_event(trade_update.event)
    status = event_status or _map_order_status(alpaca_order.status)

    filled_qty = _dec(
        getattr(alpaca_order, "filled_qty", None),
        default=_dec(trade_update.qty, default=Decimal("0")),
    )
    avg_price = _dec_or_none(getattr(alpaca_order, "filled_avg_price", None))
    if avg_price is None:
        avg_price = _dec_or_none(trade_update.price)

    return OrderUpdate(
        broker_order_id=str(alpaca_order.id),
        status=status,
        event=str(trade_update.event),
        filled_qty=filled_qty,
        avg_fill_price=avg_price,
        symbol=str(getattr(alpaca_order, "symbol", "")) or None,
        client_order_id=str(getattr(alpaca_order, "client_order_id", "")) or None,
        raw=trade_update,
    )
