"""Async event writer: subscribes to Redis Streams and persists to PostgreSQL.

The EventWriter bridges the event bus (Redis Streams) and the event store
(PostgreSQL). It subscribes to all event streams and writes every event
to the database for audit, replay, and debugging.

Runs as a background task alongside the main trading engine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from algo_trading.event_store.base import EventStore
from algo_trading.logging import get_logger

if TYPE_CHECKING:
    from algo_trading.event_bus.base import EventBus
    from algo_trading.shared.models import Event

logger = get_logger("SYSTEM")

# Streams to subscribe to for event persistence
_DEFAULT_STREAMS = [
    "market_data",
    "signals",
    "orders",
    "risk",
    "positions",
    "system",
]

# Consumer group name for the event writer
_CONSUMER_GROUP = "event-store-writer"


class EventWriter:
    """Bridges the event bus to the event store.

    Subscribes to Redis Streams via a dedicated consumer group and
    persists every event to PostgreSQL. Uses the event bus's built-in
    acknowledgment — events are only acked after successful DB write.

    Parameters
    ----------
    event_bus:
        The event bus to subscribe to.
    event_store:
        The event store to persist events to.
    streams:
        List of stream names to subscribe to.
        Defaults to all known system streams.
    """

    def __init__(
        self,
        event_bus: EventBus,
        event_store: EventStore,
        *,
        streams: list[str] | None = None,
    ) -> None:
        self._event_bus = event_bus
        self._event_store = event_store
        self._streams = streams or list(_DEFAULT_STREAMS)
        self._running = False
        self._events_written = 0
        self._events_failed = 0

    async def start(self) -> None:
        """Subscribe to all configured streams."""
        if self._running:
            return

        for stream in self._streams:
            await self._event_bus.subscribe(
                stream,
                self._handle_event,
                group=_CONSUMER_GROUP,
            )

        self._running = True
        logger.info(
            "event_writer_started",
            streams=self._streams,
            consumer_group=_CONSUMER_GROUP,
        )

    async def stop(self) -> None:
        """Stop the event writer."""
        if not self._running:
            return

        self._running = False
        logger.info(
            "event_writer_stopped",
            events_written=self._events_written,
            events_failed=self._events_failed,
        )

    async def _handle_event(self, event: Event) -> None:
        """Handle a single event from the event bus by persisting it."""
        try:
            await self._event_store.write(event)
            self._events_written += 1

        except Exception:
            self._events_failed += 1
            logger.exception(
                "event_writer_persist_failed",
                event_type=event.event_type.value,
                event_id=event.id,
            )
            # Re-raise so the event bus does NOT acknowledge the message,
            # allowing it to be redelivered
            raise

    @property
    def is_running(self) -> bool:
        """Whether the event writer is actively consuming."""
        return self._running

    @property
    def events_written(self) -> int:
        """Total number of events successfully written."""
        return self._events_written

    @property
    def events_failed(self) -> int:
        """Total number of events that failed to write."""
        return self._events_failed
