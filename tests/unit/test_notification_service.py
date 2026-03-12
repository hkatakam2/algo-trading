"""Unit tests for the notification service (Epic 3.1)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from algo_trading.notification.models import (
    DeliveryResult,
    Notification,
    NotificationChannel,
    NotificationPriority,
    RoutingRule,
)
from algo_trading.notification.rate_limiter import NotificationRateLimiter
from algo_trading.notification.router import NotificationRouter
from algo_trading.notification.rules import build_rules_index
from algo_trading.shared.models import Event, EventType

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_event(
    event_type: EventType = EventType.ORDER_FILLED,
    symbol: str = "AAPL",
    payload: dict | None = None,
) -> Event:
    return Event(
        event_type=event_type,
        source="test",
        symbol=symbol,
        payload=payload
        or {
            "symbol": "AAPL",
            "filled_qty": "10",
            "avg_fill_price": "150.25",
        },
    )


class FakeSender:
    """In-memory sender for testing."""

    def __init__(self, channel: NotificationChannel, *, fail: bool = False) -> None:
        self.channel = channel
        self.sent: list[Notification] = []
        self._fail = fail

    def is_configured(self) -> bool:
        return True

    async def send(self, notification: Notification) -> DeliveryResult:
        self.sent.append(notification)
        return DeliveryResult(
            notification_id=notification.id,
            channel=self.channel,
            success=not self._fail,
            error="Simulated failure" if self._fail else None,
        )


class FakeEventBus:
    """Minimal event bus for testing the router's subscription logic."""

    def __init__(self) -> None:
        self.subscriptions: list[tuple[str, object, str | None]] = []

    async def subscribe(self, stream: str, handler: object, group: str | None = None) -> None:
        self.subscriptions.append((stream, handler, group))


# ---------------------------------------------------------------------------
# Priority levels
# ---------------------------------------------------------------------------


class TestNotificationPriority:
    def test_all_levels_exist(self) -> None:
        assert NotificationPriority.LOW == "LOW"
        assert NotificationPriority.NORMAL == "NORMAL"
        assert NotificationPriority.HIGH == "HIGH"
        assert NotificationPriority.CRITICAL == "CRITICAL"

    def test_priority_count(self) -> None:
        assert len(NotificationPriority) == 4


# ---------------------------------------------------------------------------
# Routing rules
# ---------------------------------------------------------------------------


class TestRoutingRules:
    def test_default_rules_cover_key_events(self) -> None:
        index = build_rules_index()
        assert EventType.ORDER_FILLED in index
        assert EventType.KILL_SWITCH_ACTIVATED in index
        assert EventType.SYSTEM_ERROR in index
        assert EventType.DATA_DISCONNECTED in index

    def test_kill_switch_is_critical_all_channels(self) -> None:
        index = build_rules_index()
        rule = index[EventType.KILL_SWITCH_ACTIVATED]
        assert rule.priority == NotificationPriority.CRITICAL
        assert NotificationChannel.PUSH in rule.channels
        assert NotificationChannel.SMS in rule.channels
        assert NotificationChannel.EMAIL in rule.channels

    def test_fill_is_normal_push_only(self) -> None:
        index = build_rules_index()
        rule = index[EventType.ORDER_FILLED]
        assert rule.priority == NotificationPriority.NORMAL
        assert rule.channels == [NotificationChannel.PUSH]

    def test_system_error_is_critical(self) -> None:
        index = build_rules_index()
        rule = index[EventType.SYSTEM_ERROR]
        assert rule.priority == NotificationPriority.CRITICAL

    def test_data_disconnected_is_high(self) -> None:
        index = build_rules_index()
        rule = index[EventType.DATA_DISCONNECTED]
        assert rule.priority == NotificationPriority.HIGH

    def test_system_started_is_email_only(self) -> None:
        index = build_rules_index()
        rule = index[EventType.SYSTEM_STARTED]
        assert rule.priority == NotificationPriority.LOW
        assert rule.channels == [NotificationChannel.EMAIL]

    def test_custom_rules_override_defaults(self) -> None:
        custom = [
            RoutingRule(
                event_type=EventType.ORDER_FILLED,
                priority=NotificationPriority.HIGH,
                channels=[NotificationChannel.SMS],
                title_template="Custom Fill",
                body_template="custom",
            )
        ]
        index = build_rules_index(custom)
        assert index[EventType.ORDER_FILLED].priority == NotificationPriority.HIGH
        # Default rules should not be present
        assert EventType.KILL_SWITCH_ACTIVATED not in index


# ---------------------------------------------------------------------------
# Rate limiter
# ---------------------------------------------------------------------------


