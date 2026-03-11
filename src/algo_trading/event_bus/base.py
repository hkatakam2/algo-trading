"""Abstract EventBus interface for publish/subscribe event routing.

The EventBus decouples event producers from consumers. Implementations
must support:
- Publishing events to named streams
- Subscribing handlers to streams (optionally via consumer groups)
- Acknowledging processed messages for reliable delivery
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from algo_trading.shared.models import Event


class EventHandler(Protocol):
    """Callable that processes a single event."""

    async def __call__(self, event: Event) -> None: ...


@dataclass(frozen=True)
class Subscription:
    """A registered subscription binding a stream to a handler.

    Attributes
    ----------
    stream:
        The stream name to consume from (e.g. ``"market_data"``).
    handler:
        Async callable invoked for each event.
    group:
        Consumer group name for reliable delivery. When set, messages
        are distributed across consumers and must be acknowledged.
    consumer:
        Consumer name within the group. Auto-generated if not provided.
    """

    stream: str
    handler: EventHandler
    group: str | None = None
    consumer: str | None = None


class EventBus(ABC):
    """Abstract event bus interface.

    Lifecycle::

        bus = SomeEventBus(config)
        await bus.start()

        # Register handlers before or after start
        await bus.subscribe("market_data", handler, group="trading-engine")

        # Publish from any component
        await bus.publish("market_data", event)

        # On shutdown
        await bus.stop()
    """

    def __init__(self) -> None:
        self._subscriptions: list[Subscription] = []
        self._running = False
        self._consume_tasks: list[asyncio.Task[None]] = []

    @abstractmethod
    async def start(self) -> None:
        """Connect to the backing store and begin consuming subscribed streams."""

    @abstractmethod
    async def stop(self) -> None:
        """Stop consuming, cancel background tasks, and release connections."""

    @abstractmethod
    async def publish(self, stream: str, event: Event) -> str:
        """Publish an event to the named stream.

        Parameters
        ----------
        stream:
            Target stream name (e.g. ``"market_data"``, ``"signals"``).
        event:
            The ``Event`` instance to publish.

        Returns
        -------
        str
            The message ID assigned by the backing store.
        """

    @abstractmethod
    async def subscribe(
        self,
        stream: str,
        handler: EventHandler,
        *,
        group: str | None = None,
        consumer: str | None = None,
    ) -> Subscription:
        """Register a handler for events on a stream.

        Parameters
        ----------
        stream:
            Stream to consume from.
        handler:
            Async callable invoked for each event.
        group:
            Consumer group for reliable, at-least-once delivery.
            If ``None``, reads all messages (fan-out).
        consumer:
            Consumer identity within the group. Auto-generated if omitted.

        Returns
        -------
        Subscription
            The registered subscription.
        """

    @abstractmethod
    async def acknowledge(self, stream: str, group: str, message_id: str) -> None:
        """Acknowledge that a message has been successfully processed.

        Required when using consumer groups to prevent redelivery.

        Parameters
        ----------
        stream:
            The stream the message belongs to.
        group:
            The consumer group that received the message.
        message_id:
            The ID of the message to acknowledge.
        """

    @property
    def is_running(self) -> bool:
        """Whether the event bus is actively consuming."""
        return self._running

    @property
    def subscriptions(self) -> list[Subscription]:
        """Currently registered subscriptions."""
        return list(self._subscriptions)
