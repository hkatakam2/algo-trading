"""Tests for the RSI Mean-Reversion strategy plugin.

Validates that the strategy produces correct signals on known price sequences
with deterministic RSI calculations.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from algo_trading.shared.models import Bar, Quote, Timeframe
from algo_trading.strategy.models import (
    PositionInfo,
    SignalType,
    StrategyContext,
    StrategyPluginConfig,
)
from algo_trading.strategy.rsi_mean_reversion import RSIMeanReversion

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE_TS = datetime(2024, 6, 1, 14, 30, tzinfo=UTC)


def _make_config(
    *,
    rsi_period: int = 7,
    oversold: str = "35",
    overbought: str = "65",
    quantity: int = 5,
    stop_loss_pct: str = "0.015",
    take_profit_pct: str = "0.03",
    symbols: list[str] | None = None,
) -> StrategyPluginConfig:
    return StrategyPluginConfig(
        name="test_rsi",
        symbols=symbols or ["AAPL"],
        timeframe=Timeframe.MIN_1,
        parameters={
            "rsi_period": rsi_period,
            "oversold": oversold,
            "overbought": overbought,
            "quantity": quantity,
            "stop_loss_pct": stop_loss_pct,
            "take_profit_pct": take_profit_pct,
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


def _make_bars(closes: list[str], symbol: str = "AAPL") -> list[Bar]:
    return [_make_bar(symbol=symbol, close=c, idx=i) for i, c in enumerate(closes)]


# ---------------------------------------------------------------------------
# Parameter validation
# ---------------------------------------------------------------------------


class TestParameterValidation:
    def test_default_parameters(self) -> None:
        config = StrategyPluginConfig(
            name="defaults",
            symbols=["AAPL"],
            parameters={},
        )
        strat = RSIMeanReversion(config)
        assert strat.rsi_period == 7
        assert strat.oversold == Decimal("35")
        assert strat.overbought == Decimal("65")
        assert strat.quantity == 5

    def test_custom_parameters(self) -> None:
        config = _make_config(rsi_period=14, oversold="30", overbought="70", quantity=10)
        strat = RSIMeanReversion(config)
        assert strat.rsi_period == 14
        assert strat.oversold == Decimal("30")
        assert strat.overbought == Decimal("70")
        assert strat.quantity == 10

    def test_rsi_period_must_be_at_least_2(self) -> None:
        with pytest.raises(ValueError, match="rsi_period.*must be >= 2"):
            RSIMeanReversion(_make_config(rsi_period=1))

    def test_oversold_must_be_less_than_overbought(self) -> None:
        with pytest.raises(ValueError, match="oversold.*must be less than"):
            RSIMeanReversion(_make_config(oversold="70", overbought="30"))

    def test_strategy_id_from_config_name(self) -> None:
        strat = RSIMeanReversion(_make_config())
        assert strat.strategy_id == "test_rsi"


# ---------------------------------------------------------------------------
# RSI computation
# ---------------------------------------------------------------------------


class TestRSIComputation:
    def test_rsi_all_gains(self) -> None:
        """Monotonically rising prices → RSI = 100."""
        strat = RSIMeanReversion(_make_config(rsi_period=4))
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)
        strat._init_symbol("AAPL")
        for p in ["100", "101", "102", "103", "104"]:
            strat._buffers["AAPL"].append(Decimal(p))
        rsi = strat._compute_rsi(strat._buffers["AAPL"])
        assert rsi == Decimal("100")

    def test_rsi_all_losses(self) -> None:
        """Monotonically falling prices → RSI = 0."""
        strat = RSIMeanReversion(_make_config(rsi_period=4))
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)
        strat._init_symbol("AAPL")
        for p in ["104", "103", "102", "101", "100"]:
            strat._buffers["AAPL"].append(Decimal(p))
        rsi = strat._compute_rsi(strat._buffers["AAPL"])
        assert rsi == Decimal("0")

    def test_rsi_insufficient_data(self) -> None:
        """Not enough prices → None."""
        strat = RSIMeanReversion(_make_config(rsi_period=7))
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)
        strat._init_symbol("AAPL")
        for p in ["100", "101", "102"]:
            strat._buffers["AAPL"].append(Decimal(p))
        assert strat._compute_rsi(strat._buffers["AAPL"]) is None

    def test_rsi_equal_gains_and_losses(self) -> None:
        """Equal gains and losses → RSI = 50."""
        strat = RSIMeanReversion(_make_config(rsi_period=4))
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)
        strat._init_symbol("AAPL")
        # +1, -1, +1, -1 → equal gains and losses
        for p in ["100", "101", "100", "101", "100"]:
            strat._buffers["AAPL"].append(Decimal(p))
        rsi = strat._compute_rsi(strat._buffers["AAPL"])
        assert rsi == Decimal("50")


# ---------------------------------------------------------------------------
# Warmup / on_start
# ---------------------------------------------------------------------------


class TestOnStart:
    def test_no_signals_on_start(self) -> None:
        strat = RSIMeanReversion(_make_config())
        ctx = StrategyContext(config=strat.config)
        signals = strat.on_start(ctx)
        assert signals == []

    def test_warmup_primes_buffers(self) -> None:
        strat = RSIMeanReversion(_make_config(rsi_period=4))
        warmup = _make_bars(["100", "101", "102", "103", "104"])
        ctx = StrategyContext(
            config=strat.config,
            warmup_bars={"AAPL": warmup},
        )
        strat.on_start(ctx)
        assert len(strat._buffers["AAPL"]) == 5

    def test_existing_position_noted(self) -> None:
        strat = RSIMeanReversion(_make_config())
        ctx = StrategyContext(
            config=strat.config,
            positions={
                "AAPL": PositionInfo(
                    symbol="AAPL",
                    quantity=10,
                    avg_entry_price=Decimal("150"),
                    current_price=Decimal("155"),
                )
            },
        )
        strat.on_start(ctx)
        assert strat._in_position["AAPL"] is True


# ---------------------------------------------------------------------------
# Core RSI signal logic
# ---------------------------------------------------------------------------


class TestOversoldEntry:
    """RSI drops below oversold → ENTRY_LONG."""

    def test_oversold_triggers_entry(self) -> None:
        """Falling prices push RSI below oversold threshold."""
        strat = RSIMeanReversion(_make_config(rsi_period=4, oversold="30"))
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)

        # Feed steadily dropping prices to push RSI to 0
        all_signals = []
        prices = ["100", "99", "98", "97", "96", "95", "94"]
        for i, p in enumerate(prices):
            signals = strat.on_bar("AAPL", _make_bar(close=p, idx=i))
            all_signals.extend(signals)

        entry_signals = [s for s in all_signals if s.signal_type == SignalType.ENTRY_LONG]
        assert len(entry_signals) == 1
        sig = entry_signals[0]
        assert sig.symbol == "AAPL"
        assert sig.quantity == 5
        assert sig.strategy_id == "test_rsi"
        assert "oversold" in sig.reason
        assert sig.stop_loss is not None
        assert sig.take_profit is not None

    def test_stop_loss_and_take_profit_values(self) -> None:
        strat = RSIMeanReversion(
            _make_config(rsi_period=4, oversold="30", stop_loss_pct="0.015", take_profit_pct="0.03")
        )
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)

        # Trigger oversold entry
        last_signal = None
        prices = ["100", "99", "98", "97", "96", "95", "94"]
        for i, p in enumerate(prices):
            for sig in strat.on_bar("AAPL", _make_bar(close=p, idx=i)):
                if sig.signal_type == SignalType.ENTRY_LONG:
                    last_signal = sig

        assert last_signal is not None
        entry_price = last_signal.price
        assert last_signal.stop_loss == entry_price * Decimal("0.985")
        assert last_signal.take_profit == entry_price * Decimal("1.03")


class TestOverboughtExit:
    """RSI rises above overbought → EXIT (if in position)."""

    def test_overbought_triggers_exit(self) -> None:
        strat = RSIMeanReversion(_make_config(rsi_period=4, oversold="30", overbought="70"))
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)

        # Phase 1: Drop to trigger entry
        all_signals = []
        for i, p in enumerate(["100", "99", "98", "97", "96"]):
            all_signals.extend(strat.on_bar("AAPL", _make_bar(close=p, idx=i)))

        # Phase 2: Rise to trigger exit
        for i, p in enumerate(["100", "104", "108", "112"], start=5):
            all_signals.extend(strat.on_bar("AAPL", _make_bar(close=p, idx=i)))

        exit_signals = [s for s in all_signals if s.signal_type == SignalType.EXIT]
        assert len(exit_signals) >= 1
        assert "overbought" in exit_signals[0].reason

    def test_no_exit_without_position(self) -> None:
        """Overbought RSI should not generate exit if not in position."""
        strat = RSIMeanReversion(_make_config(rsi_period=4, overbought="70"))
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)

        # Rising prices → RSI high, but no position to exit
        all_signals = []
        for i, p in enumerate(["100", "101", "102", "103", "104", "105"]):
            all_signals.extend(strat.on_bar("AAPL", _make_bar(close=p, idx=i)))

        exit_signals = [s for s in all_signals if s.signal_type == SignalType.EXIT]
        assert len(exit_signals) == 0


# ---------------------------------------------------------------------------
# Insufficient data
# ---------------------------------------------------------------------------


class TestInsufficientData:
    def test_no_signal_before_enough_bars(self) -> None:
        strat = RSIMeanReversion(_make_config(rsi_period=7))
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)

        all_signals = []
        # Feed only 6 bars (need 8 = rsi_period + 1 for RSI)
        for i in range(6):
            signals = strat.on_bar("AAPL", _make_bar(close=str(100 - i), idx=i))
            all_signals.extend(signals)

        assert all_signals == []


# ---------------------------------------------------------------------------
# Multi-symbol
# ---------------------------------------------------------------------------


class TestMultiSymbol:
    def test_independent_tracking_per_symbol(self) -> None:
        config = _make_config(rsi_period=4, symbols=["AAPL", "MSFT"])
        strat = RSIMeanReversion(config)
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)

        for i in range(5):
            strat.on_bar("AAPL", _make_bar(symbol="AAPL", close=str(100 - i), idx=i))
            strat.on_bar("MSFT", _make_bar(symbol="MSFT", close=str(200 + i), idx=i))

        assert len(strat._buffers["AAPL"]) == 5
        assert len(strat._buffers["MSFT"]) == 5


# ---------------------------------------------------------------------------
# on_tick, on_fill — passthrough
# ---------------------------------------------------------------------------


class TestPassthrough:
    def test_on_tick_returns_empty(self) -> None:
        strat = RSIMeanReversion(_make_config())
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)
        quote = Quote(
            symbol="AAPL",
            timestamp=_BASE_TS,
            bid=Decimal("149.95"),
            ask=Decimal("150.05"),
            bid_size=100,
            ask_size=200,
        )
        assert strat.on_tick("AAPL", quote) == []

    def test_on_fill_returns_empty(self) -> None:
        strat = RSIMeanReversion(_make_config())
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)
        assert strat.on_fill("AAPL", Decimal("150"), 5, "sig-123") == []


# ---------------------------------------------------------------------------
# on_stop — flatten positions
# ---------------------------------------------------------------------------


class TestOnStop:
    def test_exit_signals_for_open_positions(self) -> None:
        config = _make_config(symbols=["AAPL", "MSFT"])
        strat = RSIMeanReversion(config)
        ctx = StrategyContext(
            config=strat.config,
            positions={
                "AAPL": PositionInfo(symbol="AAPL", quantity=10),
                "MSFT": PositionInfo(symbol="MSFT", quantity=5),
            },
        )
        strat.on_start(ctx)
        signals = strat.on_stop()
        assert len(signals) == 2
        assert all(s.signal_type == SignalType.EXIT for s in signals)
        symbols = {s.symbol for s in signals}
        assert symbols == {"AAPL", "MSFT"}

    def test_no_exit_when_flat(self) -> None:
        strat = RSIMeanReversion(_make_config())
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)
        assert strat.on_stop() == []


# ---------------------------------------------------------------------------
# Signal metadata
# ---------------------------------------------------------------------------


class TestSignalMetadata:
    def test_metadata_includes_rsi_values(self) -> None:
        strat = RSIMeanReversion(_make_config(rsi_period=4, oversold="30"))
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)

        # Trigger oversold entry
        last_signal = None
        for i, p in enumerate(["100", "99", "98", "97", "96", "95"]):
            for sig in strat.on_bar("AAPL", _make_bar(close=p, idx=i)):
                if sig.signal_type == SignalType.ENTRY_LONG:
                    last_signal = sig

        assert last_signal is not None
        meta = last_signal.metadata
        assert "rsi" in meta
        assert "close" in meta
        assert "threshold" in meta


# ---------------------------------------------------------------------------
# Full round-trip: entry → exit
# ---------------------------------------------------------------------------


class TestFullRoundTrip:
    def test_entry_then_exit_on_known_sequence(self) -> None:
        """Drop → oversold entry, then rise → overbought exit."""
        strat = RSIMeanReversion(_make_config(rsi_period=4, oversold="25", overbought="75"))
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)

        all_signals = []
        # Phase 1: Drop to trigger entry
        for i, p in enumerate(["100", "98", "96", "94", "92"]):
            all_signals.extend(strat.on_bar("AAPL", _make_bar(close=p, idx=i)))

        # Phase 2: Rise to trigger exit
        for i, p in enumerate(["96", "100", "104", "108", "112"], start=5):
            all_signals.extend(strat.on_bar("AAPL", _make_bar(close=p, idx=i)))

        entry_signals = [s for s in all_signals if s.signal_type == SignalType.ENTRY_LONG]
        exit_signals = [s for s in all_signals if s.signal_type == SignalType.EXIT]

        assert len(entry_signals) >= 1
        assert len(exit_signals) >= 1

    def test_deterministic_replay(self) -> None:
        """Same inputs → same outputs."""
        prices = ["100", "98", "96", "94", "92", "96", "100", "104", "108"]

        def run() -> list[tuple[str, str]]:
            strat = RSIMeanReversion(_make_config(rsi_period=4, oversold="25", overbought="75"))
            ctx = StrategyContext(config=strat.config)
            strat.on_start(ctx)
            results = []
            for i, p in enumerate(prices):
                for sig in strat.on_bar("AAPL", _make_bar(close=p, idx=i)):
                    results.append((sig.signal_type.value, sig.symbol))
            return results

        assert run() == run()
