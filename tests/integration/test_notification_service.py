"""Integration test: event triggers correct notification channel."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from algo_trading.event_bus.in_process import InProcessEventBus
from algo_trading.notification.router import (
    NotificationChannelType,
    NotificationMessage,
    NotificationRouter,
)
from algo_trading.notification.service import NotificationService
from algo_trading.shared.models import Event, EventType


class RecordingChannel:
    """Capture notifications for assertions."""

    def __init__(self, name: NotificationChannelType) -> None:
        self.name = name
        self.messages: list[NotificationMessage] = []

    async def send(self, message: NotificationMessage) -> None:
        self.messages.append(message)


@pytest.mark.asyncio()
@pytest.mark.integration()
async def test_event_triggers_expected_channels() -> None:
    bus = InProcessEventBus()
    await bus.start()

    push = RecordingChannel(NotificationChannelType.PUSH)
    sms = RecordingChannel(NotificationChannelType.SMS)
    email = RecordingChannel(NotificationChannelType.EMAIL)

    router = NotificationRouter(
        NotificationRouter.default_rules(),
        channels={
            NotificationChannelType.PUSH: push,
            NotificationChannelType.SMS: sms,
            NotificationChannelType.EMAIL: email,
        },
    )
    service = NotificationService(bus, router, streams=["risk"])
    await service.start()

    event = Event(
        event_type=EventType.RISK_CHECK_FAILED,
        source="risk_manager",
        timestamp=datetime.now(tz=UTC),
        payload={"reason": "daily_loss_exceeded"},
    )

    await bus.publish("risk", event)

    assert len(push.messages) == 1
    assert len(sms.messages) == 1
    assert len(email.messages) == 1
