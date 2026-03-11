"""Integration test: WebSocket connect → receive bar → publish to Redis.

Verifies the full data flow from market data handler through normalization
to Redis Streams, using a real Redis instance (Docker) and simulated
Alpaca WebSocket messages.

Requires: Redis running on localhost:6379 (docker-compose up redis).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import redis.asyncio as aioredis
from redis.exceptions import ConnectionError as RedisConnectionError

from algo_trading.config.models import (
    AlpacaConfig,
    BrokerConfig,
    RedisConfig,
    Settings,
    SymbolsConfig,
)
from algo_trading.event_bus.redis_streams import RedisStreamsEventBus
from algo_trading.market_data.handler import MARKET_DATA_STREAM, MarketDataHandler
from algo_trading.shared.models import EventType

pytestmark = pytest.mark.integration

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

REDIS_URL = "redis://localhost:6379/1"  # Use DB 1 for test isolation
TEST_STREAM = MARKET_DATA_STREAM
TEST_GROUP = "integration-test-group"
NOW = datetime(2026, 3, 11, 14, 30, 0, tzinfo=UTC)


@pytest.fixture()
def redis_config() -> RedisConfig:
    return RedisConfig(
        host_env="REDIS_HOST",
        port=6379,
        db=1,
        max_stream_length=1000,
        consumer_group=TEST_GROUP,
    )


@pytest.fixture()
async def real_redis():
    """Get a real Redis connection, skip if unavailable."""
    try:
        client = aioredis.from_url(
            REDIS_URL,
            decode_responses=False,
            socket_connect_timeout=2.0,
        )
        await client.ping()
    except (RedisConnectionError, OSError, ConnectionRefusedError):
        pytest.skip("Redis not available — start with: docker-compose up -d redis")
        return

    # Clean up the test stream before and after
    try:
        await client.delete(TEST_STREAM)
    except Exception:  # noqa: S110
        pass

    yield client

    try:
        await client.delete(TEST_STREAM)
    except Exception:  # noqa: S110
        pass
    await client.aclose()


@pytest.fixture()
async def event_bus(redis_config, real_redis, tmp_path):
    """Create a RedisStreamsEventBus connected to real Redis."""
    bus = RedisStreamsEventBus(redis_config, fallback_dir=tmp_path / "fallback")
    # Inject the real Redis connection
    bus._redis = real_redis
    bus._connected = True
    yield bus
    # Don't call stop() since we manage the redis client in the real_redis fixture


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        symbols=SymbolsConfig(watchlist=["AAPL", "MSFT"]),
        broker=BrokerConfig(
            alpaca=AlpacaConfig(
                api_key_env="ALPACA_API_KEY",
                api_secret_env="ALPACA_API_SECRET",  # noqa: S106
                base_url="https://paper-api.alpaca.markets",
                data_feed="iex",
            )
        ),
    )


@pytest.fixture()
def handler(settings, event_bus):
    """MarketDataHandler wired to real Redis event bus."""
    return MarketDataHandler(settings, event_bus, stale_threshold_seconds=30)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestWebSocketToRedis:
    """Integration: simulated WebSocket callback → Redis Stream."""

    async def test_bar_callback_publishes_to_redis_stream(self, handler, real_redis):
        """Simulate an Alpaca bar callback and verify it lands in Redis."""
        alpaca_bar = SimpleNamespace(
            symbol="AAPL",
            timestamp=NOW,
            open=150.0,
            high=155.0,
            low=149.0,
            close=153.0,
            volume=1_000_000,
        )

        # Call the handler's bar callback directly (simulating WebSocket message)
        await handler._on_alpaca_bar(alpaca_bar)

        # Read from Redis stream
        messages = await real_redis.xrange(TEST_STREAM)
        assert len(messages) == 1

        msg_id, fields = messages[0]
        # Decode fields
        decoded = {k.decode(): v.decode() for k, v in fields.items()}

        assert decoded["event_type"] == "BarArrived"
        assert decoded["symbol"] == "AAPL"
        assert decoded["source"] == "market_data_handler"

        payload = json.loads(decoded["payload"])
        assert payload["symbol"] == "AAPL"
        assert payload["open"] == "150.0000"
        assert payload["high"] == "155.0000"
        assert payload["low"] == "149.0000"
        assert payload["close"] == "153.0000"
        assert payload["volume"] == 1_000_000

    async def test_quote_callback_publishes_to_redis_stream(self, handler, real_redis):
        """Simulate an Alpaca quote callback and verify it lands in Redis."""
        alpaca_quote = SimpleNamespace(
            symbol="MSFT",
            timestamp=NOW,
            bid_price=300.0,
            ask_price=300.05,
            bid_size=100,
            ask_size=150,
        )

        await handler._on_alpaca_quote(alpaca_quote)

        messages = await real_redis.xrange(TEST_STREAM)
        assert len(messages) == 1

        _, fields = messages[0]
        decoded = {k.decode(): v.decode() for k, v in fields.items()}

        assert decoded["event_type"] == "QuoteUpdated"
        assert decoded["symbol"] == "MSFT"

        payload = json.loads(decoded["payload"])
        assert payload["bid"] == "300.0000"
        assert payload["ask"] == "300.0500"

    async def test_trade_callback_publishes_to_redis_stream(self, handler, real_redis):
        """Simulate an Alpaca trade callback and verify it lands in Redis."""
        alpaca_trade = SimpleNamespace(
            symbol="AAPL",
            timestamp=NOW,
            price=152.55,
            size=50,
            exchange="V",
        )

        await handler._on_alpaca_trade(alpaca_trade)

        messages = await real_redis.xrange(TEST_STREAM)
        assert len(messages) == 1

        _, fields = messages[0]
        decoded = {k.decode(): v.decode() for k, v in fields.items()}

        assert decoded["event_type"] == "TradeArrived"
        payload = json.loads(decoded["payload"])
        assert payload["price"] == "152.5500"
        assert payload["size"] == 50

    async def test_multiple_bars_accumulate_in_stream(self, handler, real_redis):
        """Multiple bars should create multiple messages in the stream."""
        for i in range(5):
            bar = SimpleNamespace(
                symbol="AAPL",
                timestamp=NOW,
                open=150.0 + i,
                high=155.0 + i,
                low=149.0 + i,
                close=153.0 + i,
                volume=1000 * (i + 1),
            )
            await handler._on_alpaca_bar(bar)

        messages = await real_redis.xrange(TEST_STREAM)
        assert len(messages) == 5

    async def test_invalid_bar_not_published_to_redis(self, handler, real_redis):
        """Invalid bar (future timestamp) should not appear in Redis."""
        future = datetime(2099, 1, 1, tzinfo=UTC)
        alpaca_bar = SimpleNamespace(
            symbol="AAPL",
            timestamp=future,
            open=150.0,
            high=155.0,
            low=149.0,
            close=153.0,
            volume=1_000_000,
        )

        await handler._on_alpaca_bar(alpaca_bar)

        messages = await real_redis.xrange(TEST_STREAM)
        assert len(messages) == 0

    async def test_consumer_group_reads_published_events(self, handler, event_bus, real_redis):
        """A consumer group subscriber can read events published by the handler."""
        received_events = []

        async def event_handler(event):
            received_events.append(event)

        # Create consumer group and subscribe
        await event_bus._ensure_consumer_group(TEST_STREAM, TEST_GROUP)
        sub = await event_bus.subscribe(
            TEST_STREAM, event_handler, group=TEST_GROUP, consumer="test-consumer"
        )

        # Publish a bar through the handler
        alpaca_bar = SimpleNamespace(
            symbol="AAPL",
            timestamp=NOW,
            open=150.0,
            high=155.0,
            low=149.0,
            close=153.0,
            volume=500_000,
        )
        await handler._on_alpaca_bar(alpaca_bar)

        # Read messages through the consumer group
        messages = await event_bus._read_messages(sub)
        for msg_id, fields in messages:
            await event_bus._dispatch(sub, msg_id, fields)

        assert len(received_events) == 1
        assert received_events[0].event_type == EventType.BAR_ARRIVED
        assert received_events[0].symbol == "AAPL"
        assert received_events[0].payload["volume"] == 500_000

    async def test_trading_halt_publishes_to_redis(self, handler, real_redis):
        """Trading halt status should be published to Redis."""
        status = SimpleNamespace(
            symbol="AAPL",
            status_code="H",
            status_message="Halted",
            reason_code="T1",
            reason_message="Regulatory halt",
        )

        await handler._on_trading_status(status)

        messages = await real_redis.xrange(TEST_STREAM)
        assert len(messages) == 1

        _, fields = messages[0]
        decoded = {k.decode(): v.decode() for k, v in fields.items()}
        assert decoded["event_type"] == "TradingHalt"
        assert decoded["symbol"] == "AAPL"

    async def test_event_serialization_round_trip_through_redis(self, handler, real_redis):
        """Verify event survives serialization → Redis → deserialization."""
        alpaca_bar = SimpleNamespace(
            symbol="AAPL",
            timestamp=NOW,
            open=150.1234,
            high=155.5678,
            low=149.9876,
            close=153.4321,
            volume=750_000,
        )

        await handler._on_alpaca_bar(alpaca_bar)

        messages = await real_redis.xrange(TEST_STREAM)
        _, fields = messages[0]
        decoded = {k.decode(): v.decode() for k, v in fields.items()}

        # Deserialize back to Event
        event = RedisStreamsEventBus._deserialize_event(decoded)
        assert event.event_type == EventType.BAR_ARRIVED
        assert event.symbol == "AAPL"
        assert event.source == "market_data_handler"
        assert event.payload["open"] == "150.1234"
        assert event.payload["close"] == "153.4321"
        assert event.payload["volume"] == 750_000
        assert event.id  # UUID generated
        assert event.correlation_id  # UUID generated
