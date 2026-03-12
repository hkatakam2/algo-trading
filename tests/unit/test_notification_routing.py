"""Unit tests for notification routing rules (Epic 3.5)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from algo_trading.notification.router import (
    NotificationChannelType,
    NotificationRouter,
    NotificationRoutingConfig,
)
from algo_trading.shared.models import Event, EventType


def _event(
    event_type: EventType,
    *,
    payload: dict[str, object] | None = None,
) -> Event:
    return Event(
        event_type=event_type,
        source="test",
        timestamp=datetime.now(tz=UTC),
        payload=payload or {},
    )


def test_order_filled_routes_to_push() -> None:
    router = NotificationRouter(NotificationRouter.default_rules())

    channels = router.resolve_channels(_event(EventType.ORDER_FILLED))

    assert set(channels) == {NotificationChannelType.PUSH}


def test_position_closed_requires_threshold() -> None:
    config = NotificationRoutingConfig(position_pnl_threshold=Decimal("100"))
    router = NotificationRouter(NotificationRouter.default_rules(config=config))

    below = _event(EventType.POSITION_CLOSED, payload={"realized_pnl": "50"})
    above = _event(EventType.POSITION_CLOSED, payload={"realized_pnl": "150"})

    assert router.resolve_channels(below) == []
    assert set(router.resolve_channels(above)) == {
        NotificationChannelType.PUSH,
        NotificationChannelType.IN_APP,
    }


def test_daily_loss_warning_routes_to_push_sms() -> None:
    router = NotificationRouter(NotificationRouter.default_rules())

    event = _event(EventType.RISK_CHECK_FAILED, payload={"reason": "daily_loss_warning"})

    assert set(router.resolve_channels(event)) == {
        NotificationChannelType.PUSH,
        NotificationChannelType.SMS,
    }


def test_daily_loss_exceeded_routes_to_push_sms_email() -> None:
    router = NotificationRouter(NotificationRouter.default_rules())

    event = _event(EventType.RISK_CHECK_FAILED, payload={"reason": "daily_loss_exceeded"})

    assert set(router.resolve_channels(event)) == {
        NotificationChannelType.PUSH,
        NotificationChannelType.SMS,
        NotificationChannelType.EMAIL,
    }


def test_kill_switch_routes_to_all_critical_channels() -> None:
    router = NotificationRouter(NotificationRouter.default_rules())

    event = _event(EventType.KILL_SWITCH_ACTIVATED)

    assert set(router.resolve_channels(event)) == {
        NotificationChannelType.PUSH,
        NotificationChannelType.SMS,
        NotificationChannelType.EMAIL,
        NotificationChannelType.PHONE,
    }


def test_system_events_routing() -> None:
    router = NotificationRouter(NotificationRouter.default_rules())

    disconnected = _event(EventType.DATA_DISCONNECTED)
    error = _event(EventType.SYSTEM_ERROR)
    reconnected = _event(EventType.DATA_RECONNECTED)

    assert set(router.resolve_channels(disconnected)) == {
        NotificationChannelType.PUSH,
        NotificationChannelType.SMS,
    }
    assert set(router.resolve_channels(error)) == {
        NotificationChannelType.PUSH,
        NotificationChannelType.SMS,
    }
    assert set(router.resolve_channels(reconnected)) == {NotificationChannelType.PUSH}


def test_eod_report_routes_to_email() -> None:
    router = NotificationRouter(NotificationRouter.default_rules())

    event = _event(EventType.EOD_REPORT_READY)

    assert set(router.resolve_channels(event)) == {NotificationChannelType.EMAIL}
