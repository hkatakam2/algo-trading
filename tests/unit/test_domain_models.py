"""Unit tests for shared domain models (Bar, Quote, Trade, Event)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from algo_trading.shared.models import (
    Bar,
    Event,
    EventType,
    Quote,
    Timeframe,
    Trade,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

NOW = datetime(2026, 3, 11, 14, 30, 0, tzinfo=UTC)


def _bar(**overrides) -> Bar:
    defaults = {
        "symbol": "AAPL",
        "timestamp": NOW,
        "open": Decimal("150.0000"),
        "high": Decimal("155.0000"),
        "low": Decimal("149.0000"),
        "close": Decimal("153.0000"),
        "volume": 1_000_000,
        "timeframe": Timeframe.MIN_1,
    }
    defaults.update(overrides)
    return Bar(**defaults)


def _quote(**overrides) -> Quote:
    defaults = {
        "symbol": "AAPL",
        "timestamp": NOW,
        "bid": Decimal("152.5000"),
        "ask": Decimal("152.5100"),
        "bid_size": 100,
        "ask_size": 200,
    }
    defaults.update(overrides)
    return Quote(**defaults)


def _trade(**overrides) -> Trade:
    defaults = {
        "symbol": "AAPL",
        "timestamp": NOW,
        "price": Decimal("152.5000"),
        "size": 50,
        "exchange": "XNYS",
    }
    defaults.update(overrides)
    return Trade(**defaults)


# ---------------------------------------------------------------------------
# Bar Tests
# ---------------------------------------------------------------------------


class TestBar:
    def test_valid_bar(self):
        bar = _bar()
        assert bar.symbol == "AAPL"
        assert bar.open == Decimal("150.0000")
        assert bar.volume == 1_000_000
        assert bar.timeframe == Timeframe.MIN_1

    def test_symbol_uppercased(self):
        bar = _bar(symbol="aapl")
        assert bar.symbol == "AAPL"

    def test_symbol_stripped(self):
        bar = _bar(symbol=" msft ")
        assert bar.symbol == "MSFT"

    def test_frozen(self):
        bar = _bar()
        with pytest.raises(ValidationError):
            bar.close = Decimal("999")  # type: ignore[misc]

    def test_negative_price_rejected(self):
        with pytest.raises(ValueError):
            _bar(open=Decimal("-1"))

    def test_zero_price_rejected(self):
        with pytest.raises(ValueError):
            _bar(close=Decimal("0"))

    def test_negative_volume_rejected(self):
        with pytest.raises(ValueError):
            _bar(volume=-1)

    def test_zero_volume_allowed(self):
        bar = _bar(volume=0)
        assert bar.volume == 0

    def test_high_less_than_low_rejected(self):
        with pytest.raises(ValueError, match="high.*< low"):
            _bar(high=Decimal("148.0000"), low=Decimal("149.0000"))

    def test_high_less_than_open_rejected(self):
        with pytest.raises(ValueError, match="high.*< open"):
            _bar(open=Decimal("156.0000"), high=Decimal("155.0000"))

    def test_high_less_than_close_rejected(self):
        with pytest.raises(ValueError, match="high.*< close"):
            _bar(close=Decimal("156.0000"), high=Decimal("155.0000"))

    def test_low_greater_than_open_rejected(self):
        with pytest.raises(ValueError, match="low.*> open"):
            _bar(open=Decimal("148.0000"), low=Decimal("149.0000"), high=Decimal("155.0000"))

    def test_low_greater_than_close_rejected(self):
        with pytest.raises(ValueError, match="low.*> close"):
            _bar(close=Decimal("148.0000"), low=Decimal("149.0000"), high=Decimal("155.0000"))

    def test_naive_timestamp_rejected(self):
        with pytest.raises(ValueError, match="timezone-aware"):
            _bar(timestamp=datetime(2026, 3, 11, 14, 30, 0))

    def test_empty_symbol_rejected(self):
        with pytest.raises(ValueError):
            _bar(symbol="")

    def test_all_timeframes(self):
        for tf in Timeframe:
            bar = _bar(timeframe=tf)
            assert bar.timeframe == tf

    def test_ohlc_all_equal(self):
        """Doji candle — all prices equal — should be valid."""
        price = Decimal("150.0000")
        bar = _bar(open=price, high=price, low=price, close=price)
        assert bar.open == bar.high == bar.low == bar.close

    def test_decimal_precision_preserved(self):
        bar = _bar(open=Decimal("150.1234"))
        assert bar.open == Decimal("150.1234")


# ---------------------------------------------------------------------------
# Quote Tests
# ---------------------------------------------------------------------------


class TestQuote:
    def test_valid_quote(self):
        q = _quote()
        assert q.symbol == "AAPL"
        assert q.bid == Decimal("152.5000")
        assert q.ask == Decimal("152.5100")
        assert q.bid_size == 100
        assert q.ask_size == 200

    def test_symbol_uppercased(self):
        q = _quote(symbol="aapl")
        assert q.symbol == "AAPL"

    def test_frozen(self):
        q = _quote()
        with pytest.raises(ValidationError):
            q.bid = Decimal("999")  # type: ignore[misc]

    def test_negative_spread_rejected(self):
        with pytest.raises(ValueError, match="negative spread"):
            _quote(bid=Decimal("153.0000"), ask=Decimal("152.0000"))

    def test_zero_spread_allowed(self):
        q = _quote(bid=Decimal("152.5000"), ask=Decimal("152.5000"))
        assert q.bid == q.ask

    def test_zero_bid_with_nonzero_ask_allowed(self):
        """Zero bid means no bid quote — should not trigger spread check."""
        q = _quote(bid=Decimal("0"), ask=Decimal("152.5000"))
        assert q.bid == Decimal("0")

    def test_zero_ask_with_nonzero_bid_allowed(self):
        """Zero ask means no ask quote — should not trigger spread check."""
        q = _quote(bid=Decimal("152.5000"), ask=Decimal("0"))
        assert q.ask == Decimal("0")

    def test_negative_bid_rejected(self):
        with pytest.raises(ValueError):
            _quote(bid=Decimal("-1"))

    def test_negative_size_rejected(self):
        with pytest.raises(ValueError):
            _quote(bid_size=-1)

    def test_naive_timestamp_rejected(self):
        with pytest.raises(ValueError, match="timezone-aware"):
            _quote(timestamp=datetime(2026, 3, 11, 14, 30, 0))


# ---------------------------------------------------------------------------
# Trade Tests
# ---------------------------------------------------------------------------


class TestTrade:
    def test_valid_trade(self):
        t = _trade()
        assert t.symbol == "AAPL"
        assert t.price == Decimal("152.5000")
        assert t.size == 50
        assert t.exchange == "XNYS"

    def test_symbol_uppercased(self):
        t = _trade(symbol="msft")
        assert t.symbol == "MSFT"

    def test_frozen(self):
        t = _trade()
        with pytest.raises(ValidationError):
            t.price = Decimal("999")  # type: ignore[misc]

    def test_zero_price_rejected(self):
        with pytest.raises(ValueError):
            _trade(price=Decimal("0"))

    def test_negative_price_rejected(self):
        with pytest.raises(ValueError):
            _trade(price=Decimal("-10"))

    def test_zero_size_rejected(self):
        with pytest.raises(ValueError):
            _trade(size=0)

    def test_negative_size_rejected(self):
        with pytest.raises(ValueError):
            _trade(size=-1)

    def test_default_exchange_empty(self):
        t = _trade(exchange="")
        assert t.exchange == ""

    def test_naive_timestamp_rejected(self):
        with pytest.raises(ValueError, match="timezone-aware"):
            _trade(timestamp=datetime(2026, 3, 11, 14, 30, 0))


# ---------------------------------------------------------------------------
# Event Tests
# ---------------------------------------------------------------------------


class TestEvent:
    def test_valid_event(self):
        e = Event(
            event_type=EventType.BAR_ARRIVED,
            source="market_data",
            payload={"symbol": "AAPL", "price": "150.00"},
        )
        assert e.event_type == EventType.BAR_ARRIVED
        assert e.source == "market_data"
        assert e.id  # auto-generated UUID
        assert e.correlation_id  # auto-generated UUID
        assert e.timestamp.tzinfo is not None

    def test_auto_generated_fields(self):
        e1 = Event(event_type=EventType.SYSTEM_STARTED, source="system")
        e2 = Event(event_type=EventType.SYSTEM_STARTED, source="system")
        assert e1.id != e2.id
        assert e1.correlation_id != e2.correlation_id

    def test_custom_id_and_correlation(self):
        e = Event(
            id="custom-id",
            event_type=EventType.ORDER_FILLED,
            source="execution",
            correlation_id="trace-123",
        )
        assert e.id == "custom-id"
        assert e.correlation_id == "trace-123"

    def test_optional_symbol(self):
        e = Event(event_type=EventType.SYSTEM_STARTED, source="system")
        assert e.symbol is None

    def test_symbol_uppercased(self):
        e = Event(
            event_type=EventType.BAR_ARRIVED,
            source="market_data",
            symbol="aapl",
        )
        assert e.symbol == "AAPL"

    def test_optional_strategy_id(self):
        e = Event(
            event_type=EventType.SIGNAL_GENERATED,
            source="strategy_engine",
            strategy_id="sma_crossover",
        )
        assert e.strategy_id == "sma_crossover"

    def test_frozen(self):
        e = Event(event_type=EventType.SYSTEM_STARTED, source="system")
        with pytest.raises(ValidationError):
            e.source = "other"  # type: ignore[misc]

    def test_empty_source_rejected(self):
        with pytest.raises(ValueError):
            Event(event_type=EventType.SYSTEM_STARTED, source="")

    def test_naive_timestamp_rejected(self):
        with pytest.raises(ValueError, match="timezone-aware"):
            Event(
                event_type=EventType.SYSTEM_STARTED,
                source="system",
                timestamp=datetime(2026, 3, 11, 14, 30, 0),
            )

    def test_all_event_types_valid(self):
        """Every EventType enum value should be usable."""
        for et in EventType:
            e = Event(event_type=et, source="test")
            assert e.event_type == et

    def test_payload_default_empty(self):
        e = Event(event_type=EventType.SYSTEM_STARTED, source="system")
        assert e.payload == {}

    def test_payload_with_data(self):
        data = {"key": "value", "nested": {"a": 1}}
        e = Event(
            event_type=EventType.SYSTEM_ERROR,
            source="system",
            payload=data,
        )
        assert e.payload == data
