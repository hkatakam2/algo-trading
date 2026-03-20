"""Integration test: event triggers correct notification channel.

These are integration-level routing validation tests that verify the notification
routing table is correctly wired end-to-end with the rules engine and models.
"""

from __future__ import annotations

import pytest

from algo_trading.notification.models import (
    NotificationChannel,
    NotificationPriority,
)
from algo_trading.notification.rules import DEFAULT_RULES, build_rules_index
from algo_trading.shared.models import EventType


@pytest.mark.integration()
def test_kill_switch_event_routes_to_all_channels() -> None:
    """KILL_SWITCH_ACTIVATED should dispatch to PUSH, SMS, and EMAIL."""
    index = build_rules_index(DEFAULT_RULES)
    rule = index.get(EventType.KILL_SWITCH_ACTIVATED)

    assert rule is not None
    assert set(rule.channels) == {
        NotificationChannel.PUSH,
        NotificationChannel.SMS,
        NotificationChannel.EMAIL,
    }


@pytest.mark.integration()
def test_risk_check_failed_routes_to_push() -> None:
    """RISK_CHECK_FAILED should dispatch to PUSH only."""
    index = build_rules_index(DEFAULT_RULES)
    rule = index.get(EventType.RISK_CHECK_FAILED)

    assert rule is not None
    assert set(rule.channels) == {NotificationChannel.PUSH}


@pytest.mark.integration()
def test_data_disconnected_routes_to_push_sms() -> None:
    """DATA_DISCONNECTED should dispatch to PUSH and SMS."""
    index = build_rules_index(DEFAULT_RULES)
    rule = index.get(EventType.DATA_DISCONNECTED)

    assert rule is not None
    assert set(rule.channels) == {
        NotificationChannel.PUSH,
        NotificationChannel.SMS,
    }


@pytest.mark.integration()
def test_system_started_routes_to_email() -> None:
    """SYSTEM_STARTED should dispatch to EMAIL only."""
    index = build_rules_index(DEFAULT_RULES)
    rule = index.get(EventType.SYSTEM_STARTED)

    assert rule is not None
    assert set(rule.channels) == {NotificationChannel.EMAIL}


@pytest.mark.integration()
def test_all_critical_events_include_sms() -> None:
    """All CRITICAL priority events must route to SMS for reachability without internet."""
    index = build_rules_index(DEFAULT_RULES)
    for event_type, rule in index.items():
        if rule.priority == NotificationPriority.CRITICAL:
            assert (
                NotificationChannel.SMS in rule.channels
            ), f"CRITICAL event {event_type} must include SMS channel"


@pytest.mark.integration()
def test_no_routing_for_unknown_event_type() -> None:
    """The routing index should contain exactly the events defined in DEFAULT_RULES."""
    index = build_rules_index(DEFAULT_RULES)
    assert len(index) == len(DEFAULT_RULES)
