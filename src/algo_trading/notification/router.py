"""Notification router — subscribes to event bus and dispatches notifications.

The router is the central coordinator for the notification service:
1. Subscribes to relevant event bus streams
2. Matches incoming events against routing rules
3. Applies rate limiting (batches fills, never batches critical)
4. Dispatches to configured channel senders (FCM, SendGrid, Twilio)
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from algo_trading.config.models import NotificationsConfig
from algo_trading.logging import get_logger
from algo_trading.notification.channels import (
    ChannelSender,
    FCMSender,
    SendGridSender,
    TwilioSender,
)
from algo_trading.notification.models import (
    DeliveryResult,
    Notification,
    NotificationChannel,
    NotificationPriority,
    RoutingRule,
)
from algo_trading.notification.rate_limiter import NotificationRateLimiter
from algo_trading.notification.rules import DEFAULT_RULES, build_rules_index

if TYPE_CHECKING:
    from algo_trading.event_bus.base import EventBus
    from algo_trading.shared.models import Event

_logger = get_logger("SYSTEM")

# Streams to subscribe to for notification-eligible events
_NOTIFICATION_STREAMS = ["orders", "positions", "risk", "system"]


class NotificationRouter:
    """Routes events to notification channels based on configurable rules.

    Parameters
    ----------
    config:
        Notification service configuration.
    event_bus:
        Event bus to subscribe to for incoming events.
    rules:
        Routing rules. Defaults to blueprint §10.3 rules.
    rate_limiter:
        Rate limiter for batching bursty notifications.
    senders:
        Channel senders. If None, creates defaults from config.
    """

    def __init__(
        self,
        config: NotificationsConfig,
        event_bus: EventBus,
        *,
        rules: list[RoutingRule] | None = None,
        rate_limiter: NotificationRateLimiter | None = None,
        senders: dict[NotificationChannel, ChannelSender] | None = None,
    ) -> None:
        self._config = config
        self._event_bus = event_bus
        self._rules_index = build_rules_index(rules or DEFAULT_RULES)
        self._rate_limiter = rate_limiter or NotificationRateLimiter()
        self._senders = senders or self._create_default_senders(config)
        self._running = False
        self._flush_task: asyncio.Task[None] | None = None
        self._delivery_results: list[DeliveryResult] = []

    @staticmethod
    def _create_default_senders(
        config: NotificationsConfig,
    ) -> dict[NotificationChannel, ChannelSender]:
        """Create channel senders from configuration."""
        senders: dict[NotificationChannel, ChannelSender] = {}

        if config.fcm.enabled:
            senders[NotificationChannel.PUSH] = FCMSender(
                credentials_env=config.fcm.credentials_env,
            )

        if config.email.enabled:
            senders[NotificationChannel.EMAIL] = SendGridSender(
                api_key_env=config.email.api_key_env,
                from_address=config.email.from_address,
                to_address=config.email.to_address,
            )

        if config.sms.enabled:
            senders[NotificationChannel.SMS] = TwilioSender(
                account_sid_env=config.sms.account_sid_env,
                auth_token_env=config.sms.auth_token_env,
                from_number=config.sms.from_number,
                to_number=config.sms.to_number,
            )

        return senders

    async def start(self) -> None:
        """Subscribe to event bus streams and start processing."""
        if not self._config.enabled:
            _logger.info("notification_service_disabled")
            return

        self._running = True
        await self._rate_limiter.start()

        # Subscribe to notification-eligible streams
        for stream in _NOTIFICATION_STREAMS:
            await self._event_bus.subscribe(
                stream,
                self._handle_event,
                group="notification-service",
            )

        # Start periodic flush for batched notifications
        self._flush_task = asyncio.create_task(self._periodic_flush())

        _logger.info(
            "notification_router_started",
            streams=_NOTIFICATION_STREAMS,
            channels=list(self._senders.keys()),
            rules_count=len(self._rules_index),
        )

    async def stop(self) -> None:
        """Stop processing and flush remaining batched notifications."""
        self._running = False

        if self._flush_task:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass

        # Flush remaining batched notifications
        remaining = self._rate_limiter.flush_all()
        for event_type, notifications in remaining.items():
            if notifications:
                batch = self._create_batch_summary(event_type, notifications)
                await self._dispatch(batch)

        await self._rate_limiter.stop()
        _logger.info("notification_router_stopped")

    async def _handle_event(self, event: Event) -> None:
        """Process an event from the event bus.

        Looks up the routing rule, creates a notification, applies
        rate limiting, and dispatches or buffers accordingly.
        """
        rule = self._rules_index.get(event.event_type)
        if rule is None:
            return  # No rule for this event type — skip silently

        notification = self._build_notification(event, rule)

        if self._rate_limiter.should_send_immediately(notification):
            await self._dispatch(notification)
        else:
            self._rate_limiter.buffer(notification)
            _logger.debug(
                "notification_rate_limited",
                event_type=event.event_type,
                notification_id=notification.id,
            )

    def _build_notification(self, event: Event, rule: RoutingRule) -> Notification:
        """Create a Notification from an event and its routing rule."""
        payload = dict(event.payload)
        payload["timestamp"] = str(event.timestamp)
        if event.symbol:
            payload.setdefault("symbol", event.symbol)

        try:
            title = rule.title_template.format(**payload)
        except (KeyError, IndexError):
            title = rule.title_template

        try:
            body = rule.body_template.format(**payload)
        except (KeyError, IndexError):
            body = str(payload)

        return Notification(
            title=title,
            body=body,
            priority=rule.priority,
            channels=list(rule.channels),
            event_type=event.event_type,
            correlation_id=event.correlation_id,
            symbol=event.symbol,
            metadata=payload,
        )

    def _create_batch_summary(
        self, event_type: str, notifications: list[Notification]
    ) -> Notification:
        """Create a single summary notification from a batch."""
        count = len(notifications)
        rule = self._rules_index.get(event_type)
        channels = rule.channels if rule else [NotificationChannel.PUSH]
        priority = rule.priority if rule else NotificationPriority.NORMAL

        # Collect unique symbols from the batch
        symbols = {n.symbol for n in notifications if n.symbol}
        symbols_str = ", ".join(sorted(symbols)) if symbols else "multiple"

        return Notification(
            title=f"{count} {event_type} events",
            body=f"Batched {count} notifications for: {symbols_str}",
            priority=priority,
            channels=list(channels),
            event_type=event_type,
            symbol=None,
        )

    async def _dispatch(self, notification: Notification) -> list[DeliveryResult]:
        """Send a notification to all its configured channels."""
        results: list[DeliveryResult] = []

        for channel in notification.channels:
            sender = self._senders.get(channel)
            if sender is None:
                _logger.warning(
                    "no_sender_for_channel",
                    channel=channel,
                    notification_id=notification.id,
                )
                results.append(
                    DeliveryResult(
                        notification_id=notification.id,
                        channel=channel,
                        success=False,
                        error=f"No sender configured for {channel}",
                    )
                )
                continue

            result = await sender.send(notification)
            results.append(result)

            if result.success:
                _logger.info(
                    "notification_delivered",
                    notification_id=notification.id,
                    channel=channel,
                    priority=notification.priority,
                    event_type=notification.event_type,
                )
            else:
                _logger.error(
                    "notification_delivery_failed",
                    notification_id=notification.id,
                    channel=channel,
                    error=result.error,
                )

        self._delivery_results.extend(results)
        return results

    async def _periodic_flush(self) -> None:
        """Periodically flush batched notifications."""
        while self._running:
            try:
                await asyncio.sleep(self._rate_limiter._batch_window)
            except asyncio.CancelledError:
                break

            batched = self._rate_limiter.flush_all()
            for event_type, notifications in batched.items():
                if notifications:
                    batch = self._create_batch_summary(event_type, notifications)
                    await self._dispatch(batch)
                    _logger.info(
                        "batch_flushed",
                        event_type=event_type,
                        count=len(notifications),
                    )

    @property
    def delivery_results(self) -> list[DeliveryResult]:
        """Recent delivery results (for monitoring/testing)."""
        return list(self._delivery_results)

    @property
    def is_running(self) -> bool:
        return self._running