class TestNotificationRateLimiter:
    def test_critical_always_immediate(self) -> None:
        limiter = NotificationRateLimiter(max_per_minute=1)
        n = Notification(
            title="test",
            body="test",
            priority=NotificationPriority.CRITICAL,
            channels=[NotificationChannel.PUSH],
            event_type="test",
        )
        # Even after many calls, critical is always immediate
        for _ in range(20):
            assert limiter.should_send_immediately(n) is True

    def test_high_always_immediate(self) -> None:
        limiter = NotificationRateLimiter(max_per_minute=1)
        n = Notification(
            title="test",
            body="test",
            priority=NotificationPriority.HIGH,
            channels=[NotificationChannel.PUSH],
            event_type="test",
        )
        for _ in range(5):
            assert limiter.should_send_immediately(n) is True

    def test_normal_rate_limited_after_threshold(self) -> None:
        limiter = NotificationRateLimiter(max_per_minute=3)
        n = Notification(
            title="test",
            body="test",
            priority=NotificationPriority.NORMAL,
            channels=[NotificationChannel.PUSH],
            event_type="OrderFilled",
        )
        # First 3 should pass
        assert limiter.should_send_immediately(n) is True
        assert limiter.should_send_immediately(n) is True
        assert limiter.should_send_immediately(n) is True
        # 4th should be rate-limited
        assert limiter.should_send_immediately(n) is False

    def test_low_rate_limited_after_threshold(self) -> None:
        limiter = NotificationRateLimiter(max_per_minute=2)
        n = Notification(
            title="test",
            body="test",
            priority=NotificationPriority.LOW,
            channels=[NotificationChannel.PUSH],
            event_type="test",
        )
        assert limiter.should_send_immediately(n) is True
        assert limiter.should_send_immediately(n) is True
        assert limiter.should_send_immediately(n) is False

    def test_different_event_types_independent(self) -> None:
        limiter = NotificationRateLimiter(max_per_minute=1)
        n1 = Notification(
            title="test",
            body="test",
            priority=NotificationPriority.NORMAL,
            channels=[NotificationChannel.PUSH],
            event_type="type_a",
        )
        n2 = Notification(
            title="test",
            body="test",
            priority=NotificationPriority.NORMAL,
            channels=[NotificationChannel.PUSH],
            event_type="type_b",
        )
        assert limiter.should_send_immediately(n1) is True
        assert limiter.should_send_immediately(n1) is False
        # Different event type starts fresh
        assert limiter.should_send_immediately(n2) is True

    def test_buffer_and_flush(self) -> None:
        limiter = NotificationRateLimiter()
        n = Notification(
            title="test",
            body="test",
            priority=NotificationPriority.NORMAL,
            channels=[NotificationChannel.PUSH],
            event_type="OrderFilled",
        )
        limiter.buffer(n)
        limiter.buffer(n)

        flushed = limiter.flush("OrderFilled")
        assert len(flushed) == 2
        # Buffer should be empty after flush
        assert limiter.flush("OrderFilled") == []

    def test_flush_all(self) -> None:
        limiter = NotificationRateLimiter()
        for et in ["type_a", "type_b"]:
            n = Notification(
                title="test",
                body="test",
                priority=NotificationPriority.NORMAL,
                channels=[NotificationChannel.PUSH],
                event_type=et,
            )
            limiter.buffer(n)

        all_flushed = limiter.flush_all()
        assert "type_a" in all_flushed
        assert "type_b" in all_flushed
        assert limiter.flush_all() == {}


# ---------------------------------------------------------------------------
# Notification router
# ---------------------------------------------------------------------------


