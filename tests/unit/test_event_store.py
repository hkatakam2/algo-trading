"""Unit tests for the EventStore abstraction and PostgreSQL implementation.

These tests use mocked asyncpg to verify behavior without requiring
a running PostgreSQL instance.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest

from algo_trading.config.models import DatabaseConfig
from algo_trading.event_store.base import EventStore
from algo_trading.event_store.postgres import PostgresEventStore
from algo_trading.event_store.writer import EventWriter
from algo_trading.shared.models import Event, EventType

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_config() -> DatabaseConfig:
    return DatabaseConfig(
        host_env="POSTGRES_HOST",
        port=5432,
        name="algo_trading_test",
        user_env="POSTGRES_USER",
        password_env="POSTGRES_PASSWORD",  # noqa: S106
        min_pool_size=1,
        max_pool_size=5,
    )


@pytest.fixture()
def fallback_dir(tmp_path: Path) -> Path:
    return tmp_path / "fallback"


@pytest.fixture()
def mock_pool() -> AsyncMock:
    """Create a mock asyncpg connection pool."""
    pool = AsyncMock()
    pool.fetchval = AsyncMock(return_value=42)
    pool.fetch = AsyncMock(return_value=[])
    pool.close = AsyncMock()

    # Mock connection for executemany
    mock_conn = AsyncMock()
    mock_conn.executemany = AsyncMock()

    # Make pool.acquire() work as async context manager
    ctx = AsyncMock()
    ctx.__aenter__ = AsyncMock(return_value=mock_conn)
    ctx.__aexit__ = AsyncMock(return_value=False)
    pool.acquire = MagicMock(return_value=ctx)

    return pool


@pytest.fixture()
def event_store(
    db_config: DatabaseConfig, fallback_dir: Path, mock_pool: AsyncMock
) -> PostgresEventStore:
    """Create an EventStore with a mocked asyncpg pool."""
    store = PostgresEventStore(db_config, fallback_dir=fallback_dir)
    store._pool = mock_pool
    store._connected = True
    return store


@pytest.fixture()
def sample_event() -> Event:
    return Event(
        id="evt-001",
        event_type=EventType.BAR_ARRIVED,
        source="market_data",
        symbol="AAPL",
        payload={"price": "150.25", "volume": 1000},
    )


@pytest.fixture()
def sample_events() -> list[Event]:
    return [
        Event(
            id="evt-001",
            event_type=EventType.BAR_ARRIVED,
            source="market_data",
            symbol="AAPL",
            payload={"price": "150.25"},
        ),
        Event(
            id="evt-002",
            event_type=EventType.SIGNAL_GENERATED,
            source="strategy",
            symbol="GOOG",
            strategy_id="sma_crossover",
            payload={"signal": "ENTRY_LONG"},
        ),
        Event(
            id="evt-003",
            event_type=EventType.ORDER_SUBMITTED,
            source="order_manager",
            symbol="AAPL",
            payload={"quantity": 10},
        ),
    ]


# ---------------------------------------------------------------------------
# Interface tests
# ---------------------------------------------------------------------------


class TestEventStoreInterface:
    """Verify the abstract interface contract."""

    def test_postgres_event_store_is_event_store(self, event_store: PostgresEventStore) -> None:
        assert isinstance(event_store, EventStore)

    def test_fallback_path_property(
        self, event_store: PostgresEventStore, fallback_dir: Path
    ) -> None:
        assert event_store.fallback_path == fallback_dir / "event_store_fallback.jsonl"


# ---------------------------------------------------------------------------
# Write tests
# ---------------------------------------------------------------------------


class TestWrite:
    """Verify single-event write behavior including fallback."""

    @pytest.mark.asyncio()
    async def test_write_calls_fetchval(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
        sample_event: Event,
    ) -> None:
        row_id = await event_store.write(sample_event)
        assert row_id == 42
        mock_pool.fetchval.assert_awaited_once()

        call_args = mock_pool.fetchval.call_args
        # Params: query, event_type, timestamp, source, payload, strategy_id, symbol, corr_id
        assert call_args[0][1] == "BarArrived"  # event_type
        assert call_args[0][3] == "market_data"  # source
        assert call_args[0][6] == "AAPL"  # symbol

    @pytest.mark.asyncio()
    async def test_write_serializes_payload_as_json(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
        sample_event: Event,
    ) -> None:
        await event_store.write(sample_event)
        call_args = mock_pool.fetchval.call_args
        payload_json = call_args[0][4]  # payload parameter
        payload = json.loads(payload_json)
        assert payload["price"] == "150.25"
        assert payload["volume"] == 1000

    @pytest.mark.asyncio()
    async def test_write_passes_correlation_id_as_uuid(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
        sample_event: Event,
    ) -> None:
        await event_store.write(sample_event)
        call_args = mock_pool.fetchval.call_args
        correlation_id = call_args[0][7]  # correlation_id parameter
        assert isinstance(correlation_id, UUID)

    @pytest.mark.asyncio()
    async def test_write_handles_none_optional_fields(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        event = Event(
            event_type=EventType.SYSTEM_STARTED,
            source="system",
        )
        row_id = await event_store.write(event)
        assert row_id == 42
        call_args = mock_pool.fetchval.call_args
        assert call_args[0][5] is None  # strategy_id
        assert call_args[0][6] is None  # symbol (None, not strategy_id)

    @pytest.mark.asyncio()
    async def test_write_fallback_on_error(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
        sample_event: Event,
        fallback_dir: Path,
    ) -> None:
        mock_pool.fetchval.side_effect = OSError("Connection refused")
        row_id = await event_store.write(sample_event)
        assert row_id is None
        assert not event_store.is_connected

        # Verify fallback file was written
        fallback_file = fallback_dir / "event_store_fallback.jsonl"
        assert fallback_file.exists()
        record = json.loads(fallback_file.read_text().strip())
        assert record["event_type"] == "BarArrived"
        assert record["id"] == "evt-001"
        assert record["symbol"] == "AAPL"
        assert "fallback_timestamp" in record


# ---------------------------------------------------------------------------
# Write batch tests
# ---------------------------------------------------------------------------


class TestWriteBatch:
    """Verify batch write behavior."""

    @pytest.mark.asyncio()
    async def test_write_batch_returns_count(
        self,
        event_store: PostgresEventStore,
        sample_events: list[Event],
    ) -> None:
        count = await event_store.write_batch(sample_events)
        assert count == 3

    @pytest.mark.asyncio()
    async def test_write_batch_empty_list(
        self,
        event_store: PostgresEventStore,
    ) -> None:
        count = await event_store.write_batch([])
        assert count == 0

    @pytest.mark.asyncio()
    async def test_write_batch_calls_executemany(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
        sample_events: list[Event],
    ) -> None:
        await event_store.write_batch(sample_events)
        # executemany is called on the acquired connection
        ctx = mock_pool.acquire()
        conn = await ctx.__aenter__()
        conn.executemany.assert_awaited_once()
        call_args = conn.executemany.call_args
        rows = call_args[0][1]
        assert len(rows) == 3

    @pytest.mark.asyncio()
    async def test_write_batch_fallback_on_error(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
        sample_events: list[Event],
        fallback_dir: Path,
    ) -> None:
        # Make acquire raise
        ctx = mock_pool.acquire()
        mock_conn = await ctx.__aenter__()
        mock_conn.executemany.side_effect = OSError("Connection refused")

        count = await event_store.write_batch(sample_events)
        assert count == 0
        assert not event_store.is_connected

        # All events should be in fallback
        fallback_file = fallback_dir / "event_store_fallback.jsonl"
        lines = fallback_file.read_text().strip().split("\n")
        assert len(lines) == 3


# ---------------------------------------------------------------------------
# Replay tests
# ---------------------------------------------------------------------------


class TestReplay:
    """Verify event replay/query behavior."""

    @pytest.mark.asyncio()
    async def test_replay_no_filters(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        mock_pool.fetch.return_value = []
        events = await event_store.replay()
        assert events == []
        mock_pool.fetch.assert_awaited_once()
        query = mock_pool.fetch.call_args[0][0]
        assert "WHERE 1=1" in query
        assert "ORDER BY timestamp ASC" in query

    @pytest.mark.asyncio()
    async def test_replay_with_time_range(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        start = datetime(2026, 1, 1, tzinfo=UTC)
        end = datetime(2026, 1, 31, tzinfo=UTC)
        await event_store.replay(start=start, end=end)

        query = mock_pool.fetch.call_args[0][0]
        assert "timestamp >= $1" in query
        assert "timestamp < $2" in query
        params = mock_pool.fetch.call_args[0][1:]
        assert params[0] == start
        assert params[1] == end

    @pytest.mark.asyncio()
    async def test_replay_with_event_type_filter(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        await event_store.replay(event_type=EventType.BAR_ARRIVED)
        query = mock_pool.fetch.call_args[0][0]
        assert "event_type = $1" in query
        assert mock_pool.fetch.call_args[0][1] == "BarArrived"

    @pytest.mark.asyncio()
    async def test_replay_with_symbol_filter(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        await event_store.replay(symbol="aapl")
        query = mock_pool.fetch.call_args[0][0]
        assert "symbol = $1" in query
        assert mock_pool.fetch.call_args[0][1] == "AAPL"  # uppercased

    @pytest.mark.asyncio()
    async def test_replay_with_strategy_filter(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        await event_store.replay(strategy_id="sma_crossover")
        query = mock_pool.fetch.call_args[0][0]
        assert "strategy_id = $1" in query

    @pytest.mark.asyncio()
    async def test_replay_with_limit(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        await event_store.replay(limit=500)
        query = mock_pool.fetch.call_args[0][0]
        assert "LIMIT" in query
        params = mock_pool.fetch.call_args[0]
        assert params[-1] == 500

    @pytest.mark.asyncio()
    async def test_replay_with_all_filters(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        start = datetime(2026, 3, 1, tzinfo=UTC)
        end = datetime(2026, 3, 31, tzinfo=UTC)
        await event_store.replay(
            start=start,
            end=end,
            event_type=EventType.SIGNAL_GENERATED,
            symbol="GOOG",
            strategy_id="sma",
            limit=100,
        )
        query = mock_pool.fetch.call_args[0][0]
        assert "timestamp >= $1" in query
        assert "timestamp < $2" in query
        assert "event_type = $3" in query
        assert "symbol = $4" in query
        assert "strategy_id = $5" in query
        assert "LIMIT $6" in query

    @pytest.mark.asyncio()
    async def test_replay_converts_rows_to_events(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        mock_row = {
            "id": 1,
            "event_type": "BarArrived",
            "timestamp": datetime(2026, 3, 11, 14, 30, tzinfo=UTC),
            "source": "market_data",
            "payload": {"price": "150.25"},
            "strategy_id": None,
            "symbol": "AAPL",
            "correlation_id": UUID("12345678-1234-5678-1234-567812345678"),
        }
        # Make the mock row behave like asyncpg.Record (supports [] access)
        mock_record = MagicMock()
        mock_record.__getitem__ = lambda self, key: mock_row[key]
        mock_pool.fetch.return_value = [mock_record]

        events = await event_store.replay()
        assert len(events) == 1
        assert events[0].event_type == EventType.BAR_ARRIVED
        assert events[0].source == "market_data"
        assert events[0].symbol == "AAPL"
        assert events[0].payload == {"price": "150.25"}


# ---------------------------------------------------------------------------
# Count tests
# ---------------------------------------------------------------------------


class TestCount:
    """Verify event count behavior."""

    @pytest.mark.asyncio()
    async def test_count_no_filters(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        mock_pool.fetchval.return_value = 100
        result = await event_store.count()
        assert result == 100
        query = mock_pool.fetchval.call_args[0][0]
        assert "COUNT(*)" in query

    @pytest.mark.asyncio()
    async def test_count_with_filters(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        mock_pool.fetchval.return_value = 42
        result = await event_store.count(
            event_type=EventType.BAR_ARRIVED,
            symbol="AAPL",
        )
        assert result == 42
        query = mock_pool.fetchval.call_args[0][0]
        assert "event_type = $1" in query
        assert "symbol = $2" in query


# ---------------------------------------------------------------------------
# Lifecycle tests
# ---------------------------------------------------------------------------


class TestLifecycle:
    """Verify start/stop behavior."""

    @pytest.mark.asyncio()
    async def test_start_creates_pool(self, db_config: DatabaseConfig) -> None:
        store = PostgresEventStore(db_config)
        with patch("algo_trading.event_store.postgres.asyncpg") as mock_asyncpg:
            mock_pool = AsyncMock()
            mock_asyncpg.create_pool = AsyncMock(return_value=mock_pool)
            await store.start()
            assert store.is_connected
            mock_asyncpg.create_pool.assert_awaited_once()

    @pytest.mark.asyncio()
    async def test_stop_closes_pool(
        self,
        event_store: PostgresEventStore,
        mock_pool: AsyncMock,
    ) -> None:
        await event_store.stop()
        assert not event_store.is_connected
        mock_pool.close.assert_awaited_once()

    @pytest.mark.asyncio()
    async def test_double_start_is_noop(
        self,
        event_store: PostgresEventStore,
    ) -> None:
        # Pool is already set, so start should be a no-op
        await event_store.start()
        assert event_store.is_connected

    @pytest.mark.asyncio()
    async def test_stop_without_pool_is_noop(
        self,
        db_config: DatabaseConfig,
        fallback_dir: Path,
    ) -> None:
        store = PostgresEventStore(db_config, fallback_dir=fallback_dir)
        await store.stop()  # Should not fail
        assert not store.is_connected


# ---------------------------------------------------------------------------
# Fallback file tests
# ---------------------------------------------------------------------------


class TestFallbackFile:
    """Verify file-based fallback behavior."""

    def test_fallback_creates_file(
        self,
        event_store: PostgresEventStore,
        sample_event: Event,
    ) -> None:
        event_store._write_fallback(sample_event)
        assert event_store.fallback_path.exists()

    def test_fallback_appends_jsonl(
        self,
        event_store: PostgresEventStore,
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
        event_store._write_fallback(event1)
        event_store._write_fallback(event2)

        lines = event_store.fallback_path.read_text().strip().split("\n")
        assert len(lines) == 2
        assert json.loads(lines[0])["id"] == "evt-001"
        assert json.loads(lines[1])["id"] == "evt-002"

    def test_fallback_contains_all_fields(
        self,
        event_store: PostgresEventStore,
        sample_event: Event,
    ) -> None:
        event_store._write_fallback(sample_event)
        record = json.loads(event_store.fallback_path.read_text().strip())
        assert record["event_type"] == "BarArrived"
        assert record["source"] == "market_data"
        assert record["symbol"] == "AAPL"
        assert record["payload"]["price"] == "150.25"
        assert "fallback_timestamp" in record


# ---------------------------------------------------------------------------
# EventWriter tests
# ---------------------------------------------------------------------------


class TestEventWriter:
    """Verify the EventWriter bridges event bus to event store."""

    @pytest.fixture()
    def mock_event_bus(self) -> AsyncMock:
        bus = AsyncMock()
        bus.subscribe = AsyncMock()
        return bus

    @pytest.fixture()
    def mock_event_store(self) -> AsyncMock:
        store = AsyncMock()
        store.write = AsyncMock(return_value=1)
        return store

    @pytest.fixture()
    def writer(self, mock_event_bus: AsyncMock, mock_event_store: AsyncMock) -> EventWriter:
        return EventWriter(mock_event_bus, mock_event_store)

    @pytest.mark.asyncio()
    async def test_start_subscribes_to_default_streams(
        self,
        writer: EventWriter,
        mock_event_bus: AsyncMock,
    ) -> None:
        await writer.start()
        assert writer.is_running
        # Should subscribe to all default streams
        assert mock_event_bus.subscribe.await_count == 6  # 6 default streams

    @pytest.mark.asyncio()
    async def test_start_with_custom_streams(
        self,
        mock_event_bus: AsyncMock,
        mock_event_store: AsyncMock,
    ) -> None:
        writer = EventWriter(mock_event_bus, mock_event_store, streams=["market_data", "signals"])
        await writer.start()
        assert mock_event_bus.subscribe.await_count == 2

    @pytest.mark.asyncio()
    async def test_double_start_is_noop(
        self,
        writer: EventWriter,
        mock_event_bus: AsyncMock,
    ) -> None:
        await writer.start()
        await writer.start()
        assert mock_event_bus.subscribe.await_count == 6  # not 12

    @pytest.mark.asyncio()
    async def test_handle_event_writes_to_store(
        self,
        writer: EventWriter,
        mock_event_store: AsyncMock,
        sample_event: Event,
    ) -> None:
        await writer._handle_event(sample_event)
        mock_event_store.write.assert_awaited_once_with(sample_event)
        assert writer.events_written == 1
        assert writer.events_failed == 0

    @pytest.mark.asyncio()
    async def test_handle_event_reraises_on_failure(
        self,
        writer: EventWriter,
        mock_event_store: AsyncMock,
        sample_event: Event,
    ) -> None:
        mock_event_store.write.side_effect = OSError("DB down")
        with pytest.raises(OSError):
            await writer._handle_event(sample_event)
        assert writer.events_written == 0
        assert writer.events_failed == 1

    @pytest.mark.asyncio()
    async def test_stop_logs_stats(
        self,
        writer: EventWriter,
    ) -> None:
        await writer.start()
        await writer.stop()
        assert not writer.is_running
