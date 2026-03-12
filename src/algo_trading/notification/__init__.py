"""Notification service — routes events to push, email, and SMS channels.

Public API:
    NotificationRouter — subscribes to event bus, applies rules, dispatches
    NotificationPriority — LOW, NORMAL, HIGH, CRITICAL
    NotificationChannel — PUSH, EMAIL, SMS
    Notification — notification data model
    RoutingRule — event type → priority + channels mapping
    NotificationRateLimiter — batches bursty non-critical notifications
"""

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
from algo_trading.notification.router import NotificationRouter
from algo_trading.notification.rules import DEFAULT_RULES, build_rules_index

__all__ = [
    "DEFAULT_RULES",
    "ChannelSender",
    "DeliveryResult",
    "FCMSender",
    "Notification",
    "NotificationChannel",
    "NotificationPriority",
    "NotificationRateLimiter",
    "NotificationRouter",
    "RoutingRule",
    "SendGridSender",
    "TwilioSender",
    "build_rules_index",
]