class TestNotificationRouter:
    @pytest.fixture()
    def push_sender(self) -> FakeSender:
        return FakeSender(NotificationChannel.PUSH)

    @pytest.fixture()
    def email_sender(self) -> FakeSender:
        return FakeSender(NotificationChannel.EMAIL)

    @pytest.fixture()
    def sms_sender(self) -> FakeSender:
        return FakeSender(NotificationChannel.SMS)

    @pytest.fixture()
    def config(self) -> object:
        from algo_trading.config.models import NotificationsConfig

        return NotificationsConfig(enabled=True)

    @pytest.fixture()
    def router(
        self,
        config: object,
        push_sender: FakeSender,
        email_sender: FakeSender,
        sms_sender: FakeSender,
    ) -> NotificationRouter:
        bus = FakeEventBus()
        return NotificationRouter(
            config=config,  # type: ignore[arg-type]
            event_bus=bus,  # type: ignore[arg-type]
            senders={
                NotificationChannel.PUSH: push_sender,  # type: ignore[dict-item]
                NotificationChannel.EMAIL: email_sender,  # type: ignore[dict-item]
                NotificationChannel.SMS: sms_sender,  # type: ignore[dict-item]
            },
        )

    @pytest.mark.asyncio()
    async def test_handle_fill_event_dispatches_push(
        self, router: NotificationRouter, push_sender: FakeSender
    ) -> None:
        event = _make_event(EventType.ORDER_FILLED)
        await router._handle_event(event)
        assert len(push_sender.sent) == 1
        assert push_sender.sent[0].priority == NotificationPriority.NORMAL

    @pytest.mark.asyncio()
    async def test_handle_kill_switch_dispatches_all_channels(
        self,
        router: NotificationRouter,
        push_sender: FakeSender,
        email_sender: FakeSender,
        sms_sender: FakeSender,
    ) -> None:
        event = _make_event(
            EventType.KILL_SWITCH_ACTIVATED,
            payload={"reason": "daily loss limit hit"},
        )
        await router._handle_event(event)
        assert len(push_sender.sent) == 1
        assert len(email_sender.sent) == 1
        assert len(sms_sender.sent) == 1
        assert push_sender.sent[0].priority == NotificationPriority.CRITICAL

    @pytest.mark.asyncio()
    async def test_unmatched_event_type_ignored(
        self, router: NotificationRouter, push_sender: FakeSender
    ) -> None:
        event = _make_event(EventType.BAR_ARRIVED, payload={"bar": "data"})
        await router._handle_event(event)
        assert len(push_sender.sent) == 0

    @pytest.mark.asyncio()
    async def test_template_formatting(
        self, router: NotificationRouter, push_sender: FakeSender
    ) -> None:
        event = _make_event(
            EventType.ORDER_FILLED,
            symbol="AAPL",
            payload={"symbol": "AAPL", "filled_qty": "50", "avg_fill_price": "175.00"},
        )
        await router._handle_event(event)
        assert len(push_sender.sent) == 1
        n = push_sender.sent[0]
        assert n.title == "Order Filled"
        assert "50" in n.body
        assert "175.00" in n.body

    @pytest.mark.asyncio()
    async def test_missing_template_vars_fallback(
        self, router: NotificationRouter, push_sender: FakeSender
    ) -> None:
        # Event with payload that doesn't match the template vars
        event = _make_event(
            EventType.ORDER_FILLED,
            payload={"unexpected_key": "value"},
        )
        await router._handle_event(event)
        assert len(push_sender.sent) == 1
        # Should not crash, uses fallback

    @pytest.mark.asyncio()
    async def test_rate_limiting_batches_fills(
        self, router: NotificationRouter, push_sender: FakeSender
    ) -> None:
        # Set a low threshold to trigger batching
        router._rate_limiter = NotificationRateLimiter(max_per_minute=2)

        for i in range(5):
            event = _make_event(
                EventType.ORDER_FILLED,
                payload={"symbol": "AAPL", "filled_qty": str(i), "avg_fill_price": "100"},
            )
            await router._handle_event(event)

        # Only first 2 should be sent immediately
        assert len(push_sender.sent) == 2

    @pytest.mark.asyncio()
    async def test_critical_never_rate_limited(
        self,
        router: NotificationRouter,
        push_sender: FakeSender,
        sms_sender: FakeSender,
        email_sender: FakeSender,
    ) -> None:
        router._rate_limiter = NotificationRateLimiter(max_per_minute=1)

        for _ in range(5):
            event = _make_event(
                EventType.KILL_SWITCH_ACTIVATED,
                payload={"reason": "test"},
            )
            await router._handle_event(event)

        # All 5 should be sent (critical = never batched)
        assert len(push_sender.sent) == 5

    @pytest.mark.asyncio()
    async def test_delivery_failure_recorded(self) -> None:
        from algo_trading.config.models import NotificationsConfig

        failing_sender = FakeSender(NotificationChannel.PUSH, fail=True)
        bus = FakeEventBus()
        router = NotificationRouter(
            config=NotificationsConfig(enabled=True),
            event_bus=bus,  # type: ignore[arg-type]
            senders={NotificationChannel.PUSH: failing_sender},  # type: ignore[dict-item]
        )

        event = _make_event(EventType.ORDER_FILLED)
        await router._handle_event(event)

        assert len(router.delivery_results) == 1
        assert router.delivery_results[0].success is False
        assert "Simulated failure" in router.delivery_results[0].error  # type: ignore[operator]

    @pytest.mark.asyncio()
    async def test_no_sender_for_channel_warns(self, push_sender: FakeSender) -> None:
        from algo_trading.config.models import NotificationsConfig

        bus = FakeEventBus()
        # Only push sender configured, but kill switch needs all 3
        router = NotificationRouter(
            config=NotificationsConfig(enabled=True),
            event_bus=bus,  # type: ignore[arg-type]
            senders={NotificationChannel.PUSH: push_sender},  # type: ignore[dict-item]
        )

        event = _make_event(
            EventType.KILL_SWITCH_ACTIVATED,
            payload={"reason": "test"},
        )
        await router._handle_event(event)

        # Push should succeed, SMS and EMAIL should fail (no sender)
        assert len(push_sender.sent) == 1
        results = router.delivery_results
        assert len(results) == 3
        successes = [r for r in results if r.success]
        failures = [r for r in results if not r.success]
        assert len(successes) == 1
        assert len(failures) == 2


