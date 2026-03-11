"""Unit tests for the Strategy abstract base class."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from algo_trading.shared.models import Bar, Quote, Timeframe
from algo_trading.strategy.base import Strategy
from algo_trading.strategy.models import (
    PositionInfo,
    Signal,
    SignalType,
    StrategyContext,
    StrategyPluginConfig,
)

# ---------------------------------------------------------------------------
# Concrete test strategy
# ---------------------------------------------------------------------------


class DummyStrategy(Strategy):
    """Minimal concrete strategy for testing the ABC contract."""

    def __init__(self, config: StrategyPluginConfig) -> None:
        super().__init__(config)
        self.started = False
        self.stopped = False
        self.bars_received: list[tuple[str, Bar]] = []
        self.ticks_received: list[tuple[str, Quote]] = []
        self.fills_received: list[tuple[str, Decimal, int, str]] = []

    def on_start(self, context: StrategyContext) -> list[Signal]:
        self.started = True
        self._warmup_bars = context.warmup_bars
        return []

    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]:
        self.bars_received.append((symbol, bar))
        return []

    def on_tick(self, symbol: str, quote: Quote) -> list[Signal]:
        self.ticks_received.append((symbol, quote))
        return []

    def on_fill(
        self,
        symbol: str,
        fill_price: Decimal,
        fill_quantity: int,
        signal_id: str,
    ) -> list[Signal]:
        self.fills_received.append((symbol, fill_price, fill_quantity, signal_id))
        return []

    def on_stop(self) -> list[Signal]:
        self.stopped = True
        return []


class SignalEmittingStrategy(Strategy):
    """Strategy that emits signals for testing the return contract."""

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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_config(**overrides: object) -> StrategyPluginConfig:
    defaults: dict[str, object] = {
        "name": "test_strategy",
        "symbols": ["AAPL"],
    }
    defaults.update(overrides)
    return StrategyPluginConfig(**defaults)  # type: ignore[arg-type]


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


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestStrategyABC:
    """Tests for the Strategy abstract base class."""

    def test_cannot_instantiate_abc(self) -> None:
        """Strategy itself is abstract and cannot be instantiated."""
        with pytest.raises(TypeError):
            Strategy(_make_config())  # type: ignore[abstract]

    def test_strategy_id_from_config_name(self) -> None:
        strat = DummyStrategy(_make_config(name="my_strat"))
        assert strat.strategy_id == "my_strat"

    def test_config_accessible(self) -> None:
        cfg = _make_config(name="test", symbols=["AAPL", "MSFT"])
        strat = DummyStrategy(cfg)
        assert strat.config is cfg
        assert strat.config.symbols == ["AAPL", "MSFT"]


class TestStrategyLifecycle:
    """Tests for the strategy lifecycle (start → bars/ticks/fills → stop)."""

    def test_on_start_receives_context(self) -> None:
        strat = DummyStrategy(_make_config())
        ctx = StrategyContext(
            config=strat.config,
            warmup_bars={"AAPL": [_make_bar()]},
            positions={"AAPL": PositionInfo(symbol="AAPL", quantity=50)},
        )
        signals = strat.on_start(ctx)
        assert strat.started is True
        assert signals == []
        assert len(strat._warmup_bars["AAPL"]) == 1

    def test_on_bar_receives_data(self) -> None:
        strat = DummyStrategy(_make_config())
        bar = _make_bar("AAPL", "152.00")
        signals = strat.on_bar("AAPL", bar)
        assert signals == []
        assert len(strat.bars_received) == 1
        assert strat.bars_received[0] == ("AAPL", bar)

    def test_on_tick_receives_data(self) -> None:
        strat = DummyStrategy(_make_config())
        quote = _make_quote("AAPL")
        signals = strat.on_tick("AAPL", quote)
        assert signals == []
        assert len(strat.ticks_received) == 1
        assert strat.ticks_received[0] == ("AAPL", quote)

    def test_on_fill_receives_data(self) -> None:
        strat = DummyStrategy(_make_config())
        signals = strat.on_fill("AAPL", Decimal("150.25"), 10, "sig-123")
        assert signals == []
        assert len(strat.fills_received) == 1
        assert strat.fills_received[0] == ("AAPL", Decimal("150.25"), 10, "sig-123")

    def test_on_stop(self) -> None:
        strat = DummyStrategy(_make_config())
        signals = strat.on_stop()
        assert strat.stopped is True
        assert signals == []

    def test_full_lifecycle(self) -> None:
        """Run through the complete strategy lifecycle."""
        strat = DummyStrategy(_make_config(symbols=["AAPL"]))

        # Start
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)
        assert strat.started

        # Receive bars and ticks
        strat.on_bar("AAPL", _make_bar())
        strat.on_tick("AAPL", _make_quote())
        strat.on_fill("AAPL", Decimal("150.00"), 10, "sig-1")

        assert len(strat.bars_received) == 1
        assert len(strat.ticks_received) == 1
        assert len(strat.fills_received) == 1

        # Stop
        strat.on_stop()
        assert strat.stopped


class TestSignalEmission:
    """Tests that strategies correctly return Signal objects."""

    def test_on_bar_emits_signal(self) -> None:
        strat = SignalEmittingStrategy(_make_config())
        bar = _make_bar("AAPL", "150.00")
        signals = strat.on_bar("AAPL", bar)

        assert len(signals) == 1
        sig = signals[0]
        assert sig.signal_type == SignalType.ENTRY_LONG
        assert sig.symbol == "AAPL"
        assert sig.quantity == 10
        assert sig.price == Decimal("150.00")
        assert sig.stop_loss == Decimal("145.00")
        assert sig.take_profit == Decimal("160.00")
        assert sig.strategy_id == "test_strategy"

    def test_on_stop_emits_exit_signals(self) -> None:
        strat = SignalEmittingStrategy(_make_config(symbols=["AAPL", "MSFT"]))
        signals = strat.on_stop()

        assert len(signals) == 2
        symbols = {s.symbol for s in signals}
        assert symbols == {"AAPL", "MSFT"}
        for sig in signals:
            assert sig.signal_type == SignalType.EXIT
