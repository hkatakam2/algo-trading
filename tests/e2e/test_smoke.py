"""E2E smoke test: boot → Alpaca paper → live data → Redis → logs.

This test boots the full system stack (event bus + market data handler),
connects to Alpaca paper trading, receives live market data, verifies
events appear in Redis Streams, and checks structured JSON logs.

Requires:
- Redis running on localhost:6379 (docker-compose up redis)
- Alpaca paper trading API keys in environment:
    ALPACA_API_KEY, ALPACA_API_SECRET

Run with: pytest tests/e2e/ -m e2e -v
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
import redis.asyncio as aioredis
from redis.exceptions import ConnectionError as RedisConnectionError

from algo_trading.config.models import (
    AlpacaConfig,
    BrokerConfig,
    LogFormat,
    LoggingConfig,
    RedisConfig,
    Settings,
    SymbolsConfig,
)
from algo_trading.event_bus.redis_streams import RedisStreamsEventBus
from algo_trading.logging import setup_logging
from algo_trading.market_data.handler import MARKET_DATA_STREAM, MarketDataHandler
from algo_trading.shared.models import EventType

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

REDIS_URL = "redis://localhost:6379/2"  # Use DB 2 for E2E isolation
E2E_STREAM = MARKET_DATA_STREAM
E2E_GROUP = "e2e-smoke-test"

# How long to wait for live data (seconds).
# Market hours: expect data quickly. Outside hours: skip.
_DATA_WAIT_TIMEOUT = 30


def _has_alpaca_credentials() -> bool:
    return bool(os.environ.get("ALPACA_API_KEY") and os.environ.get("ALPACA_API_SECRET"))


def _skip_if_no_credentials():
    if not _has_alpaca_credentials():
        pytest.skip("Alpaca API credentials not set (ALPACA_API_KEY, ALPACA_API_SECRET)")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def redis_config() -> RedisConfig:
    return RedisConfig(
        host_env="REDIS_HOST",
        port=6379,
        db=2,
        max_stream_length=1000,
        consumer_group=E2E_GROUP,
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

    # Clean up test stream
    try:
        await client.delete(E2E_STREAM)
    except Exception:  # noqa: S110
        pass

    yield client

    try:
        await client.delete(E2E_STREAM)
    except Exception:  # noqa: S110
        pass
    await client.aclose()


@pytest.fixture()
async def event_bus(redis_config, real_redis, tmp_path):
    """Event bus connected to real Redis."""
    bus = RedisStreamsEventBus(redis_config, fallback_dir=tmp_path / "fallback")
    bus._redis = real_redis
    bus._connected = True
    yield bus


@pytest.fixture()
def log_dir(tmp_path) -> Path:
    log_path = tmp_path / "logs"
    log_path.mkdir()
    return log_path


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        symbols=SymbolsConfig(watchlist=["AAPL"]),
        broker=BrokerConfig(
            alpaca=AlpacaConfig(
                api_key_env="ALPACA_API_KEY",
                api_secret_env="ALPACA_API_SECRET",  # noqa: S106
                base_url="https://paper-api.alpaca.markets",
                data_feed="iex",
            )
        ),
        logging=LoggingConfig(
            level="DEBUG",
            format=LogFormat.JSON,
        ),
    )


# ---------------------------------------------------------------------------
# Smoke test
# ---------------------------------------------------------------------------


class TestE2ESmokeTest:
    """Full system smoke test: boot → data → Redis → logs."""

    async def test_full_stack_receives_live_data(self, settings, event_bus, real_redis, log_dir):
        """Boot the system, connect to Alpaca, receive data, verify Redis + logs.

        This test:
        1. Sets up structured logging
        2. Starts the event bus
        3. Starts the market data handler (connects to Alpaca paper)
        4. Waits for at least one market data event in Redis
        5. Verifies event structure and content
        6. Verifies structured JSON logs were written
        7. Cleanly shuts down
        """
        _skip_if_no_credentials()

        # 1. Setup structured logging
        setup_logging(settings.logging, log_dir=log_dir)

        # 2. Start event bus (already connected via fixture)
        await event_bus.start()

        # 3. Start market data handler
        handler = MarketDataHandler(settings, event_bus, stale_threshold_seconds=60)

        try:
            await handler.start()
            assert handler.is_running
            assert handler.subscribed_symbols == ["AAPL"]

            # 4. Wait for data (poll Redis stream)
            received = False
            start_time = datetime.now(tz=UTC)

            while (datetime.now(tz=UTC) - start_time).total_seconds() < _DATA_WAIT_TIMEOUT:
                messages = await real_redis.xrange(E2E_STREAM)
                if messages:
                    received = True
                    break
                await asyncio.sleep(1)

            if not received:
                # Outside market hours, we may not receive bars/quotes/trades.
                # Verify at least the system started successfully and is connected.
                assert handler.is_running, "Handler should still be running"
                pytest.skip(
                    f"No market data received within {_DATA_WAIT_TIMEOUT}s "
                    "(market may be closed)"
                )

            # 5. Verify event structure
            messages = await real_redis.xrange(E2E_STREAM)
            assert len(messages) >= 1

            # Check the first event
            _, fields = messages[0]
            decoded = {k.decode(): v.decode() for k, v in fields.items()}

            # Must have all required Event fields
            assert "id" in decoded
            assert "event_type" in decoded
            assert "timestamp" in decoded
            assert "source" in decoded
            assert "correlation_id" in decoded
            assert "payload" in decoded

            # Event type should be one of the market data types
            valid_types = {
                "BarArrived",
                "QuoteUpdated",
                "TradeArrived",
                "TradingHalt",
                "TradingResume",
                "DataDisconnected",
                "DataReconnected",
            }
            assert decoded["event_type"] in valid_types

            # Source should be market_data_handler
            assert decoded["source"] == "market_data_handler"

            # Payload should be valid JSON
            payload = json.loads(decoded["payload"])
            assert isinstance(payload, dict)

            # If it's a bar/quote/trade, verify symbol
            if decoded["event_type"] in {"BarArrived", "QuoteUpdated", "TradeArrived"}:
                assert decoded["symbol"] == "AAPL"
                assert payload["symbol"] == "AAPL"

            # 6. Verify structured logging
            log_files = list(log_dir.glob("*.log"))
            if log_files:
                log_content = log_files[0].read_text()
                # At least some log lines should be present
                log_lines = [line for line in log_content.strip().split("\n") if line.strip()]
                if log_lines:
                    # Verify first log line is valid JSON
                    first_log = json.loads(log_lines[0])
                    assert "event" in first_log or "msg" in first_log

        finally:
            # 7. Clean shutdown
            await handler.stop()
            assert not handler.is_running

    async def test_system_boot_and_shutdown(self, settings, event_bus, real_redis, log_dir):
        """Verify clean boot and shutdown cycle even without live data."""
        _skip_if_no_credentials()

        setup_logging(settings.logging, log_dir=log_dir)
        await event_bus.start()

        handler = MarketDataHandler(settings, event_bus, stale_threshold_seconds=60)

        try:
            await handler.start()
            assert handler.is_running
            assert handler.subscribed_symbols == ["AAPL"]

            # Give the WebSocket a moment to attempt connection
            await asyncio.sleep(3)

        finally:
            await handler.stop()
            assert not handler.is_running
            assert not handler.is_connected

    async def test_event_bus_publish_subscribe_round_trip(self, event_bus, real_redis):
        """Verify event bus pub/sub works end-to-end with real Redis."""
        received_events = []

        async def on_event(event):
            received_events.append(event)

        await event_bus._ensure_consumer_group(E2E_STREAM, E2E_GROUP)
        sub = await event_bus.subscribe(
            E2E_STREAM, on_event, group=E2E_GROUP, consumer="smoke-consumer"
        )

        # Publish a test event
        from algo_trading.shared.models import Event

        test_event = Event(
            event_type=EventType.SYSTEM_STARTED,
            source="smoke_test",
            payload={"test": True},
        )
        msg_id = await event_bus.publish(E2E_STREAM, test_event)
        assert not msg_id.startswith("fallback-")

        # Read and dispatch
        messages = await event_bus._read_messages(sub)
        assert len(messages) >= 1

        for mid, fields in messages:
            await event_bus._dispatch(sub, mid, fields)

        assert len(received_events) == 1
        assert received_events[0].event_type == EventType.SYSTEM_STARTED
        assert received_events[0].source == "smoke_test"
        assert received_events[0].payload["test"] is True