# ---------------------------------------------------------------------------
# Notification model
# ---------------------------------------------------------------------------


class TestNotificationModel:
    def test_notification_creation(self) -> None:
        n = Notification(
            title="Test",
            body="Test body",
            priority=NotificationPriority.NORMAL,
            channels=[NotificationChannel.PUSH],
            event_type="OrderFilled",
        )
        assert n.title == "Test"
        assert n.id  # UUID auto-generated
        assert n.timestamp.tzinfo is not None

    def test_notification_frozen(self) -> None:
        n = Notification(
            title="Test",
            body="Test body",
            priority=NotificationPriority.NORMAL,
            channels=[NotificationChannel.PUSH],
            event_type="OrderFilled",
        )
        with pytest.raises(ValidationError):
            n.title = "Modified"  # type: ignore[misc]

    def test_delivery_result(self) -> None:
        r = DeliveryResult(
            notification_id="abc",
            channel=NotificationChannel.PUSH,
            success=True,
        )
        assert r.success is True
        assert r.error is None

    def test_routing_rule(self) -> None:
        rule = RoutingRule(
            event_type="OrderFilled",
            priority=NotificationPriority.NORMAL,
            channels=[NotificationChannel.PUSH],
            title_template="Filled",
            body_template="{symbol} filled",
        )
        assert rule.event_type == "OrderFilled"


# ---------------------------------------------------------------------------
# Channel senders (unit-level, no external deps)
# ---------------------------------------------------------------------------


class TestChannelSenders:
    def test_fcm_not_configured_without_env(self) -> None:
        from algo_trading.notification.channels import FCMSender

        sender = FCMSender(credentials_env="NONEXISTENT_FCM_VAR")
        assert sender.is_configured() is False

    def test_sendgrid_not_configured_without_env(self) -> None:
        from algo_trading.notification.channels import SendGridSender

        sender = SendGridSender(
            api_key_env="NONEXISTENT_SG_VAR",
            from_address="a@b.com",
            to_address="c@d.com",
        )
        assert sender.is_configured() is False

    def test_sendgrid_not_configured_without_addresses(self) -> None:
        from algo_trading.notification.channels import SendGridSender

        sender = SendGridSender(api_key_env="NONEXISTENT_SG_VAR")
        assert sender.is_configured() is False

    def test_twilio_not_configured_without_env(self) -> None:
        from algo_trading.notification.channels import TwilioSender

        sender = TwilioSender(
            account_sid_env="NONEXISTENT_TW_SID",
            auth_token_env="NONEXISTENT_TW_TOKEN",  # noqa: S106
            from_number="+1234567890",
            to_number="+0987654321",
        )
        assert sender.is_configured() is False

    @pytest.mark.asyncio()
    async def test_fcm_send_returns_failure_when_unconfigured(self) -> None:
        from algo_trading.notification.channels import FCMSender

        sender = FCMSender(credentials_env="NONEXISTENT_FCM_VAR")
        n = Notification(
            title="test",
            body="test",
            priority=NotificationPriority.NORMAL,
            channels=[NotificationChannel.PUSH],
            event_type="test",
        )
        result = await sender.send(n)
        assert result.success is False
        assert "not configured" in result.error  # type: ignore[operator]

    @pytest.mark.asyncio()
    async def test_sendgrid_send_returns_failure_when_unconfigured(self) -> None:
        from algo_trading.notification.channels import SendGridSender

        sender = SendGridSender(api_key_env="NONEXISTENT_SG_VAR")
        n = Notification(
            title="test",
            body="test",
            priority=NotificationPriority.NORMAL,
            channels=[NotificationChannel.EMAIL],
            event_type="test",
        )
        result = await sender.send(n)
        assert result.success is False

    @pytest.mark.asyncio()
    async def test_twilio_send_returns_failure_when_unconfigured(self) -> None:
        from algo_trading.notification.channels import TwilioSender

        sender = TwilioSender(
            account_sid_env="NONEXISTENT_TW_SID",
            auth_token_env="NONEXISTENT_TW_TOKEN",  # noqa: S106
        )
        n = Notification(
            title="test",
            body="test",
            priority=NotificationPriority.NORMAL,
            channels=[NotificationChannel.SMS],
            event_type="test",
        )
        result = await sender.send(n)
        assert result.success is False
