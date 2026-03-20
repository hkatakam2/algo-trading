"""Composite EventBus that routes hot-path events in-process and persists via Redis."""

from __future__ import annotations

import asyncio

from algo_trading.event_bus.base import EventBus, EventHandler, Subscription
from algo_trading.logging import get_logger
from algo_trading.shared.models import Event

logger = get_logger("SYSTEM")


class HotPathEventBus(EventBus):
    """Event bus that fans out to local and durable backends.

    Hot-path consumers subscribe to the in-process bus for low latency,
    while events are also published to the durable bus for persistence
    and downstream async processing.
    """

    def __init__(self, local_bus: EventBus, durable_bus: EventBus) -> None:
        super().__init__()
        self._local_bus = local_bus
        self._durable_bus = durable_bus
        self._main_loop: asyncio.AbstractEventLoop | None = None

    @property
    def durable_bus(self) -> EventBus:
        return self._durable_bus

    @property
    def local_bus(self) -> EventBus:
        return self._local_bus

    async def start(self) -> None:
        if self._running:
            return
        self._main_loop = asyncio.get_running_loop()
        await self._local_bus.start()
        try:
            await self._durable_bus.start()
        except Exception:
            logger.warning("event_bus_start_degraded", backend="redis_streams", exc_info=True)
        self._running = True
        logger.info("event_bus_started", backend="hot_path")

    async def stop(self) -> None:
        if not self._running:
            return
        await self._local_bus.stop()
        await self._durable_bus.stop()
        self._running = False
        logger.info("event_bus_stopped", backend="hot_path")

    def _on_main_loop(self) -> bool:
        """Check if we are running on the main event loop."""
        if self._main_loop is None:
            return True
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            return False
        return current is self._main_loop

    async def publish(self, stream: str, event: Event) -> str:
        if not self._running:
            return event.id

        await self._local_bus.publish(stream, event)

        # When called from a non-main event loop (e.g. Alpaca WebSocket
        # thread), schedule the durable publish on the main loop instead
        # of skipping it — otherwise events never reach Redis/PostgreSQL.
        if not self._on_main_loop():
            if self._main_loop is not None and self._main_loop.is_running():
                asyncio.run_coroutine_threadsafe(
                    self._publish_durable_safe(stream, event),
                    self._main_loop,
                )
            return event.id

        try:
            return await self._durable_bus.publish(stream, event)
        except Exception:
            logger.warning(
                "event_bus_publish_degraded",
                stream=stream,
                event_type=event.event_type.value,
                event_id=event.id,
                exc_info=True,
            )
            return event.id

    async def _publish_durable_safe(self, stream: str, event: Event) -> None:
        """Publish to the durable bus with exception handling.

        Used when scheduling a cross-loop publish via run_coroutine_threadsafe.
        """
        try:
            await self._durable_bus.publish(stream, event)
        except Exception:
            logger.warning(
                "event_bus_publish_degraded",
                stream=stream,
                event_type=event.event_type.value,
                event_id=event.id,
                exc_info=True,
            )

    async def subscribe(
        self,
        stream: str,
        handler: EventHandler,
        *,
        group: str | None = None,
        consumer: str | None = None,
    ) -> Subscription:
        sub = await self._local_bus.subscribe(
            stream,
            handler,
            group=group,
            consumer=consumer,
        )
        self._subscriptions.append(sub)
        return sub

    async def acknowledge(self, stream: str, group: str, message_id: str) -> None:
        await self._durable_bus.acknowledge(stream, group, message_id)
