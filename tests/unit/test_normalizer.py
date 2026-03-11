"""Unit tests for market data normalizer (Alpaca -> internal domain models)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from algo_trading.market_data.normalizer import (
    classify_trading_status,
    normalize_bar,
    normalize_quote,
    normalize_trade,
)
from algo_trading.shared.models import EventType, Timeframe

# ---------------------------------------------------------------------------
# Helpers — lightweight Alpaca-like objects
# ---------------------------------------------------------------------------

NOW = datetime(2026, 3, 11, 14, 30, 0, tzinfo=UTC)


def _alpaca_bar(**overrides) -> SimpleNamespace:
    defaults = {
        "symbol": "AAPL",
        "timestamp": NOW,
        "open": 150.0,
        "high": 155.0,
        "low": 149.0,
        "close": 153.0,
        "volume": 1_000_000,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _alpaca_quote(**overrides) -> SimpleNamespace:
    defaults = {
        "symbol": "AAPL",
        "timestamp": NOW,
        "bid_price": 152.50,
        "ask_price": 152.51,
        "bid_size": 100,
        "ask_size": 200,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _alpaca_trade(**overrides) -> SimpleNamespace:
    defaults = {
        "symbol": "AAPL",
        "timestamp": NOW,
        "price": 152.55,
        "size": 50,
        "exchange": "V",
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _trading_status(status_code: str, symbol: str = "AAPL") -> SimpleNamespace:
    return SimpleNamespace(
        symbol=symbol,
        status_code=status_code,
        status_message="",
        reason_code="",
        reason_message="",
    )


# ---------------------------------------------------------------------------
# normalize_bar
# ---------------------------------------------------------------------------


class TestNormalizeBar:
    def test_valid_bar(self) -> None:
        bar = normalize_bar(_alpaca_bar(), timeframe=Timeframe.MIN_1)
        assert bar is not None
        assert bar.symbol == "AAPL"
        assert bar.open == Decimal("150.0000")
        assert bar.high == Decimal("155.0000")
        assert bar.low == Decimal("149.0000")
        assert bar.close == Decimal("153.0000")
        assert bar.volume == 1_000_000
        assert bar.timeframe == Timeframe.MIN_1

    def test_defaults_to_1min_timeframe(self) -> None:
        bar = normalize_bar(_alpaca_bar())
        assert bar is not None
        assert bar.timeframe == Timeframe.MIN_1

    def test_different_timeframe(self) -> None:
        bar = normalize_bar(_alpaca_bar(), timeframe=Timeframe.MIN_5)
        assert bar is not None
        assert bar.timeframe == Timeframe.MIN_5

    def test_timestamp_converted_to_utc(self) -> None:
        bar = normalize_bar(_alpaca_bar())
        assert bar is not None
        assert bar.timestamp.tzinfo is not None

    def test_naive_timestamp_gets_utc(self) -> None:
        naive = datetime(2026, 3, 11, 14, 30, 0)  # no tzinfo
        bar = normalize_bar(_alpaca_bar(timestamp=naive))
        assert bar is not None
        assert bar.timestamp.tzinfo == UTC

    def test_future_timestamp_returns_none(self) -> None:
        future = datetime.now(tz=UTC) + timedelta(minutes=5)
        bar = normalize_bar(_alpaca_bar(timestamp=future))
        assert bar is None

    def test_invalid_price_returns_none(self) -> None:
        bar = normalize_bar(_alpaca_bar(open="not_a_number"))
        assert bar is None

    def test_negative_volume_returns_none(self) -> None:
        bar = normalize_bar(_alpaca_bar(volume=-1))
        assert bar is None

    def test_ohlc_inconsistency_returns_none(self) -> None:
        """high < low should fail Bar model validation."""
        bar = normalize_bar(_alpaca_bar(high=100.0, low=200.0))
        assert bar is None

    def test_zero_price_returns_none(self) -> None:
        bar = normalize_bar(_alpaca_bar(open=0))
        assert bar is None

    def test_decimal_precision(self) -> None:
        bar = normalize_bar(_alpaca_bar(open=150.12345))
        assert bar is not None
        assert bar.open == Decimal("150.1234")  # quantized to 4 places (banker's rounding)


# ---------------------------------------------------------------------------
# normalize_quote
# ---------------------------------------------------------------------------


class TestNormalizeQuote:
    def test_valid_quote(self) -> None:
        quote = normalize_quote(_alpaca_quote())
        assert quote is not None
        assert quote.symbol == "AAPL"
        assert quote.bid == Decimal("152.5000")
        assert quote.ask == Decimal("152.5100")
        assert quote.bid_size == 100
        assert quote.ask_size == 200

    def test_future_timestamp_returns_none(self) -> None:
        future = datetime.now(tz=UTC) + timedelta(minutes=5)
        quote = normalize_quote(_alpaca_quote(timestamp=future))
        assert quote is None

    def test_invalid_bid_price_returns_none(self) -> None:
        quote = normalize_quote(_alpaca_quote(bid_price="bad"))
        assert quote is None

    def test_negative_spread_returns_none(self) -> None:
        """ask < bid with both > 0 should fail Quote model validation."""
        quote = normalize_quote(_alpaca_quote(bid_price=200.0, ask_price=100.0))
        assert quote is None

    def test_zero_bid_ask_allowed(self) -> None:
        """Zero prices indicate no quote — should pass validation."""
        quote = normalize_quote(_alpaca_quote(bid_price=0.0, ask_price=0.0))
        assert quote is not None
        assert quote.bid == Decimal("0.0000")


# ---------------------------------------------------------------------------
# normalize_trade
# ---------------------------------------------------------------------------


class TestNormalizeTrade:
    def test_valid_trade(self) -> None:
        trade = normalize_trade(_alpaca_trade())
        assert trade is not None
        assert trade.symbol == "AAPL"
        assert trade.price == Decimal("152.5500")
        assert trade.size == 50
        assert trade.exchange == "V"

    def test_future_timestamp_returns_none(self) -> None:
        future = datetime.now(tz=UTC) + timedelta(minutes=5)
        trade = normalize_trade(_alpaca_trade(timestamp=future))
        assert trade is None

    def test_invalid_price_returns_none(self) -> None:
        trade = normalize_trade(_alpaca_trade(price="NaN"))
        assert trade is None

    def test_zero_size_returns_none(self) -> None:
        """Trade size must be >= 1."""
        trade = normalize_trade(_alpaca_trade(size=0))
        assert trade is None

    def test_missing_exchange_defaults_to_empty(self) -> None:
        obj = _alpaca_trade()
        del obj.exchange
        trade = normalize_trade(obj)
        assert trade is not None
        assert trade.exchange == ""

    def test_none_exchange_defaults_to_empty(self) -> None:
        trade = normalize_trade(_alpaca_trade(exchange=None))
        assert trade is not None
        assert trade.exchange == ""


# ---------------------------------------------------------------------------
# classify_trading_status
# ---------------------------------------------------------------------------


class TestClassifyTradingStatus:
    @pytest.mark.parametrize("code", ["H", "T1", "T2", "T5", "T6", "T12"])
    def test_halt_codes(self, code: str) -> None:
        result = classify_trading_status(_trading_status(code))
        assert result == EventType.TRADING_HALT

    @pytest.mark.parametrize("code", ["Q", "R", "T3", "T7", "B"])
    def test_resume_codes(self, code: str) -> None:
        result = classify_trading_status(_trading_status(code))
        assert result == EventType.TRADING_RESUME

    def test_unknown_code_returns_none(self) -> None:
        result = classify_trading_status(_trading_status("X99"))
        assert result is None

    def test_empty_code_returns_none(self) -> None:
        result = classify_trading_status(_trading_status(""))
        assert result is None
