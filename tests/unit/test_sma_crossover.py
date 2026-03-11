"""Tests for the SMA Crossover strategy plugin.

Validates that the strategy produces correct signals on known historical data
with deterministic price sequences.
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
from algo_trading.strategy.sma_crossover import SMACrossover

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE_TS = datetime(2024, 6, 1, 14, 30, tzinfo=UTC)


def _make_config(
    *,
    fast: int = 3,
    slow: int = 5,
    quantity: int = 10,
    stop_loss_pct: str = "0.02",
    take_profit_pct: str = "0.05",
    symbols: list[str] | None = None,
) -> StrategyPluginConfig:
    return StrategyPluginConfig(
        name="test_sma",
        symbols=symbols or ["AAPL"],
        timeframe=Timeframe.MIN_1,
        parameters={
            "fast_period": fast,
            "slow_period": slow,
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
    """Build a list of bars from close prices."""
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
        strat = SMACrossover(config)
        assert strat.fast_period == 10
        assert strat.slow_period == 30
        assert strat.quantity == 10
        assert strat.stop_loss_pct == Decimal("0.02")
        assert strat.take_profit_pct == Decimal("0.05")

    def test_custom_parameters(self) -> None:
        config = _make_config(fast=5, slow=20, quantity=50)
        strat = SMACrossover(config)
        assert strat.fast_period == 5
        assert strat.slow_period == 20
        assert strat.quantity == 50

    def test_fast_must_be_less_than_slow(self) -> None:
        with pytest.raises(ValueError, match="fast_period.*must be less than"):
            SMACrossover(_make_config(fast=10, slow=10))

    def test_fast_must_be_at_least_2(self) -> None:
        with pytest.raises(ValueError, match="fast_period.*must be >= 2"):
            SMACrossover(_make_config(fast=1, slow=5))

    def test_strategy_id_from_config_name(self) -> None:
        strat = SMACrossover(_make_config())
        assert strat.strategy_id == "test_sma"


# ---------------------------------------------------------------------------
# Warmup / on_start
# ---------------------------------------------------------------------------


class TestOnStart:
    def test_no_signals_on_start(self) -> None:
        strat = SMACrossover(_make_config())
        ctx = StrategyContext(config=strat.config)
        signals = strat.on_start(ctx)
        assert signals == []

    def test_warmup_primes_buffers(self) -> None:
        strat = SMACrossover(_make_config(fast=3, slow=5))
        warmup = _make_bars(["100", "101", "102", "103", "104"])
        ctx = StrategyContext(
            config=strat.config,
            warmup_bars={"AAPL": warmup},
        )
        strat.on_start(ctx)
        assert len(strat._buffers["AAPL"]) == 5

    def test_existing_position_noted(self) -> None:
        strat = SMACrossover(_make_config())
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

    def test_zero_position_not_marked(self) -> None:
        strat = SMACrossover(_make_config())
        ctx = StrategyContext(
            config=strat.config,
            positions={
                "AAPL": PositionInfo(symbol="AAPL", quantity=0),
            },
        )
        strat.on_start(ctx)
        assert strat._in_position["AAPL"] is False


# ---------------------------------------------------------------------------
# Core crossover logic — deterministic price sequences
# ---------------------------------------------------------------------------


class TestGoldenCross:
    """Fast SMA crosses above slow SMA → ENTRY_LONG."""

    def test_golden_cross_signal(self) -> None:
        """Construct a price series where fast(3) crosses above slow(5).

        Prices: 100, 100, 100, 100, 100 (warmup: both SMAs = 100)
        Then:   95 (fast drops below slow)
        Then:   96, 97 (fast still below)
        Then:   110 (fast crosses above → golden cross)
        """
        strat = SMACrossover(_make_config(fast=3, slow=5))
        warmup = _make_bars(["100", "100", "100", "100", "100"])
        ctx = StrategyContext(
            config=strat.config,
            warmup_bars={"AAPL": warmup},
        )
        strat.on_start(ctx)

        # Drop fast below slow
        for i, price in enumerate(["95", "96", "97"], start=5):
            strat.on_bar("AAPL", _make_bar(close=price, idx=i))

        # Verify no signal yet (fast < slow)
        assert strat._in_position["AAPL"] is False

        # Spike up to trigger golden cross
        signals = strat.on_bar("AAPL", _make_bar(close="110", idx=8))
        assert len(signals) == 1

        sig = signals[0]
        assert sig.signal_type == SignalType.ENTRY_LONG
        assert sig.symbol == "AAPL"
        assert sig.quantity == 10
        assert sig.price == Decimal("110")
        assert sig.stop_loss is not None
        assert sig.take_profit is not None
        assert sig.strategy_id == "test_sma"
        assert "golden cross" in sig.reason

    def test_stop_loss_and_take_profit_values(self) -> None:
        strat = SMACrossover(
            _make_config(fast=3, slow=5, stop_loss_pct="0.02", take_profit_pct="0.05")
        )
        warmup = _make_bars(["100", "100", "100", "100", "100"])
        ctx = StrategyContext(
            config=strat.config,
            warmup_bars={"AAPL": warmup},
        )
        strat.on_start(ctx)

        # Force fast below slow, then cross above
        for i, p in enumerate(["90", "91", "92"], start=5):
            strat.on_bar("AAPL", _make_bar(close=p, idx=i))
        signals = strat.on_bar("AAPL", _make_bar(close="120", idx=8))

        assert len(signals) == 1
        sig = signals[0]
        # stop_loss = 120 * (1 - 0.02) = 117.60
        assert sig.stop_loss == Decimal("120") * Decimal("0.98")
        # take_profit = 120 * (1 + 0.05) = 126.00
        assert sig.take_profit == Decimal("120") * Decimal("1.05")


class TestDeathCross:
    """Fast SMA crosses below slow SMA → EXIT (if in position)."""

    def test_death_cross_exits_position(self) -> None:
        strat = SMACrossover(_make_config(fast=3, slow=5))
        # Start with a rising warmup so fast > slow
        warmup = _make_bars(["100", "101", "102", "103", "104"])
        ctx = StrategyContext(
            config=strat.config,
            warmup_bars={"AAPL": warmup},
            positions={
                "AAPL": PositionInfo(
                    symbol="AAPL",
                    quantity=10,
                    avg_entry_price=Decimal("100"),
                )
            },
        )
        strat.on_start(ctx)
        assert strat._in_position["AAPL"] is True
        # _was_above should be True (fast > slow after rising warmup)
        assert strat._was_above["AAPL"] is True

        # Drop prices to trigger death cross
        for i, p in enumerate(["90", "85", "80"], start=5):
            signals = strat.on_bar("AAPL", _make_bar(close=p, idx=i))
            for s in signals:
                if s.signal_type == SignalType.EXIT:
                    assert s.symbol == "AAPL"
                    assert "death cross" in s.reason
                    return

        pytest.fail("Expected EXIT signal from death cross")

    def test_death_cross_no_signal_without_position(self) -> None:
        strat = SMACrossover(_make_config(fast=3, slow=5))
        warmup = _make_bars(["100", "101", "102", "103", "104"])
        ctx = StrategyContext(
            config=strat.config,
            warmup_bars={"AAPL": warmup},
        )
        strat.on_start(ctx)
        # Not in position, death cross should produce no signal
        for i, p in enumerate(["90", "85", "80"], start=5):
            signals = strat.on_bar("AAPL", _make_bar(close=p, idx=i))
            assert all(s.signal_type != SignalType.EXIT for s in signals)


# ---------------------------------------------------------------------------
# Insufficient data — no premature signals
# ---------------------------------------------------------------------------


class TestInsufficientData:
    def test_no_signal_before_slow_period_filled(self) -> None:
        strat = SMACrossover(_make_config(fast=3, slow=5))
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)

        all_signals = []
        for i in range(4):  # Only 4 bars, need 5 for slow SMA
            signals = strat.on_bar("AAPL", _make_bar(close=str(100 + i), idx=i))
            all_signals.extend(signals)

        assert all_signals == []

    def test_no_signal_on_first_bar_after_warmup(self) -> None:
        """First bar where both SMAs compute should not trigger a cross
        because there is no previous state to compare against."""
        strat = SMACrossover(_make_config(fast=3, slow=5))
        # Provide exactly slow_period - 1 warmup bars
        warmup = _make_bars(["100", "101", "102", "103"])
        ctx = StrategyContext(
            config=strat.config,
            warmup_bars={"AAPL": warmup},
        )
        strat.on_start(ctx)
        # This 5th bar completes the slow window for the first time
        signals = strat.on_bar("AAPL", _make_bar(close="105", idx=4))
        assert signals == []


# ---------------------------------------------------------------------------
# Multi-symbol
# ---------------------------------------------------------------------------


class TestMultiSymbol:
    def test_independent_tracking_per_symbol(self) -> None:
        config = _make_config(fast=3, slow=5, symbols=["AAPL", "MSFT"])
        strat = SMACrossover(config)
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)

        # Feed AAPL bars — not enough for signal
        for i in range(5):
            strat.on_bar("AAPL", _make_bar(symbol="AAPL", close=str(100 + i), idx=i))

        # Feed MSFT bars — not enough for signal
        for i in range(5):
            strat.on_bar("MSFT", _make_bar(symbol="MSFT", close=str(200 + i), idx=i))

        # Buffers are independent
        assert len(strat._buffers["AAPL"]) == 5
        assert len(strat._buffers["MSFT"]) == 5
        assert strat._buffers["AAPL"][-1] == Decimal("104")
        assert strat._buffers["MSFT"][-1] == Decimal("204")


# ---------------------------------------------------------------------------
# on_tick, on_fill — passthrough
# ---------------------------------------------------------------------------


class TestPassthrough:
    def test_on_tick_returns_empty(self) -> None:
        strat = SMACrossover(_make_config())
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
        strat = SMACrossover(_make_config())
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)
        assert strat.on_fill("AAPL", Decimal("150"), 10, "sig-123") == []


# ---------------------------------------------------------------------------
# on_stop — flatten positions
# ---------------------------------------------------------------------------


class TestOnStop:
    def test_exit_signals_for_open_positions(self) -> None:
        config = _make_config(symbols=["AAPL", "MSFT"])
        strat = SMACrossover(config)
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
        strat = SMACrossover(_make_config())
        ctx = StrategyContext(config=strat.config)
        strat.on_start(ctx)
        assert strat.on_stop() == []


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------


class TestSignalMetadata:
    def test_metadata_includes_indicator_values(self) -> None:
        strat = SMACrossover(_make_config(fast=3, slow=5))
        warmup = _make_bars(["100", "100", "100", "100", "100"])
        ctx = StrategyContext(
            config=strat.config,
            warmup_bars={"AAPL": warmup},
        )
        strat.on_start(ctx)

        # Force crossover
        for i, p in enumerate(["90", "91", "92"], start=5):
            strat.on_bar("AAPL", _make_bar(close=p, idx=i))
        signals = strat.on_bar("AAPL", _make_bar(close="120", idx=8))
        assert len(signals) == 1
        meta = signals[0].metadata
        assert "fast_sma" in meta
        assert "slow_sma" in meta
        assert "close" in meta
        assert meta["close"] == "120"


# ---------------------------------------------------------------------------
# Full round-trip: entry → exit on known data
# ---------------------------------------------------------------------------


class TestFullRoundTrip:
    def test_entry_then_exit_on_known_sequence(self) -> None:
        """Verify deterministic signal production on a crafted price series.

        Phase 1 (warmup): flat at 100 → both SMAs = 100
        Phase 2 (dip): prices drop → fast < slow
        Phase 3 (rally): prices spike → golden cross → ENTRY_LONG
        Phase 4 (selloff): prices crash → death cross → EXIT
        """
        strat = SMACrossover(_make_config(fast=3, slow=5))
        warmup = _make_bars(["100", "100", "100", "100", "100"])
        ctx = StrategyContext(
            config=strat.config,
            warmup_bars={"AAPL": warmup},
        )
        strat.on_start(ctx)

        all_signals = []
        # Phase 2: dip
        for i, p in enumerate(["95", "94", "93"], start=5):
            all_signals.extend(strat.on_bar("AAPL", _make_bar(close=p, idx=i)))
        # Phase 3: rally → golden cross
        for i, p in enumerate(["110", "115", "120"], start=8):
            all_signals.extend(strat.on_bar("AAPL", _make_bar(close=p, idx=i)))
        # Phase 4: selloff → death cross
        for i, p in enumerate(["90", "85", "80"], start=11):
            all_signals.extend(strat.on_bar("AAPL", _make_bar(close=p, idx=i)))

        entry_signals = [s for s in all_signals if s.signal_type == SignalType.ENTRY_LONG]
        exit_signals = [s for s in all_signals if s.signal_type == SignalType.EXIT]

        assert len(entry_signals) == 1
        assert len(exit_signals) == 1
        assert entry_signals[0].symbol == "AAPL"
        assert exit_signals[0].symbol == "AAPL"

    def test_deterministic_replay(self) -> None:
        """Same inputs → same outputs (deterministic replay guarantee)."""
        prices = ["100", "100", "100", "100", "100", "95", "94", "93", "110", "115"]

        def run() -> list[tuple[str, str]]:
            strat = SMACrossover(_make_config(fast=3, slow=5))
            warmup = _make_bars(prices[:5])
            ctx = StrategyContext(
                config=strat.config,
                warmup_bars={"AAPL": warmup},
            )
            strat.on_start(ctx)
            results = []
            for i, p in enumerate(prices[5:], start=5):
                for sig in strat.on_bar("AAPL", _make_bar(close=p, idx=i)):
                    results.append((sig.signal_type.value, sig.symbol))
            return results

        assert run() == run()
