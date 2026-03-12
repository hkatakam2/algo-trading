"""Order status polling fallback."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable

from algo_trading.execution.broker import BrokerAdapter, OrderStatusCallback
from algo_trading.logging import get_logger
from algo_trading.order.models import OrderStatus

logger = get_logger("ORDER")

_TERMINAL_STATUSES = {
    OrderStatus.FILLED,
    OrderStatus.CANCELLED,
    OrderStatus.REJECTED,
    OrderStatus.EXPIRED,
}


class OrderStatusPoller:
    """Polls broker order status as a fallback to missed WebSocket updates."""

    def __init__(
        self,
        adapter: BrokerAdapter,
        *,
        interval_seconds: float = 5.0,
    ) -> None:
        self._adapter = adapter
        self._interval = interval_seconds
        self._tracked: dict[str, OrderStatus | None] = {}
        self._running = False
        self._task: asyncio.Task[None] | None = None

    def track(self, broker_order_id: str, *, status: OrderStatus | None = None) -> None:
        self._tracked[broker_order_id] = status

    def track_many(self, broker_order_ids: Iterable[str]) -> None:
        for order_id in broker_order_ids:
            self.track(order_id)

    def untrack(self, broker_order_id: str) -> None:
        self._tracked.pop(broker_order_id, None)

    async def start(self, callback: OrderStatusCallback) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop(callback))

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def _run_loop(self, callback: OrderStatusCallback) -> None:
        while self._running:
            if not self._tracked:
                await asyncio.sleep(self._interval)
                continue

            for order_id in list(self._tracked.keys()):
                try:
                    status = await self._adapter.get_order_status(order_id)
                except Exception as exc:
                    logger.warning("order_status_poll_failed", order_id=order_id, error=str(exc))
                    continue

                prev_status = self._tracked.get(order_id)
                if prev_status != status:
                    self._tracked[order_id] = status
                    result = callback(order_id, status)
                    if asyncio.iscoroutine(result):
                        await result

                if status in _TERMINAL_STATUSES:
                    self._tracked.pop(order_id, None)

            await asyncio.sleep(self._interval)
