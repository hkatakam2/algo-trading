"""Integration tests for the strategy engine → signal → event store pipeline.

Epic 1.5:
- bar event → strategy engine → signal emitted → persisted to DB
- event store write and replay round-trip

These tests wire real components together (strategy engine + event store)
with a mocked PostgreSQL pool and mocked event bus, verifying the full
data flow from bar ingestion through signal generation to event persistence.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest

from algo_trading.config.models import DatabaseConfig
from algo_trading.event_store.postgres import PostgresEventStore
from algo_trading.event_store.writer import EventWriter
from algo_trading.shared.models import Bar, Event, EventType, Timeframe
from algo_trading.strategy.engine import SIGNALS_STREAM, StrategyEngine
from algo_trading.strategy.models import PositionInfo

pytestmark = pytest.mark.integration

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE_TS = datetime(2024, 6, 1, 14, 30, tzinfo=UTC)

_SMA_CONFIG = {
    "sma_crossover": {
        "class": "algo_trading.strategy.sma_crossover.SMACrossover",
        "symbols": ["AAPL"],
        "timeframe": "1m",
        "parameters": {
            "fast_period": 3,
            "slow_period": 5,
            "quantity": 10,
            "stop_loss_pct": "0.02",
            "take_profit_pct": "0.05",
        },
    }
}


def _make_bar_event(
    symbol: str = "AAPL",
    close: str = "150.00",
    idx: int = 0,
) -> Event:
    close_d = Decimal(close)
    high = close_d + Decimal("1")
    low = close_d - Decimal("1")
    ts = _BASE_TS + timedelta(minutes=idx)
    return Event(
        event_type=EventType.BAR_ARRIVED,
        source="market_data_handler",
        symbol=symbol,
        payload={
            "symbol": symbol,
            "timestamp": ts.isoformat(),
            "open": close,
            "high": str(high),
            "low": str(low),
            "close": close,
            "volume": 10000,
            "timeframe": "1m",
        },
    )


def _make_bar(
    symbol: str = "AAPL",
    close: str = "150.00",
    idx: int = 0,
) -> Bar:
    close_d = Decimal(close)
    high = close_d + Decimal("1")
    low = close_d - Decimal("1")
    return Bar(
        symbol=symbol,
        timestamp=_BASE_TS + timedelta(minutes=idx),
        open=close_d,
        high=high,
        low=low,
        close=close_d,
        volume=10000,
        timeframe=Timeframe.MIN_1,
    )


def _make_warmup_bars(closes: list[str], symbol: str = "AAPL") -> list[Bar]:
    return [_make_bar(symbol=symbol, close=c, idx=i) for i, c in enumerate(closes)]


def _make_mock_event_bus() -> AsyncMock:
    bus = AsyncMock()
    bus.subscribe = AsyncMock()
    bus.publish = AsyncMock(return_value="msg-1")
    return bus


def _make_mock_pool() -> AsyncMock:
    pool = AsyncMock()
    pool.fetchval = AsyncMock(return_value=42)
    pool.fetch = AsyncMock(return_value=[])
    pool.close = AsyncMock()

    mock_conn = AsyncMock()
    mock_conn.executemany = AsyncMock()
    ctx = AsyncMock()
    ctx.__aenter__ = AsyncMock(return_value=mock_conn)
    ctx.__aexit__ = AsyncMock(return_value=False)
    pool.acquire = MagicMock(return_value=ctx)

    return pool


@pytest.fixture(autouse=True)
def _isolate_state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import algo_trading.strategy.engine as engine_mod

    monkeypatch.setattr(engine_mod, "_DEFAULT_STATE_DIR", tmp_path / "strategy_state")


# ---------------------------------------------------------------------------
# Integration: bar → strategy engine → signal emitted → persisted to DB
# ---------------------------------------------------------------------------


class TestBarToSignalToEventStore:
    """Full pipeline: bar event → strategy engine → signal → event store write."""

    @pytest.mark.asyncio
    async def test_bar_event_triggers_signal_published_to_bus(self) -> None:
        """A bar event that causes a crossover should produce a SIGNAL_GENERATED event."""
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _SMA_CONFIG)

        # Start with warmup data: flat at 100
        warmup = {"AAPL": _make_warmup_bars(["100", "100", "100", "100", "100"])}
        await engine.start(warmup_bars=warmup)

        # Phase 1: Dip fast below slow
        for i, p in enumerate(["90", "91", "92"], start=5):
            await engine._handle_market_data_event(_make_bar_event(close=p, idx=i))

        # Phase 2: Spike to trigger golden cross
        await engine._handle_market_data_event(_make_bar_event(close="120", idx=8))

        # Find signal publications
        signal_publishes = [
            call for call in bus.publish.call_args_list if call[0][0] == SIGNALS_STREAM
        ]
        assert len(signal_publishes) >= 1

        # Verify the published event
        published_event = signal_publishes[0][0][1]
        assert published_event.event_type == EventType.SIGNAL_GENERATED
        assert published_event.symbol == "AAPL"
        assert published_event.strategy_id == "sma_crossover"
        assert published_event.payload["signal_type"] == "ENTRY_LONG"
        assert published_event.payload["quantity"] == 10

        await engine.stop()

    @pytest.mark.asyncio
    async def test_signal_event_persisted_to_event_store(self) -> None:
        """Signal event published by engine can be written to the event store."""
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _SMA_CONFIG)

        warmup = {"AAPL": _make_warmup_bars(["100", "100", "100", "100", "100"])}
        await engine.start(warmup_bars=warmup)

        # Trigger golden cross
        for i, p in enumerate(["90", "91", "92"], start=5):
            await engine._handle_market_data_event(_make_bar_event(close=p, idx=i))
        await engine._handle_market_data_event(_make_bar_event(close="120", idx=8))

        # Capture the published signal event
        signal_publishes = [
            call for call in bus.publish.call_args_list if call[0][0] == SIGNALS_STREAM
        ]
        assert len(signal_publishes) >= 1
        signal_event = signal_publishes[0][0][1]

        # Write the signal event to the event store
        mock_pool = _make_mock_pool()
        db_config = DatabaseConfig(
            host_env="POSTGRES_HOST",
            port=5432,
            name="test_db",
            user_env="POSTGRES_USER",
            password_env="POSTGRES_PASSWORD",  # noqa: S106
        )
        store = PostgresEventStore(db_config, fallback_dir=Path("/tmp/test_fallback"))  # noqa: S108
        store._pool = mock_pool
        store._connected = True

        row_id = await store.write(signal_event)
        assert row_id == 42

        # Verify the SQL call contains correct values
        call_args = mock_pool.fetchval.call_args
        assert call_args[0][1] == "SignalGenerated"  # event_type
        assert call_args[0][3] == "strategy_engine"  # source
        assert call_args[0][6] == "AAPL"  # symbol

        # Verify payload round-trips correctly
        payload_json = call_args[0][4]
        payload = json.loads(payload_json)
        assert payload["signal_type"] == "ENTRY_LONG"
        assert payload["quantity"] == 10
        assert payload["strategy_id"] == "sma_crossover"

        await engine.stop()

    @pytest.mark.asyncio
    async def test_full_pipeline_bar_to_signal_to_db(self) -> None:
        """End-to-end: bar → engine → signal → EventWriter → event store."""
        # Set up event store with mock pool
        mock_pool = _make_mock_pool()
        db_config = DatabaseConfig(
            host_env="POSTGRES_HOST",
            port=5432,
            name="test_db",
            user_env="POSTGRES_USER",
            password_env="POSTGRES_PASSWORD",  # noqa: S106
        )
        store = PostgresEventStore(db_config, fallback_dir=Path("/tmp/test_pipeline"))  # noqa: S108
        store._pool = mock_pool
        store._connected = True

        # Set up a capturing event bus that writes to event store
        written_events: list[Event] = []

        async def capturing_publish(stream: str, event: Event) -> str:
            if stream == SIGNALS_STREAM:
                written_events.append(event)
                await store.write(event)
            return "msg-1"

        bus = _make_mock_event_bus()
        bus.publish = AsyncMock(side_effect=capturing_publish)

        engine = StrategyEngine(bus, _SMA_CONFIG)
        warmup = {"AAPL": _make_warmup_bars(["100", "100", "100", "100", "100"])}
        await engine.start(warmup_bars=warmup)

        # Feed bars to trigger golden cross
        for i, p in enumerate(["90", "91", "92"], start=5):
            await engine._handle_market_data_event(_make_bar_event(close=p, idx=i))
        await engine._handle_market_data_event(_make_bar_event(close="120", idx=8))

        # Verify signal was written to store
        assert len(written_events) >= 1
        assert written_events[0].event_type == EventType.SIGNAL_GENERATED
        assert written_events[0].payload["signal_type"] == "ENTRY_LONG"

        # Verify DB write was called
        assert mock_pool.fetchval.await_count >= 1

        await engine.stop()

    @pytest.mark.asyncio
    async def test_death_cross_signal_persisted(self) -> None:
        """EXIT signal from death cross is published and persistable."""
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _SMA_CONFIG)

        # Start with rising warmup and an existing position
        warmup = {"AAPL": _make_warmup_bars(["96", "98", "100", "102", "104"])}
        positions = {
            "AAPL": PositionInfo(symbol="AAPL", quantity=10, avg_entry_price=Decimal("100")),
        }
        await engine.start(warmup_bars=warmup, positions=positions)

        # Feed declining bars to trigger death cross
        for i, p in enumerate(["90", "85", "80"], start=5):
            await engine._handle_market_data_event(_make_bar_event(close=p, idx=i))

        # Find EXIT signals
        signal_publishes = [
            call
            for call in bus.publish.call_args_list
            if call[0][0] == SIGNALS_STREAM and call[0][1].payload.get("signal_type") == "EXIT"
        ]
        assert len(signal_publishes) >= 1

        exit_event = signal_publishes[0][0][1]
        assert exit_event.payload["signal_type"] == "EXIT"
        assert exit_event.symbol == "AAPL"

        await engine.stop()

    @pytest.mark.asyncio
    async def test_no_signal_no_write(self) -> None:
        """Bars that don't trigger a crossover should not produce signal events."""
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _SMA_CONFIG)

        warmup = {"AAPL": _make_warmup_bars(["100", "100", "100", "100", "100"])}
        await engine.start(warmup_bars=warmup)

        # Feed flat prices — no crossover
        for i in range(5, 10):
            await engine._handle_market_data_event(_make_bar_event(close="100", idx=i))

        signal_publishes = [
            call for call in bus.publish.call_args_list if call[0][0] == SIGNALS_STREAM
        ]
        assert len(signal_publishes) == 0

        await engine.stop()


