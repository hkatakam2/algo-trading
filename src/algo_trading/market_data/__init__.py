"""Market data ingestion: Alpaca WebSocket handler and data normalizer."""

from algo_trading.market_data.handler import MarketDataHandler
from algo_trading.market_data.normalizer import (
    classify_trading_status,
    normalize_bar,
    normalize_quote,
    normalize_trade,
)

__all__ = [
    "MarketDataHandler",
    "classify_trading_status",
    "normalize_bar",
    "normalize_quote",
    "normalize_trade",
]
