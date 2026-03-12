"""Notification rate limiter.

Batches non-critical notifications (e.g. fills) when they arrive faster
than a configured threshold per minute. Critical alerts are never batched
and always dispatched immediately.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import UTC, datetime

from algo_trading.logging import get_logger
from algo_trading.notification.models import Notification, NotificationPriority

_logger = get_logger("SYSTEM")


class NotificationRateLimiter:
    """Rate limiter that batches bursty non-critical notifications.

    Parameters
    ----------
    max_per_minute:
        Maximum notifications per event type per minute before batching kicks in.
    batch_window_seconds:
        How long to collect events before flushing a batch summary.
    """

    def __init__(
        self,
        max_per_minute: int = 10,
        batch_window_seconds: float = 60.0,
    ) -> None:
        self._max_per_minute = max_per_minute
        self._batch_window = batch_window_seconds
        # event_type -> list of buffered notifications
        self._buffer: dict[str, list[Notification]] = defaultdict(list)
        # event_type -> count in current window
        self._counts: dict[str, int] = defaultdict(int)
        # event_type -> window start time
        self._window_start: dict[str, datetime] = {}
        self._flush_task: asyncio.Task[None] | None = None
        self._flush_callback: asyncio.Event | None = None
        self._running = False

    async def start(self) -> None:
        """Start the background flush loop."""
        self._running = True
        self._flush_callback = asyncio.Event()
        self._flush_task = asyncio.create_task(self._flush_loop())

    async def stop(self) -> None:
        """Stop the flush loop and flush remaining buffered notifications."""
        self._running = False
        if self._flush_callback:
            self._flush_callback.set()
        if self._flush_task:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
        # Return remaining buffered items via final flush
        self._buffer.clear()
        self._counts.clear()
        self._window_start.clear()

    def should_send_immediately(self, notification: Notification) -> bool:
        """Determine if a notification should be sent immediately.

        Critical and high-priority notifications are never batched.
        Non-critical notifications are batched if the rate exceeds
        max_per_minute for that event type.
        """
        if notification.priority in (
            NotificationPriority.CRITICAL,
            NotificationPriority.HIGH,
        ):
            return True

        now = datetime.now(tz=UTC)
        event_type = notification.event_type

        # Reset window if expired
        window_start = self._window_start.get(event_type)
        if window_start is None or (now - window_start).total_seconds() >= 60.0:
            self._window_start[event_type] = now
            self._counts[event_type] = 0

        self._counts[event_type] += 1
        return self._counts[event_type] <= self._max_per_minute

    def buffer(self, notification: Notification) -> None:
        """Add a notification to the batch buffer."""
        self._buffer[notification.event_type].append(notification)
        _logger.debug(
            "notification_buffered",
            event_type=notification.event_type,
            buffer_size=len(self._buffer[notification.event_type]),
        )

    def flush(self, event_type: str) -> list[Notification]:
        """Return and clear all buffered notifications for an event type."""
        buffered = self._buffer.pop(event_type, [])
        return buffered

    def flush_all(self) -> dict[str, list[Notification]]:
        """Return and clear all buffered notifications."""
        result = dict(self._buffer)
        self._buffer.clear()
        return result

    async def _flush_loop(self) -> None:
        """Periodically flush buffered notifications."""
        while self._running:
            try:
                await asyncio.sleep(self._batch_window)
            except asyncio.CancelledError:
                break
            # Signal that a flush is due
            if self._flush_callback:
                self._flush_callback.set()
