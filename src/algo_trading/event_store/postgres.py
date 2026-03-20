"""PostgreSQL implementation of the EventStore.

Uses asyncpg for high-performance async writes and queries against the
``events`` table. Falls back to JSONL file logging when PostgreSQL is
unreachable, ensuring no events are lost.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg

from algo_trading.config.models import DatabaseConfig
from algo_trading.event_store.base import EventStore
from algo_trading.logging import get_logger
from algo_trading.shared.models import Event, EventType

logger = get_logger("SYSTEM")

# SQL statements
_INSERT_EVENT = """
    INSERT INTO events (event_type, timestamp, source, payload, strategy_id, symbol, correlation_id)
    VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7)
    RETURNING id
"""

_REPLAY_BASE = """
    SELECT id, event_type, timestamp, source, payload, strategy_id, symbol, correlation_id
    FROM events
    WHERE 1=1
"""

_COUNT_BASE = """
    SELECT COUNT(*) FROM events WHERE 1=1
"""

# Fallback file name
_FALLBACK_FILE = "event_store_fallback.jsonl"


class PostgresEventStore(EventStore):
    """Event store backed by PostgreSQL.

    Features
    --------
    - Async writes via asyncpg connection pool
    - Batch inserts using ``COPY`` for high throughput
    - Event replay with flexible filtering (time, type, symbol, strategy)
    - Graceful fallback: logs events to a JSONL file when PostgreSQL is down
    - Automatic reconnection on next write attempt

    Parameters
    ----------
    config:
        PostgreSQL connection configuration.
    fallback_dir:
        Directory for fallback JSONL files. Defaults to ``./logs``.
    """

    def __init__(
        self,
        config: DatabaseConfig,
        *,
        fallback_dir: Path | None = None,
    ) -> None:
        self._config = config
        self._pool: asyncpg.Pool[asyncpg.Record] | None = None
        self._connected = False

        self._fallback_dir = fallback_dir or Path("logs")
        self._fallback_dir.mkdir(parents=True, exist_ok=True)
        self._fallback_path = self._fallback_dir / _FALLBACK_FILE

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Create the asyncpg connection pool."""
        if self._pool is not None:
            return

        try:
            dsn = self._config.get_dsn()
            self._pool = await asyncpg.create_pool(
                dsn,
                min_size=self._config.min_pool_size,
                max_size=self._config.max_pool_size,
                statement_cache_size=self._config.statement_cache_size,
            )
            self._connected = True
            logger.info("event_store_started", backend="postgresql")

        except (OSError, asyncpg.PostgresError) as exc:
            self._connected = False
            logger.warning("event_store_connect_failed", error=str(exc))
            raise

    async def stop(self) -> None:
        """Close the connection pool."""
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
            self._connected = False
            logger.info("event_store_stopped")

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    async def write(self, event: Event) -> int | None:
        """Persist a single event to PostgreSQL.

        Falls back to file logging if the database is unreachable.
        """
        try:
            if self._pool is None:
                await self.start()

            assert self._pool is not None
            row_id: int = await self._pool.fetchval(
                _INSERT_EVENT,
                event.event_type.value,
                event.timestamp,
                event.source,
                json.dumps(event.payload, default=str),
                event.strategy_id,
                event.symbol,
                UUID(event.correlation_id) if event.correlation_id else None,
            )
            return row_id

        except (OSError, asyncpg.PostgresError) as exc:
            self._connected = False
            logger.warning(
                "event_store_write_fallback",
                event_type=event.event_type.value,
                event_id=event.id,
                error=str(exc),
            )
            self._write_fallback(event)
            return None

    async def write_batch(self, events: list[Event]) -> int:
        """Persist a batch of events to PostgreSQL.

        Uses ``executemany`` for efficient batch insertion.
        Falls back to file logging if the database is unreachable.
        """
        if not events:
            return 0

        try:
            if self._pool is None:
                await self.start()

            assert self._pool is not None
            rows = [
                (
                    event.event_type.value,
                    event.timestamp,
                    event.source,
                    json.dumps(event.payload, default=str),
                    event.strategy_id,
                    event.symbol,
                    UUID(event.correlation_id) if event.correlation_id else None,
                )
                for event in events
            ]

            async with self._pool.acquire() as conn:
                await conn.executemany(
                    _INSERT_EVENT.replace("RETURNING id", ""),
                    rows,
                )

            return len(events)

        except (OSError, asyncpg.PostgresError) as exc:
            self._connected = False
            logger.warning(
                "event_store_write_batch_fallback",
                batch_size=len(events),
                error=str(exc),
            )
            for event in events:
                self._write_fallback(event)
            return 0

    # ------------------------------------------------------------------
    # Replay
    # ------------------------------------------------------------------

    async def replay(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        event_type: EventType | None = None,
        symbol: str | None = None,
        strategy_id: str | None = None,
        limit: int = 10000,
    ) -> list[Event]:
        """Query events with flexible filtering."""
        if self._pool is None:
            await self.start()

        assert self._pool is not None

        query = _REPLAY_BASE
        params: list[Any] = []
        param_idx = 0

        if start is not None:
            param_idx += 1
            query += f" AND timestamp >= ${param_idx}"
            params.append(start)

        if end is not None:
            param_idx += 1
            query += f" AND timestamp < ${param_idx}"
            params.append(end)

        if event_type is not None:
            param_idx += 1
            query += f" AND event_type = ${param_idx}"
            params.append(event_type.value)

        if symbol is not None:
            param_idx += 1
            query += f" AND symbol = ${param_idx}"
            params.append(symbol.upper())

        if strategy_id is not None:
            param_idx += 1
            query += f" AND strategy_id = ${param_idx}"
            params.append(strategy_id)

        param_idx += 1
        query += f" ORDER BY timestamp ASC LIMIT ${param_idx}"
        params.append(limit)

        rows = await self._pool.fetch(query, *params)
        return [self._row_to_event(row) for row in rows]

    async def replay_multi(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        event_types: list[EventType] | None = None,
        symbol: str | None = None,
        strategy_id: str | None = None,
        limit: int = 100000,
    ) -> list[Event]:
        """Query events matching any of the given event types in one round-trip."""
        if self._pool is None:
            await self.start()

        assert self._pool is not None

        query = _REPLAY_BASE
        params: list[Any] = []
        param_idx = 0

        if start is not None:
            param_idx += 1
            query += f" AND timestamp >= ${param_idx}"
            params.append(start)

        if end is not None:
            param_idx += 1
            query += f" AND timestamp < ${param_idx}"
            params.append(end)

        if event_types:
            placeholders = ", ".join(f"${param_idx + i + 1}" for i in range(len(event_types)))
            query += f" AND event_type IN ({placeholders})"
            for et in event_types:
                param_idx += 1
                params.append(et.value)

        if symbol is not None:
            param_idx += 1
            query += f" AND symbol = ${param_idx}"
            params.append(symbol.upper())

        if strategy_id is not None:
            param_idx += 1
            query += f" AND strategy_id = ${param_idx}"
            params.append(strategy_id)

        param_idx += 1
        query += f" ORDER BY timestamp ASC LIMIT ${param_idx}"
        params.append(limit)

        rows = await self._pool.fetch(query, *params)
        return [self._row_to_event(row) for row in rows]

    # ------------------------------------------------------------------
    # Count
    # ------------------------------------------------------------------

    async def count(
        self,
        *,
        event_type: EventType | None = None,
        symbol: str | None = None,
        strategy_id: str | None = None,
    ) -> int:
        """Count events matching filters."""
        if self._pool is None:
            await self.start()

        assert self._pool is not None

        query = _COUNT_BASE
        params: list[Any] = []
        param_idx = 0

        if event_type is not None:
            param_idx += 1
            query += f" AND event_type = ${param_idx}"
            params.append(event_type.value)

        if symbol is not None:
            param_idx += 1
            query += f" AND symbol = ${param_idx}"
            params.append(symbol.upper())

        if strategy_id is not None:
            param_idx += 1
            query += f" AND strategy_id = ${param_idx}"
            params.append(strategy_id)

        result: int = await self._pool.fetchval(query, *params)
        return result

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def is_connected(self) -> bool:
        """Whether the event store has a live PostgreSQL connection."""
        return self._connected and self._pool is not None

    @property
    def fallback_path(self) -> Path:
        """Path to the fallback JSONL file."""
        return self._fallback_path

    # ------------------------------------------------------------------
    # Internal: fallback
    # ------------------------------------------------------------------

    def _write_fallback(self, event: Event) -> None:
        """Write an event to a JSONL fallback file when PostgreSQL is down."""
        record = {
            "fallback_timestamp": datetime.now(tz=UTC).isoformat(),
            "id": event.id,
            "event_type": event.event_type.value,
            "timestamp": event.timestamp.isoformat(),
            "source": event.source,
            "correlation_id": event.correlation_id,
            "payload": event.payload,
            "strategy_id": event.strategy_id,
            "symbol": event.symbol,
        }
        try:
            with open(self._fallback_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, default=str) + "\n")
        except OSError:
            logger.exception("event_store_fallback_write_failed", event_id=event.id)

    # ------------------------------------------------------------------
    # Internal: row conversion
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_event(row: asyncpg.Record) -> Event:
        """Convert a database row to an Event model."""
        payload = row["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)

        correlation_id = row["correlation_id"]
        if isinstance(correlation_id, UUID):
            correlation_id = str(correlation_id)

        return Event(
            id=str(row["id"]),
            event_type=row["event_type"],
            timestamp=row["timestamp"],
            source=row["source"],
            correlation_id=correlation_id or "",
            payload=payload if payload else {},
            strategy_id=row["strategy_id"],
            symbol=row["symbol"],
        )
