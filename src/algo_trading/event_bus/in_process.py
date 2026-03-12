"""In-process EventBus implementation for hot-path fallback routing."""

from __future__ import annotations

import uuid

from algo_trading.event_bus.base import EventBus, EventHandler, Subscription
from algo_trading.logging import get_logger
from algo_trading.shared.models import Event

logger = get_logger("SYSTEM")


class InProcessEventBus(EventBus):
    """Event bus that dispatches events directly to local subscribers.

    This is used as a hot-path fallback when Redis is unavailable.
    """

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        logger.info("event_bus_started", backend="in_process")

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._consume_tasks.clear()
        logger.info("event_bus_stopped", backend="in_process")

    async def publish(self, stream: str, event: Event) -> str:
        if not self._running:
            return event.id

        for sub in list(self._subscriptions):
            if sub.stream != stream:
                continue
            try:
                await sub.handler(event)
            except Exception:
                logger.exception(
                    "event_bus_handler_error",
                    stream=stream,
                    event_type=event.event_type.value,
                    event_id=event.id,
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
        if group and not consumer:
            consumer = f"consumer-{uuid.uuid4().hex[:8]}"

        sub = Subscription(
            stream=stream,
            handler=handler,
            group=group,
            consumer=consumer,
        )
        self._subscriptions.append(sub)

        logger.info(
            "event_bus_subscribed",
            backend="in_process",
            stream=stream,
            group=group,
            consumer=consumer,
        )
        return sub

    async def acknowledge(self, stream: str, group: str, message_id: str) -> None:
        # No-op for in-process delivery.
        return None
