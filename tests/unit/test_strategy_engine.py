"""Unit tests for the Strategy Engine (Plugin Host)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from algo_trading.shared.models import Bar, Event, EventType, Quote, Timeframe
from algo_trading.strategy.base import Strategy
from algo_trading.strategy.engine import (
    MARKET_DATA_STREAM,
    ORDERS_STREAM,
    SIGNALS_STREAM,
    StrategyEngine,
)
from algo_trading.strategy.models import (
    PositionInfo,
    Signal,
    SignalType,
    StrategyContext,
    StrategyPluginConfig,
)

# ---------------------------------------------------------------------------
# Test strategies (used as plugins)
# ---------------------------------------------------------------------------


class TrackingStrategy(Strategy):
    """Strategy that tracks all calls for testing."""

    def __init__(self, config: StrategyPluginConfig) -> None:
        super().__init__(config)
        self.started = False
        self.stopped = False
        self.bars: list[tuple[str, Bar]] = []
        self.ticks: list[tuple[str, Quote]] = []
        self.fills: list[tuple[str, Decimal, int, str]] = []
        self.start_context: StrategyContext | None = None
        # Public state attribute for serialization testing
        self.trade_count = 0

    def on_start(self, context: StrategyContext) -> list[Signal]:
        self.started = True
        self.start_context = context
        return []

    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]:
        self.bars.append((symbol, bar))
        self.trade_count += 1
        return []

    def on_tick(self, symbol: str, quote: Quote) -> list[Signal]:
        self.ticks.append((symbol, quote))
        return []

    def on_fill(
        self,
        symbol: str,
        fill_price: Decimal,
        fill_quantity: int,
        signal_id: str,
    ) -> list[Signal]:
        self.fills.append((symbol, fill_price, fill_quantity, signal_id))
        return []

    def on_stop(self) -> list[Signal]:
        self.stopped = True
        return []


class SignalEmittingStrategy(Strategy):
    """Strategy that emits signals on every bar."""

    def on_start(self, context: StrategyContext) -> list[Signal]:
        return []

    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]:
        return [
            Signal(
                signal_type=SignalType.ENTRY_LONG,
                symbol=symbol,
                quantity=10,
                price=bar.close,
                stop_loss=bar.close - Decimal("5.00"),
                take_profit=bar.close + Decimal("10.00"),
                reason=f"Test entry on {symbol}",
                strategy_id=self.strategy_id,
            )
        ]

    def on_tick(self, symbol: str, quote: Quote) -> list[Signal]:
        return []

    def on_fill(
        self,
        symbol: str,
        fill_price: Decimal,
        fill_quantity: int,
        signal_id: str,
    ) -> list[Signal]:
        return []

    def on_stop(self) -> list[Signal]:
        return [
            Signal(
                signal_type=SignalType.EXIT,
                symbol=s,
                quantity=1,
                reason="End of day flatten",
                strategy_id=self.strategy_id,
            )
            for s in self.config.symbols
        ]


class StartupSignalStrategy(Strategy):
    """Strategy that emits a signal on start."""

    def on_start(self, context: StrategyContext) -> list[Signal]:
        return [
            Signal(
                signal_type=SignalType.EXIT,
                symbol=s,
                quantity=1,
                reason="Exit stale position on start",
                strategy_id=self.strategy_id,
            )
            for s in self.config.symbols
        ]

    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]:
        return []

    def on_tick(self, symbol: str, quote: Quote) -> list[Signal]:
        return []

    def on_fill(
        self,
        symbol: str,
        fill_price: Decimal,
        fill_quantity: int,
        signal_id: str,
    ) -> list[Signal]:
        return []

    def on_stop(self) -> list[Signal]:
        return []


class ErrorStrategy(Strategy):
    """Strategy that raises exceptions for error handling tests."""

    def on_start(self, context: StrategyContext) -> list[Signal]:
        msg = "Startup error"
        raise RuntimeError(msg)

    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]:
        msg = "Bar processing error"
        raise RuntimeError(msg)

    def on_tick(self, symbol: str, quote: Quote) -> list[Signal]:
        msg = "Tick processing error"
        raise RuntimeError(msg)

    def on_fill(
        self,
        symbol: str,
        fill_price: Decimal,
        fill_quantity: int,
        signal_id: str,
    ) -> list[Signal]:
        msg = "Fill processing error"
        raise RuntimeError(msg)

    def on_stop(self) -> list[Signal]:
        msg = "Stop error"
        raise RuntimeError(msg)


class FillSignalStrategy(Strategy):
    """Strategy that returns follow-up signals on fill."""

    def on_start(self, context: StrategyContext) -> list[Signal]:
        return []

    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]:
        return []

    def on_tick(self, symbol: str, quote: Quote) -> list[Signal]:
        return []

    def on_fill(
        self,
        symbol: str,
        fill_price: Decimal,
        fill_quantity: int,
        signal_id: str,
    ) -> list[Signal]:
        return [
            Signal(
                signal_type=SignalType.EXIT,
                symbol=symbol,
                quantity=fill_quantity,
                reason="Follow-up exit after fill",
                strategy_id=self.strategy_id,
            )
        ]

    def on_stop(self) -> list[Signal]:
        return []


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_bar(symbol: str = "AAPL", close: str = "150.00") -> Bar:
    close_d = Decimal(close)
    high = max(Decimal("151.00"), close_d)
    return Bar(
        symbol=symbol,
        timestamp=datetime(2024, 6, 1, 14, 30, tzinfo=UTC),
        open=Decimal("149.00"),
        high=high,
        low=Decimal("148.50"),
        close=close_d,
        volume=10000,
        timeframe=Timeframe.MIN_1,
    )


def _make_quote(symbol: str = "AAPL") -> Quote:
    return Quote(
        symbol=symbol,
        timestamp=datetime(2024, 6, 1, 14, 30, tzinfo=UTC),
        bid=Decimal("149.95"),
        ask=Decimal("150.05"),
        bid_size=100,
        ask_size=200,
    )


def _make_bar_event(symbol: str = "AAPL", close: str = "150.00") -> Event:
    close_d = Decimal(close)
    high = max(Decimal("151.00"), close_d)
    return Event(
        event_type=EventType.BAR_ARRIVED,
        source="market_data_handler",
        symbol=symbol,
        payload={
            "symbol": symbol,
            "timestamp": datetime(2024, 6, 1, 14, 30, tzinfo=UTC).isoformat(),
            "open": "149.00",
            "high": str(high),
            "low": "148.50",
            "close": close,
            "volume": 10000,
            "timeframe": "1m",
        },
    )


def _make_quote_event(symbol: str = "AAPL") -> Event:
    return Event(
        event_type=EventType.QUOTE_UPDATED,
        source="market_data_handler",
        symbol=symbol,
        payload={
            "symbol": symbol,
            "timestamp": datetime(2024, 6, 1, 14, 30, tzinfo=UTC).isoformat(),
            "bid": "149.95",
            "ask": "150.05",
            "bid_size": 100,
            "ask_size": 200,
        },
    )


def _make_fill_event(
    signal_id: str = "sig-1",
    strategy_id: str = "test_strat",
    symbol: str = "AAPL",
    fill_price: str = "150.25",
    fill_quantity: int = 10,
) -> Event:
    return Event(
        event_type=EventType.ORDER_FILLED,
        source="order_manager",
        symbol=symbol,
        payload={
            "signal_id": signal_id,
            "strategy_id": strategy_id,
            "symbol": symbol,
            "fill_price": fill_price,
            "fill_quantity": fill_quantity,
        },
    )


def _make_mock_event_bus() -> AsyncMock:
    """Create a mock event bus with async methods."""
    bus = AsyncMock()
    bus.subscribe = AsyncMock()
    bus.publish = AsyncMock(return_value="msg-1")
    return bus


@pytest.fixture(autouse=True)
def _isolate_state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure every test uses a unique state dir so tests don't share state."""
    import algo_trading.strategy.engine as engine_mod

    monkeypatch.setattr(engine_mod, "_DEFAULT_STATE_DIR", tmp_path / "strategy_state")


