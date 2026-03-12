"""Composite EventBus that routes hot-path events in-process and persists via Redis."""

from __future__ import annotations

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

    @property
    def durable_bus(self) -> EventBus:
        return self._durable_bus

    @property
    def local_bus(self) -> EventBus:
        return self._local_bus

    async def start(self) -> None:
        if self._running:
            return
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

    async def publish(self, stream: str, event: Event) -> str:
        if not self._running:
            return event.id

        await self._local_bus.publish(stream, event)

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
