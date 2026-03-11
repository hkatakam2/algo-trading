"""Unit tests for strategy models: Signal, StrategyPluginConfig, StrategyContext."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from algo_trading.shared.models import Bar, Timeframe
from algo_trading.strategy.models import (
    PositionInfo,
    Signal,
    SignalType,
    SignalUrgency,
    StrategyContext,
    StrategyPluginConfig,
)

# ---------------------------------------------------------------------------
# Signal Tests
# ---------------------------------------------------------------------------


class TestSignal:
    """Tests for the Signal Pydantic model."""

    def _make_signal(self, **overrides: object) -> Signal:
        defaults: dict[str, object] = {
            "signal_type": SignalType.ENTRY_LONG,
            "symbol": "AAPL",
            "quantity": 10,
            "reason": "SMA crossover",
            "strategy_id": "sma_crossover",
        }
        defaults.update(overrides)
        return Signal(**defaults)  # type: ignore[arg-type]

    def test_valid_signal_minimal(self) -> None:
        sig = self._make_signal()
        assert sig.signal_type == SignalType.ENTRY_LONG
        assert sig.symbol == "AAPL"
        assert sig.quantity == 10
        assert sig.reason == "SMA crossover"
        assert sig.strategy_id == "sma_crossover"
        assert sig.urgency == SignalUrgency.NORMAL
        assert sig.price is None
        assert sig.stop_loss is None
        assert sig.take_profit is None
        assert sig.metadata == {}
        assert sig.id  # auto-generated UUID
        assert sig.timestamp.tzinfo is not None

    def test_valid_signal_full(self) -> None:
        sig = self._make_signal(
            signal_type=SignalType.ENTRY_LONG,
            price=Decimal("150.00"),
            stop_loss=Decimal("145.00"),
            take_profit=Decimal("160.00"),
            urgency=SignalUrgency.HIGH,
            metadata={"sma_fast": 50.2, "sma_slow": 49.8},
        )
        assert sig.price == Decimal("150.00")
        assert sig.stop_loss == Decimal("145.00")
        assert sig.take_profit == Decimal("160.00")
        assert sig.urgency == SignalUrgency.HIGH
        assert sig.metadata["sma_fast"] == 50.2

    def test_symbol_uppercased(self) -> None:
        sig = self._make_signal(symbol="aapl")
        assert sig.symbol == "AAPL"

    def test_symbol_stripped(self) -> None:
        sig = self._make_signal(symbol="  MSFT  ")
        assert sig.symbol == "MSFT"

    def test_signal_is_frozen(self) -> None:
        sig = self._make_signal()
        with pytest.raises(ValidationError):
            sig.quantity = 20  # type: ignore[misc]

    def test_quantity_must_be_positive(self) -> None:
        with pytest.raises(ValidationError, match="quantity"):
            self._make_signal(quantity=0)

    def test_negative_quantity_rejected(self) -> None:
        with pytest.raises(ValidationError, match="quantity"):
            self._make_signal(quantity=-5)

    def test_empty_reason_rejected(self) -> None:
        with pytest.raises(ValidationError, match="reason"):
            self._make_signal(reason="")

    def test_empty_strategy_id_rejected(self) -> None:
        with pytest.raises(ValidationError, match="strategy_id"):
            self._make_signal(strategy_id="")

    def test_timestamp_must_be_utc(self) -> None:
        with pytest.raises(ValidationError, match="UTC"):
            self._make_signal(timestamp=datetime(2024, 1, 1))

    def test_all_signal_types(self) -> None:
        for st in SignalType:
            kwargs: dict[str, object] = {"signal_type": st}
            # For short entries, reverse the stop/take profit
            if st == SignalType.ENTRY_SHORT:
                kwargs.update(
                    price=Decimal("150.00"),
                    stop_loss=Decimal("155.00"),
                    take_profit=Decimal("140.00"),
                )
            sig = self._make_signal(**kwargs)
            assert sig.signal_type == st

    # -- Stop-loss / take-profit validation ----------------------------------

    def test_long_stop_loss_must_be_below_price(self) -> None:
        with pytest.raises(ValidationError, match="stop_loss"):
            self._make_signal(
                signal_type=SignalType.ENTRY_LONG,
                price=Decimal("100.00"),
                stop_loss=Decimal("105.00"),
            )

    def test_long_stop_loss_equal_to_price_rejected(self) -> None:
        with pytest.raises(ValidationError, match="stop_loss"):
            self._make_signal(
                signal_type=SignalType.ENTRY_LONG,
                price=Decimal("100.00"),
                stop_loss=Decimal("100.00"),
            )

    def test_long_take_profit_must_be_above_price(self) -> None:
        with pytest.raises(ValidationError, match="take_profit"):
            self._make_signal(
                signal_type=SignalType.ENTRY_LONG,
                price=Decimal("100.00"),
                take_profit=Decimal("95.00"),
            )

    def test_short_stop_loss_must_be_above_price(self) -> None:
        with pytest.raises(ValidationError, match="stop_loss"):
            self._make_signal(
                signal_type=SignalType.ENTRY_SHORT,
                price=Decimal("100.00"),
                stop_loss=Decimal("95.00"),
            )

    def test_short_take_profit_must_be_below_price(self) -> None:
        with pytest.raises(ValidationError, match="take_profit"):
            self._make_signal(
                signal_type=SignalType.ENTRY_SHORT,
                price=Decimal("100.00"),
                take_profit=Decimal("105.00"),
            )

    def test_exit_signal_no_stop_loss_validation(self) -> None:
        """EXIT signals don't validate stop_loss/take_profit against price."""
        sig = self._make_signal(
            signal_type=SignalType.EXIT,
            price=Decimal("100.00"),
            stop_loss=Decimal("105.00"),  # Would be invalid for LONG
        )
        assert sig.signal_type == SignalType.EXIT

    def test_scale_in_validates_like_long(self) -> None:
        with pytest.raises(ValidationError, match="stop_loss"):
            self._make_signal(
                signal_type=SignalType.SCALE_IN,
                price=Decimal("100.00"),
                stop_loss=Decimal("105.00"),
            )

    def test_no_price_skips_stop_loss_validation(self) -> None:
        """When price is None, stop_loss/take_profit are not validated."""
        sig = self._make_signal(
            signal_type=SignalType.ENTRY_LONG,
            price=None,
            stop_loss=Decimal("200.00"),
        )
        assert sig.stop_loss == Decimal("200.00")