# ---------------------------------------------------------------------------
# Integration: event store write and replay round-trip
# ---------------------------------------------------------------------------


class TestEventStoreWriteReplayRoundTrip:
    """Write events to the store and verify they can be replayed correctly."""

    @pytest.fixture()
    def mock_pool(self) -> AsyncMock:
        return _make_mock_pool()

    @pytest.fixture()
    def event_store(self, mock_pool: AsyncMock, tmp_path: Path) -> PostgresEventStore:
        db_config = DatabaseConfig(
            host_env="POSTGRES_HOST",
            port=5432,
            name="test_db",
            user_env="POSTGRES_USER",
            password_env="POSTGRES_PASSWORD",  # noqa: S106
        )
        store = PostgresEventStore(db_config, fallback_dir=tmp_path / "fallback")
        store._pool = mock_pool
        store._connected = True
        return store

    @pytest.mark.asyncio
    async def test_write_then_replay_single_event(
        self, event_store: PostgresEventStore, mock_pool: AsyncMock
    ) -> None:
        """Write a signal event, then replay and verify fields match."""
        event = Event(
            id="sig-evt-001",
            event_type=EventType.SIGNAL_GENERATED,
            source="strategy_engine",
            symbol="AAPL",
            strategy_id="sma_crossover",
            payload={
                "signal_type": "ENTRY_LONG",
                "quantity": 10,
                "price": "150.00",
                "reason": "SMA golden cross",
            },
        )

        # Write
        row_id = await event_store.write(event)
        assert row_id == 42

        # Set up replay to return the same event from "DB"
        mock_record = MagicMock()
        stored_row = {
            "id": 42,
            "event_type": "SignalGenerated",
            "timestamp": event.timestamp,
            "source": "strategy_engine",
            "payload": event.payload,
            "strategy_id": "sma_crossover",
            "symbol": "AAPL",
            "correlation_id": UUID(event.correlation_id),
        }
        mock_record.__getitem__ = lambda self, key: stored_row[key]
        mock_pool.fetch.return_value = [mock_record]

        # Replay
        replayed = await event_store.replay(
            event_type=EventType.SIGNAL_GENERATED,
            symbol="AAPL",
        )

        assert len(replayed) == 1
        assert replayed[0].event_type == EventType.SIGNAL_GENERATED
        assert replayed[0].source == "strategy_engine"
        assert replayed[0].symbol == "AAPL"
        assert replayed[0].payload["signal_type"] == "ENTRY_LONG"
        assert replayed[0].payload["quantity"] == 10
        assert replayed[0].payload["price"] == "150.00"

    @pytest.mark.asyncio
    async def test_write_batch_then_replay_filtered(
        self, event_store: PostgresEventStore, mock_pool: AsyncMock
    ) -> None:
        """Write a batch of mixed events, replay with filters."""
        events = [
            Event(
                id="evt-bar-001",
                event_type=EventType.BAR_ARRIVED,
                source="market_data",
                symbol="AAPL",
                payload={"close": "150.00"},
            ),
            Event(
                id="evt-sig-001",
                event_type=EventType.SIGNAL_GENERATED,
                source="strategy_engine",
                symbol="AAPL",
                strategy_id="sma_crossover",
                payload={"signal_type": "ENTRY_LONG"},
            ),
            Event(
                id="evt-bar-002",
                event_type=EventType.BAR_ARRIVED,
                source="market_data",
                symbol="MSFT",
                payload={"close": "300.00"},
            ),
        ]

        count = await event_store.write_batch(events)
        assert count == 3

        # Set up replay for filtered query (only SIGNAL_GENERATED for AAPL)
        mock_record = MagicMock()
        stored = {
            "id": 2,
            "event_type": "SignalGenerated",
            "timestamp": events[1].timestamp,
            "source": "strategy_engine",
            "payload": {"signal_type": "ENTRY_LONG"},
            "strategy_id": "sma_crossover",
            "symbol": "AAPL",
            "correlation_id": UUID(events[1].correlation_id),
        }
        mock_record.__getitem__ = lambda self, key: stored[key]
        mock_pool.fetch.return_value = [mock_record]

        replayed = await event_store.replay(
            event_type=EventType.SIGNAL_GENERATED,
            symbol="AAPL",
            strategy_id="sma_crossover",
        )

        assert len(replayed) == 1
        assert replayed[0].event_type == EventType.SIGNAL_GENERATED
        assert replayed[0].symbol == "AAPL"

        # Verify the query contained all filter conditions
        query = mock_pool.fetch.call_args[0][0]
        assert "event_type = $1" in query
        assert "symbol = $2" in query
        assert "strategy_id = $3" in query

    @pytest.mark.asyncio
    async def test_write_replay_preserves_payload_types(
        self, event_store: PostgresEventStore, mock_pool: AsyncMock
    ) -> None:
        """Payload values should survive the write→replay round-trip."""
        original_payload = {
            "signal_id": "abc-123",
            "signal_type": "ENTRY_LONG",
            "quantity": 10,
            "price": "150.25",
            "stop_loss": "147.25",
            "take_profit": "157.76",
            "reason": "SMA golden cross: fast(3)=110.0000 > slow(5)=95.0000",
            "urgency": "NORMAL",
            "strategy_id": "sma_crossover",
            "metadata": {"fast_sma": "110.0", "slow_sma": "95.0", "close": "120"},
        }

        event = Event(
            event_type=EventType.SIGNAL_GENERATED,
            source="strategy_engine",
            symbol="AAPL",
            strategy_id="sma_crossover",
            payload=original_payload,
        )

        await event_store.write(event)

        # Verify payload was serialized as JSON string
        call_args = mock_pool.fetchval.call_args
        serialized = json.loads(call_args[0][4])
        assert serialized["quantity"] == 10
        assert serialized["price"] == "150.25"
        assert serialized["metadata"]["fast_sma"] == "110.0"

        # Set up replay
        mock_record = MagicMock()
        stored = {
            "id": 42,
            "event_type": "SignalGenerated",
            "timestamp": event.timestamp,
            "source": "strategy_engine",
            "payload": original_payload,
            "strategy_id": "sma_crossover",
            "symbol": "AAPL",
            "correlation_id": UUID(event.correlation_id),
        }
        mock_record.__getitem__ = lambda self, key: stored[key]
        mock_pool.fetch.return_value = [mock_record]

        replayed = await event_store.replay()
        assert replayed[0].payload == original_payload

    @pytest.mark.asyncio
    async def test_write_replay_time_range_filtering(
        self, event_store: PostgresEventStore, mock_pool: AsyncMock
    ) -> None:
        """Replay with start/end time range filters works correctly."""
        t1 = datetime(2026, 3, 11, 14, 30, tzinfo=UTC)
        t2 = datetime(2026, 3, 11, 14, 35, tzinfo=UTC)
        t3 = datetime(2026, 3, 11, 14, 40, tzinfo=UTC)

        # Write events at different times
        for t in [t1, t2, t3]:
            event = Event(
                event_type=EventType.BAR_ARRIVED,
                timestamp=t,
                source="market_data",
                symbol="AAPL",
                payload={"ts": t.isoformat()},
            )
            await event_store.write(event)

        # Replay with time range (should query with start/end)
        mock_pool.fetch.return_value = []
        await event_store.replay(start=t1, end=t3)

        query = mock_pool.fetch.call_args[0][0]
        assert "timestamp >= $1" in query
        assert "timestamp < $2" in query
        params = mock_pool.fetch.call_args[0][1:]
        assert params[0] == t1
        assert params[1] == t3

    @pytest.mark.asyncio
    async def test_fallback_write_then_read_round_trip(
        self, event_store: PostgresEventStore, mock_pool: AsyncMock, tmp_path: Path
    ) -> None:
        """When DB is down, events written to fallback file can be read back."""
        # Simulate DB failure
        mock_pool.fetchval.side_effect = OSError("Connection refused")

        events = [
            Event(
                id=f"evt-{i}",
                event_type=EventType.SIGNAL_GENERATED,
                source="strategy_engine",
                symbol="AAPL",
                strategy_id="sma_crossover",
                payload={"signal_type": "ENTRY_LONG", "index": i},
            )
            for i in range(3)
        ]

        for event in events:
            result = await event_store.write(event)
            assert result is None  # Fallback returns None

        # Read fallback file and verify all events are there
        fallback_file = event_store.fallback_path
        assert fallback_file.exists()
        lines = fallback_file.read_text().strip().split("\n")
        assert len(lines) == 3

        for i, line in enumerate(lines):
            record = json.loads(line)
            assert record["id"] == f"evt-{i}"
            assert record["event_type"] == "SignalGenerated"
            assert record["symbol"] == "AAPL"
            assert record["payload"]["signal_type"] == "ENTRY_LONG"
            assert record["payload"]["index"] == i

    @pytest.mark.asyncio
    async def test_event_count_after_writes(
        self, event_store: PostgresEventStore, mock_pool: AsyncMock
    ) -> None:
        """Count query returns correct results after writes."""
        # Write some events
        for i in range(5):
            event = Event(
                event_type=EventType.BAR_ARRIVED,
                source="market_data",
                symbol="AAPL",
                payload={"index": i},
            )
            await event_store.write(event)

        # Set up count to return expected value
        mock_pool.fetchval.return_value = 5
        count = await event_store.count(
            event_type=EventType.BAR_ARRIVED,
            symbol="AAPL",
        )
        assert count == 5

        # Verify count query
        call_args = mock_pool.fetchval.call_args
        query = call_args[0][0]
        assert "COUNT(*)" in query
        assert "event_type = $1" in query
        assert "symbol = $2" in query


