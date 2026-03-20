"""Unit tests for notification routing rules (Epic 3.5)."""

from __future__ import annotations

from algo_trading.notification.models import NotificationChannel, NotificationPriority
from algo_trading.notification.rules import DEFAULT_RULES, build_rules_index
from algo_trading.shared.models import EventType


def test_order_filled_routes_to_push() -> None:
    index = build_rules_index()
    rule = index[EventType.ORDER_FILLED]
    assert set(rule.channels) == {NotificationChannel.PUSH}


def test_position_closed_routes_to_push() -> None:
    index = build_rules_index()
    rule = index[EventType.POSITION_CLOSED]
    assert set(rule.channels) == {NotificationChannel.PUSH}


def test_risk_check_failed_routes_to_push() -> None:
    index = build_rules_index()
    rule = index[EventType.RISK_CHECK_FAILED]
    assert set(rule.channels) == {NotificationChannel.PUSH}


def test_kill_switch_routes_to_all_channels() -> None:
    index = build_rules_index()
    rule = index[EventType.KILL_SWITCH_ACTIVATED]
    assert set(rule.channels) == {
        NotificationChannel.PUSH,
        NotificationChannel.SMS,
        NotificationChannel.EMAIL,
    }


def test_system_events_routing() -> None:
    index = build_rules_index()

    disconnected = index[EventType.DATA_DISCONNECTED]
    error = index[EventType.SYSTEM_ERROR]
    reconnected = index[EventType.DATA_RECONNECTED]

    assert set(disconnected.channels) == {
        NotificationChannel.PUSH,
        NotificationChannel.SMS,
    }
    assert set(error.channels) == {
        NotificationChannel.PUSH,
        NotificationChannel.SMS,
    }
    assert set(reconnected.channels) == {NotificationChannel.PUSH}


def test_eod_lifecycle_routes_to_email() -> None:
    index = build_rules_index()

    started = index[EventType.SYSTEM_STARTED]
    stopped = index[EventType.SYSTEM_STOPPED]

    assert set(started.channels) == {NotificationChannel.EMAIL}
    assert set(stopped.channels) == {NotificationChannel.EMAIL}


def test_build_rules_index_uses_defaults() -> None:
    index = build_rules_index()
    assert len(index) == len(DEFAULT_RULES)


def test_build_rules_index_custom_rules() -> None:
    from algo_trading.notification.models import NotificationPriority, RoutingRule

    custom = [
        RoutingRule(
            event_type=EventType.ORDER_FILLED,
            priority=NotificationPriority.HIGH,
            channels=[NotificationChannel.SMS],
            title_template="Custom",
            body_template="Custom body",
        ),
    ]
    index = build_rules_index(custom)
    assert len(index) == 1
    assert index[EventType.ORDER_FILLED].priority == NotificationPriority.HIGH


def test_all_default_event_types_have_routing() -> None:
    expected_event_types = [
        EventType.ORDER_FILLED,
        EventType.POSITION_CLOSED,
        EventType.RISK_CHECK_FAILED,
        EventType.KILL_SWITCH_ACTIVATED,
        EventType.DATA_DISCONNECTED,
        EventType.DATA_RECONNECTED,
        EventType.SYSTEM_ERROR,
        EventType.SYSTEM_STARTED,
        EventType.SYSTEM_STOPPED,
    ]
    index = build_rules_index()
    for event_type in expected_event_types:
        assert event_type in index, f"{event_type} missing from routing index"


def test_custom_rules_override_defaults() -> None:
    from algo_trading.notification.models import RoutingRule

    custom_rules = [
        RoutingRule(
            event_type=EventType.ORDER_FILLED,
            priority=NotificationPriority.HIGH,
            channels=[NotificationChannel.SMS],
            title_template="Custom Fill",
            body_template="Custom body",
        ),
    ]
    # Custom rules should override defaults
    custom_index = build_rules_index(custom_rules)
    assert set(custom_index[EventType.ORDER_FILLED].channels) == {NotificationChannel.SMS}

    # Default rules should use PUSH
    default_index = build_rules_index()
    assert set(default_index[EventType.ORDER_FILLED].channels) == {NotificationChannel.PUSH}


def test_routing_rule_has_title_and_body_templates() -> None:
    index = build_rules_index()
    for event_type, rule in index.items():
        assert (
            isinstance(rule.title_template, str) and rule.title_template
        ), f"{event_type} has empty title_template"
        assert (
            isinstance(rule.body_template, str) and rule.body_template
        ), f"{event_type} has empty body_template"


def test_routing_rule_priority_levels_are_set() -> None:
    index = build_rules_index()
    assert index[EventType.KILL_SWITCH_ACTIVATED].priority == NotificationPriority.CRITICAL
    assert index[EventType.ORDER_FILLED].priority in {
        NotificationPriority.NORMAL,
        NotificationPriority.LOW,
    }
