"""Unit tests for the MarketDataHandler.

These tests mock the Alpaca SDK clients and event bus to verify
handler logic without live connections.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from algo_trading.config.models import (
    AlpacaConfig,
    BrokerConfig,
    Settings,
    SymbolsConfig,
)
from algo_trading.market_data.handler import (
    MARKET_DATA_STREAM,
    MarketDataHandler,
)
from algo_trading.shared.models import EventType

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

NOW = datetime(2026, 3, 11, 14, 30, 0, tzinfo=UTC)


@pytest.fixture()
def alpaca_config() -> AlpacaConfig:
    return AlpacaConfig(
        api_key_env="ALPACA_API_KEY",
        api_secret_env="ALPACA_API_SECRET",  # noqa: S106
        base_url="https://paper-api.alpaca.markets",
        data_feed="iex",
    )


@pytest.fixture()
def settings(alpaca_config: AlpacaConfig) -> Settings:
    return Settings(
        symbols=SymbolsConfig(watchlist=["AAPL", "MSFT"]),
        broker=BrokerConfig(alpaca=alpaca_config),
    )


@pytest.fixture()
def mock_event_bus() -> AsyncMock:
    bus = AsyncMock()
    bus.publish = AsyncMock(return_value="msg-001")
    return bus


@pytest.fixture()
def handler(settings: Settings, mock_event_bus: AsyncMock) -> MarketDataHandler:
    return MarketDataHandler(settings, mock_event_bus, stale_threshold_seconds=5)


# ---------------------------------------------------------------------------
# Construction & properties
# ---------------------------------------------------------------------------


class TestConstruction:
    def test_initial_state(self, handler: MarketDataHandler) -> None:
        assert not handler.is_running
        assert not handler.is_connected
        assert handler.subscribed_symbols == ["AAPL", "MSFT"]
        assert handler.halted_symbols == set()
        assert handler.heartbeats == {}

    def test_symbols_uppercased(self, mock_event_bus: AsyncMock) -> None:
        settings = Settings(
            symbols=SymbolsConfig(watchlist=["aapl", "msft"]),
        )
        h = MarketDataHandler(settings, mock_event_bus)
        assert h.subscribed_symbols == ["AAPL", "MSFT"]


# ---------------------------------------------------------------------------
# Alpaca callback handlers
# ---------------------------------------------------------------------------


class TestCallbacks:
    @pytest.mark.asyncio()
    async def test_on_alpaca_bar_publishes_event(
        self, handler: MarketDataHandler, mock_event_bus: AsyncMock
    ) -> None:
        alpaca_bar = SimpleNamespace(
            symbol="AAPL",
            timestamp=NOW,
            open=150.0,
            high=155.0,
            low=149.0,
            close=153.0,
            volume=1_000_000,
        )

        await handler._on_alpaca_bar(alpaca_bar)

        mock_event_bus.publish.assert_awaited_once()
        call_args = mock_event_bus.publish.call_args
        assert call_args[0][0] == MARKET_DATA_STREAM
        event = call_args[0][1]
        assert event.event_type == EventType.BAR_ARRIVED
        assert event.symbol == "AAPL"
        assert event.payload["volume"] == 1_000_000

    @pytest.mark.asyncio()
    async def test_on_alpaca_quote_publishes_event(
        self, handler: MarketDataHandler, mock_event_bus: AsyncMock
    ) -> None:
        alpaca_quote = SimpleNamespace(
            symbol="MSFT",
            timestamp=NOW,
            bid_price=300.0,
            ask_price=300.05,
            bid_size=100,
            ask_size=150,
        )

        await handler._on_alpaca_quote(alpaca_quote)

        mock_event_bus.publish.assert_awaited_once()
        event = mock_event_bus.publish.call_args[0][1]
        assert event.event_type == EventType.QUOTE_UPDATED
        assert event.symbol == "MSFT"

    @pytest.mark.asyncio()
    async def test_on_alpaca_trade_publishes_event(
        self, handler: MarketDataHandler, mock_event_bus: AsyncMock
    ) -> None:
        alpaca_trade = SimpleNamespace(
            symbol="AAPL",
            timestamp=NOW,
            price=152.55,
            size=50,
            exchange="V",
        )

        await handler._on_alpaca_trade(alpaca_trade)

        mock_event_bus.publish.assert_awaited_once()
        event = mock_event_bus.publish.call_args[0][1]
        assert event.event_type == EventType.TRADE_ARRIVED
        assert event.payload["size"] == 50

    @pytest.mark.asyncio()
    async def test_on_alpaca_bar_invalid_data_no_publish(
        self, handler: MarketDataHandler, mock_event_bus: AsyncMock
    ) -> None:
        """Invalid bar (future timestamp) should not publish."""
        future = datetime.now(tz=UTC) + timedelta(minutes=5)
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
        mock_event_bus.publish.assert_not_awaited()

    @pytest.mark.asyncio()
    async def test_on_trading_status_halt(
        self, handler: MarketDataHandler, mock_event_bus: AsyncMock
    ) -> None:
        status = SimpleNamespace(
            symbol="AAPL",
            status_code="H",
            status_message="Halted",
            reason_code="T1",
            reason_message="Regulatory halt",
        )

        await handler._on_trading_status(status)

        assert "AAPL" in handler.halted_symbols
        event = mock_event_bus.publish.call_args[0][1]
        assert event.event_type == EventType.TRADING_HALT

    @pytest.mark.asyncio()
    async def test_on_trading_status_resume(
        self, handler: MarketDataHandler, mock_event_bus: AsyncMock
    ) -> None:
        handler._halted_symbols.add("AAPL")

        status = SimpleNamespace(
            symbol="AAPL",
            status_code="Q",
            status_message="Resumed",
            reason_code="",
            reason_message="",
        )

        await handler._on_trading_status(status)

        assert "AAPL" not in handler.halted_symbols
        event = mock_event_bus.publish.call_args[0][1]
        assert event.event_type == EventType.TRADING_RESUME

    @pytest.mark.asyncio()
    async def test_on_trading_status_unknown_no_publish(
        self, handler: MarketDataHandler, mock_event_bus: AsyncMock
    ) -> None:
        status = SimpleNamespace(
            symbol="AAPL",
            status_code="X99",
            status_message="Unknown",
        )

        await handler._on_trading_status(status)
        mock_event_bus.publish.assert_not_awaited()


# ---------------------------------------------------------------------------
# Heartbeat tracking
# ---------------------------------------------------------------------------


class TestHeartbeat:
    @pytest.mark.asyncio()
    async def test_bar_updates_heartbeat(self, handler: MarketDataHandler) -> None:
        alpaca_bar = SimpleNamespace(
            symbol="AAPL",
            timestamp=NOW,
            open=150.0,
            high=155.0,
            low=149.0,
            close=153.0,
            volume=1000,
        )

        await handler._on_alpaca_bar(alpaca_bar)

        assert "AAPL" in handler.heartbeats
        assert isinstance(handler.heartbeats["AAPL"], datetime)


# ---------------------------------------------------------------------------
# Stale data monitor
# ---------------------------------------------------------------------------


class TestStaleDataMonitor:
    @pytest.mark.asyncio()
    async def test_stale_data_emits_event(
        self, handler: MarketDataHandler, mock_event_bus: AsyncMock
    ) -> None:
        """After threshold expires, a DataStale event should be published."""
        handler._running = True
        # Set heartbeat to past
        handler._heartbeats["AAPL"] = datetime.now(tz=UTC) - timedelta(seconds=10)

        # Run the monitor briefly
        task = asyncio.create_task(handler._stale_data_monitor())
        await asyncio.sleep(1.5)
        handler._running = False
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        # Should have published a DataStale event
        published = False
        for call in mock_event_bus.publish.call_args_list:
            event = call[0][1]
            if event.event_type == EventType.DATA_STALE and event.symbol == "AAPL":
                published = True
                break
        assert published, "Expected a DataStale event for AAPL"


# ---------------------------------------------------------------------------
# Subscription management
# ---------------------------------------------------------------------------


class TestSubscription:
    @pytest.mark.asyncio()
    async def test_subscribe_adds_symbols(self, handler: MarketDataHandler) -> None:
        handler._running = True
        handler._stream = MagicMock()
        handler._stream.subscribe_bars = MagicMock()
        handler._stream.subscribe_quotes = MagicMock()
        handler._stream.subscribe_trades = MagicMock()
        handler._stream.subscribe_trading_statuses = MagicMock()

        await handler.subscribe(["TSLA", "GOOG"])

        assert "TSLA" in handler.subscribed_symbols
        assert "GOOG" in handler.subscribed_symbols
        handler._stream.subscribe_bars.assert_called_once()

    @pytest.mark.asyncio()
    async def test_subscribe_deduplicates(self, handler: MarketDataHandler) -> None:
        handler._running = True
        handler._stream = MagicMock()
        handler._stream.subscribe_bars = MagicMock()
        handler._stream.subscribe_quotes = MagicMock()
        handler._stream.subscribe_trades = MagicMock()
        handler._stream.subscribe_trading_statuses = MagicMock()

        await handler.subscribe(["AAPL"])  # already in watchlist

        handler._stream.subscribe_bars.assert_not_called()

    @pytest.mark.asyncio()
    async def test_unsubscribe_removes_symbols(self, handler: MarketDataHandler) -> None:
        handler._running = True
        handler._stream = MagicMock()
        handler._stream.unsubscribe_bars = MagicMock()
        handler._stream.unsubscribe_quotes = MagicMock()
        handler._stream.unsubscribe_trades = MagicMock()
        handler._stream.unsubscribe_trading_statuses = MagicMock()

        handler._heartbeats["AAPL"] = NOW
        handler._halted_symbols.add("AAPL")

        await handler.unsubscribe(["AAPL"])

        assert "AAPL" not in handler.subscribed_symbols
        assert "AAPL" not in handler.heartbeats
        assert "AAPL" not in handler.halted_symbols

    @pytest.mark.asyncio()
    async def test_subscribe_noop_when_not_running(self, handler: MarketDataHandler) -> None:
        await handler.subscribe(["TSLA"])
        assert "TSLA" not in handler.subscribed_symbols


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------


class TestCredentials:
    def test_resolve_credentials_from_env(self, handler: MarketDataHandler) -> None:
        with patch.dict(
            "os.environ",
            {"ALPACA_API_KEY": "key123", "ALPACA_API_SECRET": "secret456"},
        ):
            key, secret = handler._resolve_credentials()
            assert key == "key123"
            assert secret == "secret456"  # noqa: S105

    def test_resolve_credentials_missing(self, handler: MarketDataHandler) -> None:
        with patch.dict("os.environ", {}, clear=True):
            key, secret = handler._resolve_credentials()
            assert key == ""
            assert secret == ""


# ---------------------------------------------------------------------------
# Stop lifecycle
# ---------------------------------------------------------------------------


class TestStop:
    @pytest.mark.asyncio()
    async def test_stop_when_not_running_is_noop(self, handler: MarketDataHandler) -> None:
        await handler.stop()  # should not raise
        assert not handler.is_running

    @pytest.mark.asyncio()
    async def test_stop_clears_state(self, handler: MarketDataHandler) -> None:
        handler._running = True
        handler._connected = True

        await handler.stop()

        assert not handler.is_running
        assert not handler.is_connected
        assert handler._stream is None