# ---------------------------------------------------------------------------
# Integration: EventWriter bridges engine signals to event store
# ---------------------------------------------------------------------------


class TestEventWriterIntegration:
    """Verify EventWriter correctly bridges event bus signals to event store."""

    @pytest.mark.asyncio
    async def test_event_writer_persists_signal_from_engine(self) -> None:
        """EventWriter receives a signal event and writes it to the store."""
        mock_store = AsyncMock()
        mock_store.write = AsyncMock(return_value=1)

        mock_bus = AsyncMock()
        mock_bus.subscribe = AsyncMock()

        writer = EventWriter(mock_bus, mock_store, streams=[SIGNALS_STREAM])

        # Simulate a signal event arriving
        signal_event = Event(
            event_type=EventType.SIGNAL_GENERATED,
            source="strategy_engine",
            symbol="AAPL",
            strategy_id="sma_crossover",
            payload={
                "signal_type": "ENTRY_LONG",
                "quantity": 10,
                "price": "150.00",
            },
        )

        await writer._handle_event(signal_event)

        mock_store.write.assert_awaited_once_with(signal_event)
        assert writer.events_written == 1
        assert writer.events_failed == 0

    @pytest.mark.asyncio
    async def test_event_writer_handles_store_failure_gracefully(self) -> None:
        """EventWriter tracks failures when store write raises."""
        mock_store = AsyncMock()
        mock_store.write = AsyncMock(side_effect=OSError("DB down"))

        mock_bus = AsyncMock()
        mock_bus.subscribe = AsyncMock()

        writer = EventWriter(mock_bus, mock_store, streams=[SIGNALS_STREAM])

        signal_event = Event(
            event_type=EventType.SIGNAL_GENERATED,
            source="strategy_engine",
            symbol="AAPL",
            payload={"signal_type": "ENTRY_LONG"},
        )

        with pytest.raises(OSError):
            await writer._handle_event(signal_event)

        assert writer.events_written == 0
        assert writer.events_failed == 1
