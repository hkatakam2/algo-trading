"""Event bus abstraction for the algo-trading system.

Provides a publish/subscribe event bus backed by Redis Streams,
with automatic fallback to file-based logging on connection failure.
"""

from algo_trading.event_bus.base import EventBus, EventHandler, Subscription
from algo_trading.event_bus.hot_path import HotPathEventBus
from algo_trading.event_bus.in_process import InProcessEventBus
from algo_trading.event_bus.redis_streams import RedisStreamsEventBus

__all__ = [
    "EventBus",
    "EventHandler",
    "HotPathEventBus",
    "InProcessEventBus",
    "RedisStreamsEventBus",
    "Subscription",
]