def _tracking_strategy_config() -> dict[str, dict[str, Any]]:
    return {
        "test_strat": {
            "class": f"{TrackingStrategy.__module__}.TrackingStrategy",
            "symbols": ["AAPL", "MSFT"],
            "timeframe": "1m",
            "parameters": {"window": 20},
        }
    }


def _signal_strategy_config() -> dict[str, dict[str, Any]]:
    return {
        "signal_strat": {
            "class": f"{SignalEmittingStrategy.__module__}.SignalEmittingStrategy",
            "symbols": ["AAPL"],
            "timeframe": "1m",
            "parameters": {},
        }
    }


def _error_strategy_config() -> dict[str, dict[str, Any]]:
    return {
        "error_strat": {
            "class": f"{ErrorStrategy.__module__}.ErrorStrategy",
            "symbols": ["AAPL"],
            "timeframe": "1m",
            "parameters": {},
        }
    }


# ---------------------------------------------------------------------------
# Tests: Strategy Loading
# ---------------------------------------------------------------------------


class TestStrategyLoading:
    """Tests for strategy discovery and instantiation."""

    @pytest.mark.asyncio
    async def test_load_single_strategy(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        assert engine.strategy_count == 1
        assert "test_strat" in engine.strategies
        strategy = engine.strategies["test_strat"]
        assert isinstance(strategy, TrackingStrategy)
        assert strategy.config.symbols == ["AAPL", "MSFT"]

        await engine.stop()

    @pytest.mark.asyncio
    async def test_load_multiple_strategies(self) -> None:
        config = {
            **_tracking_strategy_config(),
            **_signal_strategy_config(),
        }
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, config)
        await engine.start()

        assert engine.strategy_count == 2
        assert "test_strat" in engine.strategies
        assert "signal_strat" in engine.strategies

        await engine.stop()

    @pytest.mark.asyncio
    async def test_max_concurrent_strategies_enforced(self) -> None:
        config = {
            f"strat_{i}": {
                "class": f"{TrackingStrategy.__module__}.TrackingStrategy",
                "symbols": ["AAPL"],
                "timeframe": "1m",
                "parameters": {},
            }
            for i in range(10)
        }
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, config, max_concurrent_strategies=3)
        await engine.start()

        assert engine.strategy_count == 3

        await engine.stop()

    @pytest.mark.asyncio
    async def test_invalid_class_path_skipped(self) -> None:
        config = {
            "bad_strat": {
                "class": "nonexistent.module.BadStrategy",
                "symbols": ["AAPL"],
                "timeframe": "1m",
                "parameters": {},
            },
            **_tracking_strategy_config(),
        }
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, config)
        await engine.start()

        # The bad strategy is skipped, the good one loads
        assert engine.strategy_count == 1
        assert "test_strat" in engine.strategies

        await engine.stop()

    @pytest.mark.asyncio
    async def test_no_strategies_configured(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, {})
        await engine.start()

        assert engine.strategy_count == 0
        assert engine.is_running

        await engine.stop()

    def test_resolve_class_invalid_path(self) -> None:
        with pytest.raises(ValueError, match="Invalid class path"):
            StrategyEngine._resolve_class("NoModule")

    def test_resolve_class_not_strategy_subclass(self) -> None:
        with pytest.raises(TypeError, match="not a Strategy subclass"):
            StrategyEngine._resolve_class("builtins.int")


