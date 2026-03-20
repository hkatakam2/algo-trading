"""Abstract EventStore interface for event persistence and replay.

The EventStore persists all system events to durable storage for audit,
replay, and debugging. Implementations must support:
- Writing individual events and batches
- Querying/replaying events by time range, type, and symbol
- Graceful fallback when the backing store is unreachable
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from algo_trading.shared.models import Event, EventType


class EventStore(ABC):
    """Abstract event store interface.

    Lifecycle::

        store = SomeEventStore(config)
        await store.start()

        # Write events
        await store.write(event)
        await store.write_batch([event1, event2])

        # Replay events
        events = await store.replay(
            start=datetime(...), end=datetime(...),
            event_type=EventType.BAR_ARRIVED,
            symbol="AAPL",
        )

        # On shutdown
        await store.stop()
    """

    @abstractmethod
    async def start(self) -> None:
        """Connect to the backing store and prepare for writes."""

    @abstractmethod
    async def stop(self) -> None:
        """Flush pending writes and release connections."""

    @abstractmethod
    async def write(self, event: Event) -> int | None:
        """Persist a single event.

        Parameters
        ----------
        event:
            The ``Event`` instance to persist.

        Returns
        -------
        int | None
            The database row ID if persisted to the primary store,
            or ``None`` if written to fallback.
        """

    @abstractmethod
    async def write_batch(self, events: list[Event]) -> int:
        """Persist a batch of events.

        Parameters
        ----------
        events:
            List of ``Event`` instances to persist.

        Returns
        -------
        int
            Number of events successfully written.
        """

    @abstractmethod
    async def replay(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        event_type: EventType | None = None,
        symbol: str | None = None,
        strategy_id: str | None = None,
        limit: int = 10000,
    ) -> list[Event]:
        """Query events by time range, type, symbol, or strategy.

        Parameters
        ----------
        start:
            Inclusive lower bound on event timestamp.
        end:
            Exclusive upper bound on event timestamp.
        event_type:
            Filter by event type.
        symbol:
            Filter by symbol (case-insensitive).
        strategy_id:
            Filter by strategy ID.
        limit:
            Maximum number of events to return.

        Returns
        -------
        list[Event]
            Events matching the query, ordered by timestamp ascending.
        """

    @abstractmethod
    async def replay_multi(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        event_types: list[EventType] | None = None,
        symbol: str | None = None,
        strategy_id: str | None = None,
        limit: int = 100000,
    ) -> list[Event]:
        """Query events matching any of the given event types.

        Like :meth:`replay` but accepts multiple event types in a single
        query, avoiding multiple round-trips to the database.

        Parameters
        ----------
        start:
            Inclusive lower bound on event timestamp.
        end:
            Exclusive upper bound on event timestamp.
        event_types:
            Filter by any of these event types.
        symbol:
            Filter by symbol (case-insensitive).
        strategy_id:
            Filter by strategy ID.
        limit:
            Maximum number of events to return.

        Returns
        -------
        list[Event]
            Events matching the query, ordered by timestamp ascending.
        """

    @abstractmethod
    async def count(
        self,
        *,
        event_type: EventType | None = None,
        symbol: str | None = None,
        strategy_id: str | None = None,
    ) -> int:
        """Count events matching the given filters.

        Returns
        -------
        int
            Number of matching events.
        """

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Whether the store has a live connection to the primary backing store."""
