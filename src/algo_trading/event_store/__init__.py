"""Event Store — persistent event storage for audit, replay, and debugging.

Provides an abstract EventStore interface with a PostgreSQL implementation
and an EventWriter that bridges Redis Streams to the database.
"""

from algo_trading.event_store.base import EventStore
from algo_trading.event_store.postgres import PostgresEventStore
from algo_trading.event_store.writer import EventWriter

__all__ = ["EventStore", "EventWriter", "PostgresEventStore"]