# ---------------------------------------------------------------------------
# StrategyPluginConfig Tests
# ---------------------------------------------------------------------------


class TestStrategyPluginConfig:
    """Tests for the per-strategy plugin configuration model."""

    def test_valid_config(self) -> None:
        cfg = StrategyPluginConfig(
            name="sma_crossover",
            symbols=["AAPL", "MSFT"],
            timeframe=Timeframe.MIN_5,
            parameters={"fast_period": 10, "slow_period": 30},
        )
        assert cfg.name == "sma_crossover"
        assert cfg.symbols == ["AAPL", "MSFT"]
        assert cfg.timeframe == Timeframe.MIN_5
        assert cfg.parameters["fast_period"] == 10

    def test_symbols_uppercased(self) -> None:
        cfg = StrategyPluginConfig(name="test", symbols=["aapl", "msft"])
        assert cfg.symbols == ["AAPL", "MSFT"]

    def test_default_timeframe(self) -> None:
        cfg = StrategyPluginConfig(name="test", symbols=["AAPL"])
        assert cfg.timeframe == Timeframe.MIN_1

    def test_default_parameters(self) -> None:
        cfg = StrategyPluginConfig(name="test", symbols=["AAPL"])
        assert cfg.parameters == {}

    def test_empty_name_rejected(self) -> None:
        with pytest.raises(ValidationError, match="name"):
            StrategyPluginConfig(name="", symbols=["AAPL"])

    def test_empty_symbols_rejected(self) -> None:
        with pytest.raises(ValidationError, match="symbols"):
            StrategyPluginConfig(name="test", symbols=[])


# ---------------------------------------------------------------------------
# PositionInfo Tests
# ---------------------------------------------------------------------------


class TestPositionInfo:
    """Tests for the read-only position snapshot model."""

    def test_valid_position(self) -> None:
        pos = PositionInfo(
            symbol="AAPL",
            quantity=100,
            avg_entry_price=Decimal("150.00"),
            current_price=Decimal("155.00"),
            unrealized_pnl=Decimal("500.00"),
        )
        assert pos.symbol == "AAPL"
        assert pos.quantity == 100
        assert pos.unrealized_pnl == Decimal("500.00")

    def test_symbol_uppercased(self) -> None:
        pos = PositionInfo(symbol="aapl")
        assert pos.symbol == "AAPL"

    def test_frozen(self) -> None:
        pos = PositionInfo(symbol="AAPL")
        with pytest.raises(ValidationError):
            pos.quantity = 50  # type: ignore[misc]

    def test_defaults(self) -> None:
        pos = PositionInfo(symbol="AAPL")
        assert pos.quantity == 0
        assert pos.avg_entry_price == Decimal("0")
        assert pos.current_price == Decimal("0")
        assert pos.unrealized_pnl == Decimal("0")

    def test_negative_unrealized_pnl(self) -> None:
        pos = PositionInfo(symbol="AAPL", unrealized_pnl=Decimal("-250.00"))
        assert pos.unrealized_pnl == Decimal("-250.00")


# ---------------------------------------------------------------------------
# StrategyContext Tests
# ---------------------------------------------------------------------------


class TestStrategyContext:
    """Tests for the strategy startup context model."""

    def _make_bar(self, symbol: str = "AAPL", close: str = "150.00") -> Bar:
        return Bar(
            symbol=symbol,
            timestamp=datetime(2024, 6, 1, 14, 30, tzinfo=UTC),
            open=Decimal("149.00"),
            high=Decimal("151.00"),
            low=Decimal("148.50"),
            close=Decimal(close),
            volume=10000,
            timeframe=Timeframe.MIN_1,
        )

    def test_valid_context(self) -> None:
        cfg = StrategyPluginConfig(
            name="test_strategy",
            symbols=["AAPL"],
            parameters={"fast": 10},
        )
        ctx = StrategyContext(
            config=cfg,
            warmup_bars={"AAPL": [self._make_bar()]},
            positions={"AAPL": PositionInfo(symbol="AAPL", quantity=50)},
        )
        assert ctx.config.name == "test_strategy"
        assert len(ctx.warmup_bars["AAPL"]) == 1
        assert ctx.positions["AAPL"].quantity == 50

    def test_empty_warmup_and_positions(self) -> None:
        cfg = StrategyPluginConfig(name="test", symbols=["AAPL"])
        ctx = StrategyContext(config=cfg)
        assert ctx.warmup_bars == {}
        assert ctx.positions == {}

    def test_frozen(self) -> None:
        cfg = StrategyPluginConfig(name="test", symbols=["AAPL"])
        ctx = StrategyContext(config=cfg)
        with pytest.raises(ValidationError):
            ctx.positions = {}  # type: ignore[misc]
