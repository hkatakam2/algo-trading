"""Notification routing rules and dispatch logic."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from algo_trading.shared.models import Event, EventType

_ZERO = Decimal("0")


class NotificationPriority(StrEnum):
    """Notification priority levels."""

    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class NotificationChannelType(StrEnum):
    """Supported notification delivery channels."""

    PUSH = "push"
    EMAIL = "email"
    SMS = "sms"
    PHONE = "phone"
    IN_APP = "in_app"


@dataclass(frozen=True)
class NotificationMessage:
    """Normalized notification payload."""

    title: str
    body: str
    priority: NotificationPriority
    event_type: EventType
    event_id: str
    metadata: dict[str, object] = field(default_factory=dict)


class NotificationChannel(Protocol):
    """Protocol for notification delivery channels."""

    name: NotificationChannelType

    async def send(self, message: NotificationMessage) -> None: ...


@dataclass(frozen=True)
class NotificationRule:
    """Routing rule mapping events to channels."""

    event_types: tuple[EventType, ...]
    priority: NotificationPriority
    channels: tuple[NotificationChannelType, ...]
    condition: Callable[[Event], bool] | None = None

    def matches(self, event: Event) -> bool:
        if event.event_type not in self.event_types:
            return False
        if self.condition is None:
            return True
        return self.condition(event)


@dataclass(frozen=True)
class NotificationRoutingConfig:
    """Configurable thresholds for routing rules."""

    position_pnl_threshold: Decimal = Decimal("500")


@dataclass(frozen=True)
class NotificationDispatch:
    """Record of a dispatched notification."""

    channel: NotificationChannelType
    message: NotificationMessage


class NotificationRouter:
    """Routes events to notification channels based on rules."""

    def __init__(
        self,
        rules: Iterable[NotificationRule],
        channels: dict[NotificationChannelType, NotificationChannel] | None = None,
        *,
        enabled: bool = True,
    ) -> None:
        self._rules = list(rules)
        self._channels = channels or {}
        self._enabled = enabled

    @classmethod
    def default_rules(
        cls,
        *,
        config: NotificationRoutingConfig | None = None,
    ) -> list[NotificationRule]:
        cfg = config or NotificationRoutingConfig()

        return [
            NotificationRule(
                event_types=(EventType.ORDER_FILLED,),
                priority=NotificationPriority.NORMAL,
                channels=(NotificationChannelType.PUSH,),
            ),
            NotificationRule(
                event_types=(EventType.POSITION_CLOSED,),
                priority=NotificationPriority.NORMAL,
                channels=(NotificationChannelType.PUSH, NotificationChannelType.IN_APP),
                condition=_pnl_exceeds(cfg.position_pnl_threshold),
            ),
            NotificationRule(
                event_types=(EventType.RISK_CHECK_FAILED,),
                priority=NotificationPriority.HIGH,
                channels=(NotificationChannelType.PUSH, NotificationChannelType.SMS),
                condition=_reason_is("daily_loss_warning"),
            ),
            NotificationRule(
                event_types=(EventType.RISK_CHECK_FAILED,),
                priority=NotificationPriority.CRITICAL,
                channels=(
                    NotificationChannelType.PUSH,
                    NotificationChannelType.SMS,
                    NotificationChannelType.EMAIL,
                ),
                condition=_reason_is("daily_loss_exceeded"),
            ),
            NotificationRule(
                event_types=(EventType.KILL_SWITCH_ACTIVATED,),
                priority=NotificationPriority.CRITICAL,
                channels=(
                    NotificationChannelType.PUSH,
                    NotificationChannelType.SMS,
                    NotificationChannelType.EMAIL,
                    NotificationChannelType.PHONE,
                ),
            ),
            NotificationRule(
                event_types=(EventType.SYSTEM_ERROR, EventType.DATA_DISCONNECTED),
                priority=NotificationPriority.CRITICAL,
                channels=(NotificationChannelType.PUSH, NotificationChannelType.SMS),
            ),
            NotificationRule(
                event_types=(EventType.DATA_RECONNECTED,),
                priority=NotificationPriority.NORMAL,
                channels=(NotificationChannelType.PUSH,),
            ),
            NotificationRule(
                event_types=(EventType.EOD_REPORT_READY,),
                priority=NotificationPriority.LOW,
                channels=(NotificationChannelType.EMAIL,),
            ),
        ]

    def match_rules(self, event: Event) -> list[NotificationRule]:
        return [rule for rule in self._rules if rule.matches(event)]

    def resolve_channels(self, event: Event) -> list[NotificationChannelType]:
        channels: list[NotificationChannelType] = []
        for rule in self.match_rules(event):
            for channel in rule.channels:
                if channel not in channels:
                    channels.append(channel)
        return channels

    async def dispatch(self, event: Event) -> list[NotificationDispatch]:
        if not self._enabled:
            return []

        dispatches: list[NotificationDispatch] = []
        for rule in self.match_rules(event):
            message = self._format_message(event, rule.priority)
            for channel_type in rule.channels:
                channel = self._channels.get(channel_type)
                if channel is None:
                    continue
                await channel.send(message)
                dispatches.append(NotificationDispatch(channel=channel_type, message=message))
        return dispatches

    async def handle_event(self, event: Event) -> None:
        await self.dispatch(event)

    @staticmethod
    def _format_message(event: Event, priority: NotificationPriority) -> NotificationMessage:
        title = f"{event.event_type.value}"
        symbol = event.symbol or str(event.payload.get("symbol", ""))
        body = f"Event received from {event.source}"
        if symbol:
            body = f"{body} | Symbol: {symbol}"
        return NotificationMessage(
            title=title,
            body=body,
            priority=priority,
            event_type=event.event_type,
            event_id=event.id,
            metadata=dict(event.payload),
        )


def _reason_is(reason: str) -> Callable[[Event], bool]:
    def _predicate(event: Event) -> bool:
        return str(event.payload.get("reason", "")) == reason

    return _predicate


def _pnl_exceeds(threshold: Decimal) -> Callable[[Event], bool]:
    def _predicate(event: Event) -> bool:
        raw = event.payload.get("realized_pnl", event.payload.get("pnl", ""))
        pnl = _dec(raw)
        return abs(pnl) > threshold

    return _predicate


def _dec(value: object) -> Decimal:
    if value is None or value == "":
        return _ZERO
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))
