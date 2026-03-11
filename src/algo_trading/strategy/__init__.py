"""Strategy plugin system — interface, models, engine, and context."""

from algo_trading.strategy.base import Strategy
from algo_trading.strategy.engine import StrategyEngine
from algo_trading.strategy.models import (
    PositionInfo,
    Signal,
    SignalType,
    SignalUrgency,
    StrategyContext,
    StrategyPluginConfig,
)

__all__ = [
    "PositionInfo",
    "Signal",
    "SignalType",
    "SignalUrgency",
    "Strategy",
    "StrategyContext",
    "StrategyEngine",
    "StrategyPluginConfig",
]
