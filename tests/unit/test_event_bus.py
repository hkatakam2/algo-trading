"""Unit tests for the EventBus abstraction and Redis Streams implementation.

These tests use mocked Redis to verify behavior without requiring
a running Redis instance.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError

from algo_trading.config.models import RedisConfig
from algo_trading.event_bus.base import EventBus, Subscription
from algo_trading.event_bus.redis_streams import RedisStreamsEventBus
from algo_trading.shared.models import Event, EventType

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def redis_config() -> RedisConfig:
    return RedisConfig(
        host_env="REDIS_HOST",
        port=6379,
        db=0,
        max_stream_length=10000,
        consumer_group="test-group",
    )


@pytest.fixture()
def fallback_dir(tmp_path: Path) -> Path:
    return tmp_path / "fallback"


@pytest.fixture()
def mock_redis() -> AsyncMock:
    """Create a mock Redis client."""
    mock = AsyncMock()
    mock.ping = AsyncMock(return_value=True)
    mock.xadd = AsyncMock(return_value=b"1234567890-0")
    mock.xack = AsyncMock(return_value=1)
    mock.xreadgroup = AsyncMock(return_value=[])
    mock.xread = AsyncMock(return_value=[])
    mock.xgroup_create = AsyncMock(return_value=True)
    mock.xpending = AsyncMock(return_value={"pending": 0})
    mock.close = AsyncMock()
    return mock


@pytest.fixture()
def event_bus(
    redis_config: RedisConfig, fallback_dir: Path, mock_redis: AsyncMock
) -> RedisStreamsEventBus:
    """Create an EventBus with a mocked Redis connection."""
    bus = RedisStreamsEventBus(redis_config, fallback_dir=fallback_dir)
    bus._redis = mock_redis
    bus._connected = True
    return bus


@pytest.fixture()
def sample_event() -> Event:
    return Event(
        id="evt-001",
        event_type=EventType.BAR_ARRIVED,
        source="market_data",
        symbol="AAPL",
        payload={"price": "150.25", "volume": 1000},
    )


# ---------------------------------------------------------------------------
# EventBus interface tests
# ---------------------------------------------------------------------------


class TestEventBusInterface:
    """Verify the abstract interface contract."""

    def test_subscription_dataclass(self) -> None:
        handler = AsyncMock()
        sub = Subscription(
            stream="market_data",
            handler=handler,
            group="trading-engine",
            consumer="consumer-1",
        )
        assert sub.stream == "market_data"
        assert sub.group == "trading-engine"
        assert sub.consumer == "consumer-1"

    def test_subscription_defaults(self) -> None:
        handler = AsyncMock()
        sub = Subscription(stream="signals", handler=handler)
        assert sub.group is None
        assert sub.consumer is None

    def test_redis_event_bus_is_event_bus(self, event_bus: RedisStreamsEventBus) -> None:
        assert isinstance(event_bus, EventBus)


# ---------------------------------------------------------------------------
# Serialization tests
# ---------------------------------------------------------------------------


class TestSerialization:
    """Verify event serialization/deserialization round-trip."""

    def test_serialize_event(self, sample_event: Event) -> None:
        fields = RedisStreamsEventBus._serialize_event(sample_event)
        assert fields["id"] == "evt-001"
        assert fields["event_type"] == "BarArrived"
        assert fields["source"] == "market_data"
        assert fields["symbol"] == "AAPL"
        payload = json.loads(fields["payload"])
        assert payload["price"] == "150.25"
        assert payload["volume"] == 1000

    def test_serialize_empty_optional_fields(self) -> None:
        event = Event(
            event_type=EventType.SYSTEM_STARTED,
            source="system",
        )
        fields = RedisStreamsEventBus._serialize_event(event)
        assert fields["strategy_id"] == ""
        assert fields["symbol"] == ""

    def test_deserialize_event(self, sample_event: Event) -> None:
        fields = RedisStreamsEventBus._serialize_event(sample_event)
        restored = RedisStreamsEventBus._deserialize_event(fields)
        assert restored.id == sample_event.id
        assert restored.event_type == sample_event.event_type
        assert restored.source == sample_event.source
        assert restored.symbol == sample_event.symbol
        assert restored.correlation_id == sample_event.correlation_id

    def test_round_trip_preserves_payload(self, sample_event: Event) -> None:
        fields = RedisStreamsEventBus._serialize_event(sample_event)
        restored = RedisStreamsEventBus._deserialize_event(fields)
        assert restored.payload["price"] == "150.25"
        assert restored.payload["volume"] == 1000

    def test_deserialize_empty_optionals(self) -> None:
        fields = {
            "id": "evt-002",
            "event_type": "SystemStarted",
            "timestamp": datetime.now(tz=UTC).isoformat(),
            "source": "system",
            "correlation_id": "corr-001",
            "payload": "{}",
            "strategy_id": "",
            "symbol": "",
        }
        event = RedisStreamsEventBus._deserialize_event(fields)
        assert event.strategy_id is None
        assert event.symbol is None


# ---------------------------------------------------------------------------
# Publish tests
# ---------------------------------------------------------------------------


class TestPublish:
    """Verify publish behavior including fallback."""

    @pytest.mark.asyncio()
    async def test_publish_calls_xadd(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
        sample_event: Event,
    ) -> None:
        msg_id = await event_bus.publish("market_data", sample_event)
        assert msg_id == "1234567890-0"
        mock_redis.xadd.assert_awaited_once()

        call_args = mock_redis.xadd.call_args
        assert call_args[0][0] == "market_data"
        fields = call_args[0][1]
        assert fields["event_type"] == "BarArrived"

    @pytest.mark.asyncio()
    async def test_publish_uses_maxlen(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
        sample_event: Event,
    ) -> None:
        await event_bus.publish("market_data", sample_event)
        call_kwargs = mock_redis.xadd.call_args
        assert call_kwargs[1]["maxlen"] == 10000
        assert call_kwargs[1]["approximate"] is True

    @pytest.mark.asyncio()
    async def test_publish_fallback_on_connection_error(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
        sample_event: Event,
        fallback_dir: Path,
    ) -> None:
        mock_redis.xadd.side_effect = RedisConnectionError("Connection refused")
        msg_id = await event_bus.publish("market_data", sample_event)
        assert msg_id.startswith("fallback-")
        assert not event_bus.connected

        # Verify fallback file was written
        fallback_file = fallback_dir / "event_bus_fallback.jsonl"
        assert fallback_file.exists()
        line = fallback_file.read_text().strip()
        record = json.loads(line)
        assert record["stream"] == "market_data"
        assert record["event_type"] == "BarArrived"
        assert record["id"] == "evt-001"

    @pytest.mark.asyncio()
    async def test_publish_fallback_contains_all_fields(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
        sample_event: Event,
        fallback_dir: Path,
    ) -> None:
        mock_redis.xadd.side_effect = RedisConnectionError("down")
        await event_bus.publish("market_data", sample_event)

        fallback_file = fallback_dir / "event_bus_fallback.jsonl"
        record = json.loads(fallback_file.read_text().strip())
        assert "fallback_timestamp" in record
        assert record["source"] == "market_data"
        assert record["symbol"] == "AAPL"


# ---------------------------------------------------------------------------
# Subscribe tests
# ---------------------------------------------------------------------------


class TestSubscribe:
    """Verify subscribe and consumer group management."""

    @pytest.mark.asyncio()
    async def test_subscribe_registers_handler(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        handler = AsyncMock()
        sub = await event_bus.subscribe("market_data", handler, group="test-group")
        assert sub.stream == "market_data"
        assert sub.group == "test-group"
        assert sub.consumer is not None
        assert len(event_bus.subscriptions) == 1

    @pytest.mark.asyncio()
    async def test_subscribe_creates_consumer_group(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        handler = AsyncMock()
        await event_bus.subscribe("market_data", handler, group="my-group")
        mock_redis.xgroup_create.assert_awaited_once_with(
            "market_data",
            "my-group",
            id="0",
            mkstream=True,
        )

    @pytest.mark.asyncio()
    async def test_subscribe_handles_existing_group(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        """BUSYGROUP error (group exists) should be silently ignored."""
        mock_redis.xgroup_create.side_effect = ResponseError(
            "BUSYGROUP Consumer Group name already exists"
        )
        handler = AsyncMock()
        sub = await event_bus.subscribe("market_data", handler, group="existing-group")
        assert sub.group == "existing-group"

    @pytest.mark.asyncio()
    async def test_subscribe_without_group(
        self,
        event_bus: RedisStreamsEventBus,
    ) -> None:
        handler = AsyncMock()
        sub = await event_bus.subscribe("market_data", handler)
        assert sub.group is None
        assert sub.consumer is None

    @pytest.mark.asyncio()
    async def test_subscribe_auto_generates_consumer_name(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        handler = AsyncMock()
        sub = await event_bus.subscribe("market_data", handler, group="g1")
        assert sub.consumer is not None
        assert sub.consumer.startswith("consumer-")

    @pytest.mark.asyncio()
    async def test_subscribe_uses_provided_consumer_name(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        handler = AsyncMock()
        sub = await event_bus.subscribe("market_data", handler, group="g1", consumer="worker-1")
        assert sub.consumer == "worker-1"


# ---------------------------------------------------------------------------
# Acknowledge tests
# ---------------------------------------------------------------------------


class TestAcknowledge:
    """Verify message acknowledgment."""

    @pytest.mark.asyncio()
    async def test_acknowledge_calls_xack(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        await event_bus.acknowledge("market_data", "my-group", "1234567890-0")
        mock_redis.xack.assert_awaited_once_with("market_data", "my-group", "1234567890-0")

    @pytest.mark.asyncio()
    async def test_acknowledge_handles_connection_error(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        """Ack failure should log warning, not raise."""
        mock_redis.xack.side_effect = RedisConnectionError("down")
        # Should not raise
        await event_bus.acknowledge("market_data", "my-group", "1234567890-0")
        assert not event_bus.connected


# ---------------------------------------------------------------------------
# Consumer group management tests
# ---------------------------------------------------------------------------


class TestConsumerGroupManagement:
    """Verify consumer group creation and idempotency."""

    @pytest.mark.asyncio()
    async def test_group_created_with_mkstream(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        await event_bus._ensure_consumer_group("stream1", "group1")
        mock_redis.xgroup_create.assert_awaited_once_with(
            "stream1", "group1", id="0", mkstream=True
        )

    @pytest.mark.asyncio()
    async def test_group_creation_idempotent(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        """Second call for same stream/group should not hit Redis."""
        await event_bus._ensure_consumer_group("stream1", "group1")
        await event_bus._ensure_consumer_group("stream1", "group1")
        assert mock_redis.xgroup_create.await_count == 1

    @pytest.mark.asyncio()
    async def test_different_groups_both_created(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        await event_bus._ensure_consumer_group("stream1", "group1")
        await event_bus._ensure_consumer_group("stream1", "group2")
        assert mock_redis.xgroup_create.await_count == 2

    @pytest.mark.asyncio()
    async def test_busygroup_error_is_idempotent(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        mock_redis.xgroup_create.side_effect = ResponseError(
            "BUSYGROUP Consumer Group name already exists"
        )
        # Should not raise
        await event_bus._ensure_consumer_group("stream1", "group1")
        # Should be tracked as created
        assert ("stream1", "group1") in event_bus._created_groups


# ---------------------------------------------------------------------------
# Lifecycle tests
# ---------------------------------------------------------------------------


class TestLifecycle:
    """Verify start/stop behavior."""

    @pytest.mark.asyncio()
    async def test_start_sets_running(
        self,
        event_bus: RedisStreamsEventBus,
    ) -> None:
        await event_bus.start()
        assert event_bus.is_running
        await event_bus.stop()

    @pytest.mark.asyncio()
    async def test_stop_clears_state(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        await event_bus.start()
        await event_bus.stop()
        assert not event_bus.is_running
        assert not event_bus.connected
        mock_redis.close.assert_awaited_once()

    @pytest.mark.asyncio()
    async def test_double_start_is_noop(
        self,
        event_bus: RedisStreamsEventBus,
    ) -> None:
        await event_bus.start()
        await event_bus.start()  # should not fail
        assert event_bus.is_running
        await event_bus.stop()

    @pytest.mark.asyncio()
    async def test_stop_without_start_is_noop(
        self,
        event_bus: RedisStreamsEventBus,
    ) -> None:
        await event_bus.stop()  # should not fail
        assert not event_bus.is_running

    @pytest.mark.asyncio()
    async def test_stop_cancels_consume_tasks(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
    ) -> None:
        handler = AsyncMock()
        await event_bus.subscribe("stream1", handler, group="g1")
        await event_bus.start()
        assert len(event_bus._consume_tasks) > 0
        await event_bus.stop()
        assert len(event_bus._consume_tasks) == 0


# ---------------------------------------------------------------------------
# Dispatch tests
# ---------------------------------------------------------------------------


class TestDispatch:
    """Verify event dispatch to handlers."""

    @pytest.mark.asyncio()
    async def test_dispatch_calls_handler(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
        sample_event: Event,
    ) -> None:
        handler = AsyncMock()
        fields = RedisStreamsEventBus._serialize_event(sample_event)
        sub = Subscription(stream="market_data", handler=handler, group="g1", consumer="c1")

        await event_bus._dispatch(sub, "1234567890-0", fields)
        handler.assert_awaited_once()
        dispatched_event = handler.call_args[0][0]
        assert dispatched_event.id == sample_event.id
        assert dispatched_event.event_type == sample_event.event_type

    @pytest.mark.asyncio()
    async def test_dispatch_auto_acks_on_success(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
        sample_event: Event,
    ) -> None:
        handler = AsyncMock()
        fields = RedisStreamsEventBus._serialize_event(sample_event)
        sub = Subscription(stream="market_data", handler=handler, group="g1", consumer="c1")

        await event_bus._dispatch(sub, "1234567890-0", fields)
        mock_redis.xack.assert_awaited_once_with("market_data", "g1", "1234567890-0")

    @pytest.mark.asyncio()
    async def test_dispatch_no_ack_without_group(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
        sample_event: Event,
    ) -> None:
        handler = AsyncMock()
        fields = RedisStreamsEventBus._serialize_event(sample_event)
        sub = Subscription(stream="market_data", handler=handler)

        await event_bus._dispatch(sub, "1234567890-0", fields)
        mock_redis.xack.assert_not_awaited()

    @pytest.mark.asyncio()
    async def test_dispatch_no_ack_on_handler_error(
        self,
        event_bus: RedisStreamsEventBus,
        mock_redis: AsyncMock,
        sample_event: Event,
    ) -> None:
        """Failed handler should NOT acknowledge — message will be redelivered."""
        handler = AsyncMock(side_effect=ValueError("processing failed"))
        fields = RedisStreamsEventBus._serialize_event(sample_event)
        sub = Subscription(stream="market_data", handler=handler, group="g1", consumer="c1")

        await event_bus._dispatch(sub, "1234567890-0", fields)
        mock_redis.xack.assert_not_awaited()


# ---------------------------------------------------------------------------
# Fallback file tests
# ---------------------------------------------------------------------------


class TestFallbackFile:
    """Verify file-based fallback behavior."""

    def test_fallback_creates_file(
        self,
        event_bus: RedisStreamsEventBus,
        sample_event: Event,
        fallback_dir: Path,
    ) -> None:
        msg_id = event_bus._write_fallback("market_data", sample_event)
        assert msg_id == "fallback-evt-001"
        assert event_bus.fallback_path.exists()

    def test_fallback_appends_jsonl(
        self,
        event_bus: RedisStreamsEventBus,
        fallback_dir: Path,
    ) -> None:
        event1 = Event(
            id="evt-001",
            event_type=EventType.BAR_ARRIVED,
            source="md",
        )
        event2 = Event(
            id="evt-002",
            event_type=EventType.SIGNAL_GENERATED,
            source="strategy",
        )
        event_bus._write_fallback("stream1", event1)
        event_bus._write_fallback("stream2", event2)

        lines = event_bus.fallback_path.read_text().strip().split("\n")
        assert len(lines) == 2
        assert json.loads(lines[0])["id"] == "evt-001"
        assert json.loads(lines[1])["id"] == "evt-002"

    def test_fallback_path_property(
        self,
        event_bus: RedisStreamsEventBus,
        fallback_dir: Path,
    ) -> None:
        assert event_bus.fallback_path == fallback_dir / "event_bus_fallback.jsonl"
