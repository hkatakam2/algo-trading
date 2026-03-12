"""Notification service that subscribes to events and routes alerts."""

from __future__ import annotations

from dataclasses import dataclass, field

from algo_trading.event_bus.base import EventBus
from algo_trading.logging import get_logger
from algo_trading.notification.router import NotificationRouter

logger = get_logger("SYSTEM")

_DEFAULT_STREAMS = ["orders", "risk", "system", "positions"]


@dataclass
class NotificationService:
    """Subscribe to event streams and dispatch notifications."""

    event_bus: EventBus
    router: NotificationRouter
    streams: list[str] = field(default_factory=lambda: list(_DEFAULT_STREAMS))
    consumer_group: str = "notification-service"

    _running: bool = False

    async def start(self) -> None:
        if self._running:
            return

        for stream in self.streams:
            await self.event_bus.subscribe(
                stream,
                self.router._handle_event,
                group=self.consumer_group,
            )

        self._running = True
        logger.info(
            "notification_service_started",
            streams=self.streams,
            consumer_group=self.consumer_group,
        )

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        logger.info("notification_service_stopped")

    @property
    def is_running(self) -> bool:
        return self._running