# ---------------------------------------------------------------------------
# Tests: Data Routing
# ---------------------------------------------------------------------------


class TestDataRouting:
    """Tests for routing market data events to strategies."""

    @pytest.mark.asyncio
    async def test_bar_routed_to_matching_strategy(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        event = _make_bar_event("AAPL")
        await engine._handle_market_data_event(event)

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        assert len(strat.bars) == 1
        assert strat.bars[0][0] == "AAPL"

        await engine.stop()

    @pytest.mark.asyncio
    async def test_quote_routed_to_matching_strategy(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        event = _make_quote_event("AAPL")
        await engine._handle_market_data_event(event)

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        assert len(strat.ticks) == 1
        assert strat.ticks[0][0] == "AAPL"

        await engine.stop()

    @pytest.mark.asyncio
    async def test_bar_not_routed_to_non_matching_strategy(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        # TSLA not in the strategy's symbol list
        event = _make_bar_event("TSLA")
        await engine._handle_market_data_event(event)

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        assert len(strat.bars) == 0

        await engine.stop()

    @pytest.mark.asyncio
    async def test_bar_routed_to_multiple_strategies(self) -> None:
        config = {
            "strat_a": {
                "class": f"{TrackingStrategy.__module__}.TrackingStrategy",
                "symbols": ["AAPL"],
                "timeframe": "1m",
                "parameters": {},
            },
            "strat_b": {
                "class": f"{TrackingStrategy.__module__}.TrackingStrategy",
                "symbols": ["AAPL", "MSFT"],
                "timeframe": "1m",
                "parameters": {},
            },
        }
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, config)
        await engine.start()

        event = _make_bar_event("AAPL")
        await engine._handle_market_data_event(event)

        strat_a = engine.strategies["strat_a"]
        strat_b = engine.strategies["strat_b"]
        assert isinstance(strat_a, TrackingStrategy)
        assert isinstance(strat_b, TrackingStrategy)
        assert len(strat_a.bars) == 1
        assert len(strat_b.bars) == 1

        await engine.stop()

    @pytest.mark.asyncio
    async def test_symbol_routing_table(self) -> None:
        config = {
            "strat_a": {
                "class": f"{TrackingStrategy.__module__}.TrackingStrategy",
                "symbols": ["AAPL"],
                "timeframe": "1m",
                "parameters": {},
            },
            "strat_b": {
                "class": f"{TrackingStrategy.__module__}.TrackingStrategy",
                "symbols": ["AAPL", "MSFT"],
                "timeframe": "1m",
                "parameters": {},
            },
        }
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, config)
        await engine.start()

        routing = engine.symbol_routing
        assert "AAPL" in routing
        assert len(routing["AAPL"]) == 2
        assert "MSFT" in routing
        assert len(routing["MSFT"]) == 1

        await engine.stop()


# ---------------------------------------------------------------------------
# Tests: Strategy Lifecycle
# ---------------------------------------------------------------------------


class TestStrategyLifecycle:
    """Tests for on_start and on_stop lifecycle."""

    @pytest.mark.asyncio
    async def test_on_start_called_with_context(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())

        warmup = {"AAPL": [_make_bar("AAPL")]}
        positions = {"AAPL": PositionInfo(symbol="AAPL", quantity=50)}
        await engine.start(warmup_bars=warmup, positions=positions)

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        assert strat.started is True
        assert strat.start_context is not None
        assert len(strat.start_context.warmup_bars.get("AAPL", [])) == 1
        assert "AAPL" in strat.start_context.positions

        await engine.stop()

    @pytest.mark.asyncio
    async def test_on_start_filters_warmup_to_strategy_symbols(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())

        # Provide warmup for AAPL (subscribed) and TSLA (not subscribed)
        warmup = {
            "AAPL": [_make_bar("AAPL")],
            "TSLA": [_make_bar("TSLA")],
        }
        await engine.start(warmup_bars=warmup)

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        ctx = strat.start_context
        assert ctx is not None
        assert "AAPL" in ctx.warmup_bars
        assert "TSLA" not in ctx.warmup_bars

        await engine.stop()

    @pytest.mark.asyncio
    async def test_on_start_signals_published(self) -> None:
        config = {
            "startup_strat": {
                "class": f"{StartupSignalStrategy.__module__}.StartupSignalStrategy",
                "symbols": ["AAPL"],
                "timeframe": "1m",
                "parameters": {},
            }
        }
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, config)
        signals = await engine.start()

        assert len(signals) == 1
        assert signals[0].signal_type == SignalType.EXIT
        assert signals[0].symbol == "AAPL"

        # Verify signal was published to event bus
        publish_calls = [
            call for call in bus.publish.call_args_list if call[0][0] == SIGNALS_STREAM
        ]
        assert len(publish_calls) == 1

        await engine.stop()

    @pytest.mark.asyncio
    async def test_on_stop_called_for_all_strategies(self) -> None:
        config = {
            "strat_a": {
                "class": f"{TrackingStrategy.__module__}.TrackingStrategy",
                "symbols": ["AAPL"],
                "timeframe": "1m",
                "parameters": {},
            },
            "strat_b": {
                "class": f"{TrackingStrategy.__module__}.TrackingStrategy",
                "symbols": ["MSFT"],
                "timeframe": "1m",
                "parameters": {},
            },
        }
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, config)
        await engine.start()

        # Capture strategies before stop clears them
        strat_a = engine.strategies["strat_a"]
        strat_b = engine.strategies["strat_b"]

        await engine.stop()

        assert isinstance(strat_a, TrackingStrategy)
        assert isinstance(strat_b, TrackingStrategy)
        assert strat_a.stopped is True
        assert strat_b.stopped is True

    @pytest.mark.asyncio
    async def test_on_stop_exit_signals_published(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _signal_strategy_config())
        await engine.start()

        signals = await engine.stop()

        assert len(signals) == 1
        assert signals[0].signal_type == SignalType.EXIT

    @pytest.mark.asyncio
    async def test_double_start_is_noop(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()
        signals = await engine.start()

        assert signals == []
        assert engine.strategy_count == 1

        await engine.stop()

    @pytest.mark.asyncio
    async def test_double_stop_is_noop(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()
        await engine.stop()
        signals = await engine.stop()

        assert signals == []


# ---------------------------------------------------------------------------
# Tests: Signal Publishing
# ---------------------------------------------------------------------------


class TestSignalPublishing:
    """Tests for signal collection and publishing."""

    @pytest.mark.asyncio
    async def test_bar_signals_published(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _signal_strategy_config())
        await engine.start()

        event = _make_bar_event("AAPL")
        await engine._handle_market_data_event(event)

        # Find publish calls to signals stream
        signal_publishes = [
            call for call in bus.publish.call_args_list if call[0][0] == SIGNALS_STREAM
        ]
        assert len(signal_publishes) == 1

        published_event = signal_publishes[0][0][1]
        assert published_event.event_type == EventType.SIGNAL_GENERATED
        assert published_event.symbol == "AAPL"
        assert published_event.strategy_id == "signal_strat"
        assert published_event.payload["signal_type"] == "ENTRY_LONG"
        assert published_event.payload["quantity"] == 10

        await engine.stop()

    @pytest.mark.asyncio
    async def test_signal_payload_contains_all_fields(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _signal_strategy_config())
        await engine.start()

        event = _make_bar_event("AAPL", "150.00")
        await engine._handle_market_data_event(event)

        signal_publishes = [
            call for call in bus.publish.call_args_list if call[0][0] == SIGNALS_STREAM
        ]
        payload = signal_publishes[0][0][1].payload

        assert "signal_id" in payload
        assert payload["signal_type"] == "ENTRY_LONG"
        assert payload["symbol"] == "AAPL"
        assert payload["quantity"] == 10
        assert payload["price"] == "150.00"
        assert payload["stop_loss"] == "145.00"
        assert payload["take_profit"] == "160.00"
        assert "reason" in payload
        assert payload["urgency"] == "NORMAL"
        assert payload["strategy_id"] == "signal_strat"
        assert "timestamp" in payload
        assert "metadata" in payload

        await engine.stop()


# ---------------------------------------------------------------------------
# Tests: Fill Routing
# ---------------------------------------------------------------------------


class TestFillRouting:
    """Tests for routing fill events back to strategies."""

    @pytest.mark.asyncio
    async def test_fill_routed_to_originating_strategy(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        # First generate a signal to establish signal→strategy mapping
        # Manually register a mapping
        engine._signal_to_strategy["sig-abc"] = "test_strat"

        fill_event = _make_fill_event(
            signal_id="sig-abc",
            strategy_id="test_strat",
            symbol="AAPL",
            fill_price="150.25",
            fill_quantity=10,
        )
        await engine._handle_order_event(fill_event)

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        assert len(strat.fills) == 1
        assert strat.fills[0] == ("AAPL", Decimal("150.25"), 10, "sig-abc")

        await engine.stop()

    @pytest.mark.asyncio
    async def test_fill_routed_via_strategy_id_fallback(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        # No signal_to_strategy mapping, but strategy_id in payload
        fill_event = _make_fill_event(
            signal_id="unknown-sig",
            strategy_id="test_strat",
            symbol="AAPL",
        )
        await engine._handle_order_event(fill_event)

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        assert len(strat.fills) == 1

        await engine.stop()

    @pytest.mark.asyncio
    async def test_fill_follow_up_signals_published(self) -> None:
        config = {
            "fill_strat": {
                "class": f"{FillSignalStrategy.__module__}.FillSignalStrategy",
                "symbols": ["AAPL"],
                "timeframe": "1m",
                "parameters": {},
            }
        }
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, config)
        await engine.start()

        engine._signal_to_strategy["sig-1"] = "fill_strat"

        fill_event = _make_fill_event(signal_id="sig-1", strategy_id="fill_strat")
        await engine._handle_order_event(fill_event)

        signal_publishes = [
            call for call in bus.publish.call_args_list if call[0][0] == SIGNALS_STREAM
        ]
        assert len(signal_publishes) == 1
        assert signal_publishes[0][0][1].payload["signal_type"] == "EXIT"

        await engine.stop()

    @pytest.mark.asyncio
    async def test_fill_ignored_for_unknown_strategy(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        fill_event = _make_fill_event(
            signal_id="unknown",
            strategy_id="nonexistent",
        )
        # Should not raise
        await engine._handle_order_event(fill_event)

        await engine.stop()

    @pytest.mark.asyncio
    async def test_non_fill_order_events_ignored(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        # ORDER_SUBMITTED should be ignored
        event = Event(
            event_type=EventType.ORDER_SUBMITTED,
            source="order_manager",
            payload={"signal_id": "sig-1", "strategy_id": "test_strat"},
        )
        await engine._handle_order_event(event)

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        assert len(strat.fills) == 0

        await engine.stop()


# ---------------------------------------------------------------------------
# Tests: Error Handling
# ---------------------------------------------------------------------------


class TestErrorHandling:
    """Tests that strategy errors don't crash the engine."""

    @pytest.mark.asyncio
    async def test_strategy_on_start_error_does_not_crash(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _error_strategy_config())
        # Should not raise
        signals = await engine.start()
        assert signals == []
        assert engine.is_running

        await engine.stop()

    @pytest.mark.asyncio
    async def test_strategy_on_bar_error_does_not_crash(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _error_strategy_config())
        await engine.start()

        event = _make_bar_event("AAPL")
        # Should not raise
        await engine._handle_market_data_event(event)

        await engine.stop()

    @pytest.mark.asyncio
    async def test_strategy_on_stop_error_does_not_crash(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _error_strategy_config())
        await engine.start()
        # Should not raise
        signals = await engine.stop()
        assert signals == []

    @pytest.mark.asyncio
    async def test_malformed_bar_payload_handled(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        event = Event(
            event_type=EventType.BAR_ARRIVED,
            source="market_data_handler",
            symbol="AAPL",
            payload={"bad": "data"},
        )
        # Should not raise
        await engine._handle_market_data_event(event)

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        assert len(strat.bars) == 0

        await engine.stop()

    @pytest.mark.asyncio
    async def test_malformed_quote_payload_handled(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        event = Event(
            event_type=EventType.QUOTE_UPDATED,
            source="market_data_handler",
            symbol="AAPL",
            payload={"bad": "data"},
        )
        await engine._handle_market_data_event(event)

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        assert len(strat.ticks) == 0

        await engine.stop()


# ---------------------------------------------------------------------------
# Tests: Event Bus Subscriptions
# ---------------------------------------------------------------------------


class TestEventBusIntegration:
    """Tests for event bus subscription wiring."""

    @pytest.mark.asyncio
    async def test_subscribes_to_market_data_and_orders(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        subscribe_calls = bus.subscribe.call_args_list
        streams = [call[0][0] for call in subscribe_calls]

        assert MARKET_DATA_STREAM in streams
        assert ORDERS_STREAM in streams

        await engine.stop()

    @pytest.mark.asyncio
    async def test_events_not_processed_when_stopped(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)

        await engine.stop()

        # Events after stop should be ignored
        event = _make_bar_event("AAPL")
        await engine._handle_market_data_event(event)
        assert len(strat.bars) == 0


# ---------------------------------------------------------------------------
# Tests: State Serialization
# ---------------------------------------------------------------------------


class TestStateSerialization:
    """Tests for strategy state save/restore."""

    @pytest.mark.asyncio
    async def test_state_saved_on_stop(self, tmp_path: Path) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(
            bus,
            _tracking_strategy_config(),
            state_dir=tmp_path,
        )
        await engine.start()

        # Modify strategy state
        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        strat.trade_count = 42

        await engine.stop()

        state_file = tmp_path / "test_strat.json"
        assert state_file.exists()
        state = json.loads(state_file.read_text())
        assert state["trade_count"] == 42
        assert state["_strategy_id"] == "test_strat"

    @pytest.mark.asyncio
    async def test_state_restored_on_start(self, tmp_path: Path) -> None:
        # Create a saved state file
        state_file = tmp_path / "test_strat.json"
        state_file.write_text(
            json.dumps(
                {
                    "_strategy_id": "test_strat",
                    "_saved_at": "2024-06-01T00:00:00+00:00",
                    "trade_count": 99,
                }
            )
        )

        bus = _make_mock_event_bus()
        engine = StrategyEngine(
            bus,
            _tracking_strategy_config(),
            state_dir=tmp_path,
        )
        await engine.start()

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        assert strat.trade_count == 99

        await engine.stop()

    @pytest.mark.asyncio
    async def test_state_mismatched_id_not_restored(self, tmp_path: Path) -> None:
        state_file = tmp_path / "test_strat.json"
        state_file.write_text(
            json.dumps(
                {
                    "_strategy_id": "wrong_strat",
                    "trade_count": 99,
                }
            )
        )

        bus = _make_mock_event_bus()
        engine = StrategyEngine(
            bus,
            _tracking_strategy_config(),
            state_dir=tmp_path,
        )
        await engine.start()

        strat = engine.strategies["test_strat"]
        assert isinstance(strat, TrackingStrategy)
        assert strat.trade_count == 0  # Not restored

        await engine.stop()

    @pytest.mark.asyncio
    async def test_missing_state_file_is_fine(self, tmp_path: Path) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(
            bus,
            _tracking_strategy_config(),
            state_dir=tmp_path,
        )
        # Should not raise
        await engine.start()
        assert engine.strategy_count == 1

        await engine.stop()


# ---------------------------------------------------------------------------
# Tests: Payload Parsing
# ---------------------------------------------------------------------------


class TestPayloadParsing:
    """Tests for parsing event payloads back to domain models."""

    def test_parse_bar_valid(self) -> None:
        payload = {
            "symbol": "AAPL",
            "timestamp": "2024-06-01T14:30:00+00:00",
            "open": "149.00",
            "high": "151.00",
            "low": "148.50",
            "close": "150.00",
            "volume": 10000,
            "timeframe": "1m",
        }
        bar = StrategyEngine._parse_bar(payload)
        assert bar is not None
        assert bar.symbol == "AAPL"
        assert bar.close == Decimal("150.00")
        assert bar.timeframe == Timeframe.MIN_1

    def test_parse_bar_invalid_returns_none(self) -> None:
        bar = StrategyEngine._parse_bar({"bad": "data"})
        assert bar is None

    def test_parse_quote_valid(self) -> None:
        payload = {
            "symbol": "AAPL",
            "timestamp": "2024-06-01T14:30:00+00:00",
            "bid": "149.95",
            "ask": "150.05",
            "bid_size": 100,
            "ask_size": 200,
        }
        quote = StrategyEngine._parse_quote(payload)
        assert quote is not None
        assert quote.symbol == "AAPL"
        assert quote.bid == Decimal("149.95")

    def test_parse_quote_invalid_returns_none(self) -> None:
        quote = StrategyEngine._parse_quote({"bad": "data"})
        assert quote is None


# ---------------------------------------------------------------------------
# Tests: Properties
# ---------------------------------------------------------------------------


class TestEngineProperties:
    """Tests for engine property accessors."""

    @pytest.mark.asyncio
    async def test_is_running(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())

        assert not engine.is_running
        await engine.start()
        assert engine.is_running
        await engine.stop()
        assert not engine.is_running

    @pytest.mark.asyncio
    async def test_strategy_count(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())

        assert engine.strategy_count == 0
        await engine.start()
        assert engine.strategy_count == 1
        await engine.stop()
        assert engine.strategy_count == 0

    @pytest.mark.asyncio
    async def test_strategies_returns_copy(self) -> None:
        bus = _make_mock_event_bus()
        engine = StrategyEngine(bus, _tracking_strategy_config())
        await engine.start()

        strats = engine.strategies
        strats["injected"] = MagicMock()  # type: ignore[assignment]
        assert "injected" not in engine.strategies

        await engine.stop()
