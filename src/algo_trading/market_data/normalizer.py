"""Data normalization and validation for raw Alpaca market data.

Converts Alpaca SDK objects (Bar, Quote, Trade, TradingStatus) into
internal domain models with Decimal prices. Validates all incoming data
before it enters the system.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from pydantic import ValidationError

from algo_trading.logging import get_logger
from algo_trading.shared.models import Bar, EventType, Quote, Timeframe, Trade

if TYPE_CHECKING:
    from alpaca.data.models.bars import Bar as AlpacaBar
    from alpaca.data.models.quotes import Quote as AlpacaQuote
    from alpaca.data.models.trades import Trade as AlpacaTrade
    from alpaca.data.models.trades import TradingStatus as AlpacaTradingStatus

logger = get_logger("DATA")

# Maximum allowed clock skew between data timestamp and local clock.
_MAX_FUTURE_SECONDS = 60

# Halt status codes that indicate trading is halted.
_HALT_STATUS_CODES = frozenset({"H", "T1", "T2", "T5", "T6", "T12"})

# Resume status codes that indicate trading has resumed.
_RESUME_STATUS_CODES = frozenset({"Q", "R", "T3", "T7", "B"})


def _to_decimal(value: object) -> Decimal:
    """Convert a numeric value to Decimal with 4 decimal places."""
    try:
        return Decimal(str(value)).quantize(Decimal("0.0001"))
    except (InvalidOperation, TypeError, ValueError) as exc:
        msg = f"Cannot convert {value!r} to Decimal"
        raise ValueError(msg) from exc


def _ensure_utc(ts: datetime) -> datetime:
    """Ensure a datetime is timezone-aware in UTC."""
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _is_future_timestamp(ts: datetime) -> bool:
    """Check if timestamp is too far in the future."""
    return ts > datetime.now(tz=UTC) + timedelta(seconds=_MAX_FUTURE_SECONDS)


# ---------------------------------------------------------------------------
# Normalization: Alpaca SDK objects -> internal domain models
# ---------------------------------------------------------------------------


def normalize_bar(alpaca_bar: AlpacaBar, timeframe: Timeframe = Timeframe.MIN_1) -> Bar | None:
    """Convert an Alpaca Bar to an internal Bar model.

    Returns None if the data fails validation (logged as warning).
    """
    try:
        ts = _ensure_utc(alpaca_bar.timestamp)

        if _is_future_timestamp(ts):
            logger.warning(
                "bar_future_timestamp",
                symbol=alpaca_bar.symbol,
                timestamp=ts.isoformat(),
            )
            return None

        return Bar(
            symbol=alpaca_bar.symbol,
            timestamp=ts,
            open=_to_decimal(alpaca_bar.open),
            high=_to_decimal(alpaca_bar.high),
            low=_to_decimal(alpaca_bar.low),
            close=_to_decimal(alpaca_bar.close),
            volume=int(alpaca_bar.volume),
            timeframe=timeframe,
        )
    except (ValidationError, ValueError) as exc:
        logger.warning(
            "bar_normalization_failed",
            symbol=getattr(alpaca_bar, "symbol", "UNKNOWN"),
            error=str(exc),
        )
        return None


def normalize_quote(alpaca_quote: AlpacaQuote) -> Quote | None:
    """Convert an Alpaca Quote to an internal Quote model.

    Returns None if the data fails validation (logged as warning).
    """
    try:
        ts = _ensure_utc(alpaca_quote.timestamp)

        if _is_future_timestamp(ts):
            logger.warning(
                "quote_future_timestamp",
                symbol=alpaca_quote.symbol,
                timestamp=ts.isoformat(),
            )
            return None

        return Quote(
            symbol=alpaca_quote.symbol,
            timestamp=ts,
            bid=_to_decimal(alpaca_quote.bid_price),
            ask=_to_decimal(alpaca_quote.ask_price),
            bid_size=int(alpaca_quote.bid_size),
            ask_size=int(alpaca_quote.ask_size),
        )
    except (ValidationError, ValueError) as exc:
        logger.warning(
            "quote_normalization_failed",
            symbol=getattr(alpaca_quote, "symbol", "UNKNOWN"),
            error=str(exc),
        )
        return None


def normalize_trade(alpaca_trade: AlpacaTrade) -> Trade | None:
    """Convert an Alpaca Trade to an internal Trade model.

    Returns None if the data fails validation (logged as warning).
    """
    try:
        ts = _ensure_utc(alpaca_trade.timestamp)

        if _is_future_timestamp(ts):
            logger.warning(
                "trade_future_timestamp",
                symbol=alpaca_trade.symbol,
                timestamp=ts.isoformat(),
            )
            return None

        return Trade(
            symbol=alpaca_trade.symbol,
            timestamp=ts,
            price=_to_decimal(alpaca_trade.price),
            size=int(alpaca_trade.size),
            exchange=str(getattr(alpaca_trade, "exchange", "") or ""),
        )
    except (ValidationError, ValueError) as exc:
        logger.warning(
            "trade_normalization_failed",
            symbol=getattr(alpaca_trade, "symbol", "UNKNOWN"),
            error=str(exc),
        )
        return None


def classify_trading_status(
    status: AlpacaTradingStatus,
) -> EventType | None:
    """Classify an Alpaca TradingStatus as a halt or resume event.

    Returns EventType.TRADING_HALT, EventType.TRADING_RESUME, or None
    if the status code is unrecognized.
    """
    code = getattr(status, "status_code", "")
    if code in _HALT_STATUS_CODES:
        return EventType.TRADING_HALT
    if code in _RESUME_STATUS_CODES:
        return EventType.TRADING_RESUME

    logger.debug(
        "unknown_trading_status_code",
        symbol=getattr(status, "symbol", "UNKNOWN"),
        status_code=code,
        status_message=getattr(status, "status_message", ""),
    )
    return None
