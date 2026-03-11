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
from algo_trading.strategy.sma_crossover import SMACrossover

__all__ = [
    "PositionInfo",
    "SMACrossover",
    "Signal",
    "SignalType",
    "SignalUrgency",
    "Strategy",
    "StrategyContext",
    "StrategyEngine",
    "StrategyPluginConfig",
]
