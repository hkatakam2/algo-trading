"""Redis Streams implementation of the EventBus.

Uses Redis Streams (XADD/XREADGROUP/XACK) for durable, ordered event
delivery with consumer group support. Falls back to file-based logging
when Redis is unreachable.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import redis.asyncio as aioredis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

from algo_trading.config.models import RedisConfig
from algo_trading.event_bus.base import EventBus, EventHandler, Subscription
from algo_trading.logging import get_logger
from algo_trading.shared.models import Event

logger = get_logger("SYSTEM")

# How long XREADGROUP blocks waiting for new messages (ms)
_READ_BLOCK_MS = 2000

# How many messages to read per batch
_READ_COUNT = 100

# Delay between reconnection attempts (seconds)
_RECONNECT_DELAY_BASE = 1.0
_RECONNECT_DELAY_MAX = 30.0

# Fallback file name
_FALLBACK_FILE = "event_bus_fallback.jsonl"


class RedisStreamsEventBus(EventBus):
    """Event bus backed by Redis Streams.

    Features
    --------
    - Durable, ordered event delivery via Redis Streams
    - Consumer groups for load-balanced, at-least-once delivery
    - Automatic stream trimming (MAXLEN) to bound memory usage
    - Graceful fallback: logs events to a JSONL file when Redis is down
    - Automatic reconnection with exponential backoff

    Parameters
    ----------
    config:
        Redis connection configuration.
    fallback_dir:
        Directory for fallback JSONL files. Defaults to ``./logs``.
    """

    def __init__(
        self,
        config: RedisConfig,
        *,
        fallback_dir: Path | None = None,
    ) -> None:
        self._config = config
        self._redis: aioredis.Redis[bytes] | None = None
        self._subscriptions: list[Subscription] = []
        self._consume_tasks: list[asyncio.Task[None]] = []
        self._running = False
        self._connected = False

        self._fallback_dir = fallback_dir or Path("logs")
        self._fallback_dir.mkdir(parents=True, exist_ok=True)
        self._fallback_path = self._fallback_dir / _FALLBACK_FILE

        # Track created consumer groups to avoid duplicate creation
        self._created_groups: set[tuple[str, str]] = set()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Connect to Redis and start consuming registered streams."""
        if self._running:
            return

        try:
            await self._connect()
            await self._cleanup_stale_consumers()
        except (RedisConnectionError, RedisTimeoutError, OSError):
            logger.warning("event_bus_start_degraded", backend="redis_streams")
        self._running = True

        # Start consumer tasks for existing subscriptions
        for sub in self._subscriptions:
            task = asyncio.create_task(
                self._consume_loop(sub),
                name=f"eventbus-consume-{sub.stream}-{sub.group or 'all'}",
            )
            self._consume_tasks.append(task)

        logger.info(
            "event_bus_started",
            backend="redis_streams",
            subscriptions=len(self._subscriptions),
        )

    async def stop(self) -> None:
        """Stop all consumer tasks and close the Redis connection."""
        if not self._running:
            return

        self._running = False

        # Cancel all consumer tasks
        for task in self._consume_tasks:
            task.cancel()

        if self._consume_tasks:
            await asyncio.gather(*self._consume_tasks, return_exceptions=True)
        self._consume_tasks.clear()

        # Close Redis connection
        if self._redis is not None:
            await self._redis.close()
            self._redis = None
            self._connected = False

        self._created_groups.clear()

        logger.info("event_bus_stopped")

    # ------------------------------------------------------------------
    # Publish
    # ------------------------------------------------------------------

    async def publish(self, stream: str, event: Event) -> str:
        """Publish an event to a Redis Stream.

        Falls back to file logging if Redis is unreachable.
        """
        fields = self._serialize_event(event)

        try:
            if not self._connected:
                await self._connect()

            assert self._redis is not None
            message_id: bytes = await self._redis.xadd(
                stream,
                fields,
                maxlen=self._config.max_stream_length,
                approximate=True,
            )
            return message_id.decode() if isinstance(message_id, bytes) else str(message_id)

        except (RedisConnectionError, RedisTimeoutError, OSError) as exc:
            self._connected = False
            logger.warning(
                "event_bus_publish_fallback",
                stream=stream,
                event_type=event.event_type.value,
                event_id=event.id,
                error=str(exc),
            )
            return self._write_fallback(stream, event)

    # ------------------------------------------------------------------
    # Subscribe
    # ------------------------------------------------------------------

    async def subscribe(
        self,
        stream: str,
        handler: EventHandler,
        *,
        group: str | None = None,
        consumer: str | None = None,
    ) -> Subscription:
        """Register a handler for events on a stream.

        If a consumer group is specified, the group is created on Redis
        (idempotent). Messages must be acknowledged after processing.
        """
        if group and not consumer:
            consumer = f"consumer-{uuid.uuid4().hex[:8]}"

        sub = Subscription(
            stream=stream,
            handler=handler,
            group=group,
            consumer=consumer,
        )
        self._subscriptions.append(sub)

        # Create consumer group if needed
        if group:
            try:
                await self._ensure_consumer_group(stream, group)
            except (RedisConnectionError, RedisTimeoutError, OSError):
                logger.warning(
                    "event_bus_consumer_group_degraded",
                    stream=stream,
                    group=group,
                )

        # If already running, start a consumer task immediately
        if self._running:
            task = asyncio.create_task(
                self._consume_loop(sub),
                name=f"eventbus-consume-{stream}-{group or 'all'}",
            )
            self._consume_tasks.append(task)

        logger.info(
            "event_bus_subscribed",
            stream=stream,
            group=group,
            consumer=consumer,
        )
        return sub

    # ------------------------------------------------------------------
    # Acknowledge
    # ------------------------------------------------------------------

    async def acknowledge(self, stream: str, group: str, message_id: str) -> None:
        """Acknowledge a message in a consumer group."""
        try:
            if not self._connected:
                await self._connect()

            assert self._redis is not None
            await self._redis.xack(stream, group, message_id)  # type: ignore[no-untyped-call]

        except (RedisConnectionError, RedisTimeoutError, OSError) as exc:
            logger.warning(
                "event_bus_ack_failed",
                stream=stream,
                group=group,
                message_id=message_id,
                error=str(exc),
            )
            self._connected = False

    # ------------------------------------------------------------------
    # Consumer group management
    # ------------------------------------------------------------------

    async def _ensure_consumer_group(self, stream: str, group: str) -> None:
        """Create a consumer group, ignoring if it already exists.

        Creates the stream with MKSTREAM if it doesn't exist.
        Uses ``$`` as the start ID so new groups only see messages
        published after creation (not the entire backlog).
        """
        key = (stream, group)
        if key in self._created_groups:
            return

        try:
            if not self._connected:
                await self._connect()

            assert self._redis is not None
            await self._redis.xgroup_create(
                stream,
                group,
                id="$",
                mkstream=True,
            )
            self._created_groups.add(key)
            logger.info("consumer_group_created", stream=stream, group=group)

        except ResponseError as exc:
            if "BUSYGROUP" in str(exc):
                # Group already exists — expected in normal operation
                self._created_groups.add(key)
            else:
                raise

        except (RedisConnectionError, RedisTimeoutError, OSError) as exc:
            logger.warning(
                "consumer_group_create_failed",
                stream=stream,
                group=group,
                error=str(exc),
            )
            self._connected = False

    async def pending_count(self, stream: str, group: str) -> int:
        """Return the number of pending (unacknowledged) messages for a group."""
        try:
            if not self._connected:
                await self._connect()

            assert self._redis is not None
            info = await self._redis.xpending(stream, group)  # type: ignore[no-untyped-call]
            # xpending returns a dict with 'pending' count
            return int(info.get("pending", 0)) if isinstance(info, dict) else 0

        except (RedisConnectionError, RedisTimeoutError, ResponseError, OSError):
            return 0

    # ------------------------------------------------------------------
    # Internal: stale consumer cleanup
    # ------------------------------------------------------------------

    async def _cleanup_stale_consumers(self) -> None:
        """Remove idle consumers and acknowledge their pending messages.

        On each restart, new consumer names are created but old ones linger
        with unacknowledged messages that will never be processed.  This
        method detects consumers idle for more than 60 seconds and
        acknowledges their pending messages so they stop being redelivered.
        """
        if not self._connected or self._redis is None:
            return

        idle_threshold_ms = 60_000  # 60 seconds

        # Discover all streams that have consumer groups
        known_streams = ["market_data", "signals", "orders", "risk", "positions", "system"]

        for stream in known_streams:
            try:
                groups_info = await self._redis.xinfo_groups(stream)  # type: ignore[no-untyped-call]
            except (ResponseError, RedisConnectionError, RedisTimeoutError, OSError):
                continue

            for group_info in groups_info:
                group_name = (
                    group_info.get("name", b"").decode()
                    if isinstance(group_info.get("name"), bytes)
                    else str(group_info.get("name", ""))
                )
                if not group_name:
                    continue

                try:
                    consumers_info = await self._redis.xinfo_consumers(stream, group_name)  # type: ignore[no-untyped-call]
                except (ResponseError, RedisConnectionError, RedisTimeoutError, OSError):
                    continue

                for consumer_info in consumers_info:
                    consumer_name = (
                        consumer_info.get("name", b"").decode()
                        if isinstance(consumer_info.get("name"), bytes)
                        else str(consumer_info.get("name", ""))
                    )
                    idle_ms = int(consumer_info.get("idle", 0))
                    pending = int(consumer_info.get("pending", 0))

                    if idle_ms < idle_threshold_ms:
                        continue

                    # Acknowledge all pending messages for this stale consumer
                    if pending > 0:
                        try:
                            # Claim messages then acknowledge them
                            claimed = await self._redis.xautoclaim(
                                stream,
                                group_name,
                                consumer_name,
                                min_idle_time=idle_threshold_ms,
                                start_id="0-0",
                                count=pending,
                            )
                            # xautoclaim returns (next_start_id, [(id, fields), ...], [deleted_ids])
                            if claimed and len(claimed) >= 2:
                                msg_ids = [msg_id for msg_id, _fields in claimed[1]]
                                if msg_ids:
                                    await self._redis.xack(stream, group_name, *msg_ids)  # type: ignore[no-untyped-call]

                            logger.info(
                                "stale_consumer_messages_acked",
                                stream=stream,
                                group=group_name,
                                consumer=consumer_name,
                                pending_acked=pending,
                                idle_ms=idle_ms,
                            )
                        except (ResponseError, RedisConnectionError, RedisTimeoutError, OSError):
                            logger.debug(
                                "stale_consumer_ack_failed",
                                stream=stream,
                                consumer=consumer_name,
                                exc_info=True,
                            )

                    # Delete the stale consumer
                    try:
                        await self._redis.xgroup_delconsumer(stream, group_name, consumer_name)  # type: ignore[no-untyped-call]
                        logger.info(
                            "stale_consumer_removed",
                            stream=stream,
                            group=group_name,
                            consumer=consumer_name,
                            idle_ms=idle_ms,
                        )
                    except (ResponseError, RedisConnectionError, RedisTimeoutError, OSError):
                        logger.debug(
                            "stale_consumer_remove_failed",
                            stream=stream,
                            consumer=consumer_name,
                            exc_info=True,
                        )

    # ------------------------------------------------------------------
    # Internal: consume loop
    # ------------------------------------------------------------------

    async def _consume_loop(self, sub: Subscription) -> None:
        """Background task that reads and dispatches events for a subscription."""
        reconnect_delay = _RECONNECT_DELAY_BASE

        while self._running:
            try:
                messages = await self._read_messages(sub)

                if messages:
                    reconnect_delay = _RECONNECT_DELAY_BASE  # reset on success
                    for msg_id, fields in messages:
                        await self._dispatch(sub, msg_id, fields)

            except asyncio.CancelledError:
                break

            except (RedisConnectionError, RedisTimeoutError, OSError) as exc:
                self._connected = False
                logger.warning(
                    "event_bus_consume_error",
                    stream=sub.stream,
                    group=sub.group,
                    error=str(exc),
                    retry_in=reconnect_delay,
                )
                await asyncio.sleep(reconnect_delay)
                reconnect_delay = min(reconnect_delay * 2, _RECONNECT_DELAY_MAX)

                # Try to reconnect
                try:
                    await self._connect()
                    if sub.group:
                        await self._ensure_consumer_group(sub.stream, sub.group)
                except (RedisConnectionError, RedisTimeoutError, OSError):
                    pass  # Will retry on next loop iteration

            except Exception:
                logger.exception(
                    "event_bus_consume_unexpected_error",
                    stream=sub.stream,
                    group=sub.group,
                )
                await asyncio.sleep(_RECONNECT_DELAY_BASE)

    async def _read_messages(self, sub: Subscription) -> list[tuple[str, dict[str, str]]]:
        """Read a batch of messages from a stream."""
        if not self._connected:
            await self._connect()

        assert self._redis is not None

        if sub.group and sub.consumer:
            # Consumer group read: get undelivered messages
            response = await self._redis.xreadgroup(
                groupname=sub.group,
                consumername=sub.consumer,
                streams={sub.stream: ">"},
                count=_READ_COUNT,
                block=_READ_BLOCK_MS,
            )
        else:
            # Simple read: get all new messages (using $)
            # For non-group reads we use XREAD with the latest ID
            last_id = getattr(sub, "_last_id", "$")
            response = await self._redis.xread(
                streams={sub.stream: last_id},
                count=_READ_COUNT,
                block=_READ_BLOCK_MS,
            )

        if not response:
            return []

        # response format: [[stream_name, [(id, fields), ...]]]
        results: list[tuple[str, dict[str, str]]] = []
        for _stream_name, messages in response:
            for msg_id_raw, fields_raw in messages:
                msg_id = msg_id_raw.decode() if isinstance(msg_id_raw, bytes) else str(msg_id_raw)
                fields = {
                    (k.decode() if isinstance(k, bytes) else str(k)): (
                        v.decode() if isinstance(v, bytes) else str(v)
                    )
                    for k, v in fields_raw.items()
                }
                results.append((msg_id, fields))

        return results

    async def _dispatch(
        self,
        sub: Subscription,
        msg_id: str,
        fields: dict[str, str],
    ) -> None:
        """Deserialize an event and call the subscription handler."""
        try:
            event = self._deserialize_event(fields)
            await sub.handler(event)

            # Auto-acknowledge after successful processing
            if sub.group:
                await self.acknowledge(sub.stream, sub.group, msg_id)

        except Exception:
            logger.exception(
                "event_bus_handler_error",
                stream=sub.stream,
                message_id=msg_id,
                event_type=fields.get("event_type", "unknown"),
            )
            # Do NOT acknowledge — message will be redelivered

    # ------------------------------------------------------------------
    # Internal: connection management
    # ------------------------------------------------------------------

    async def _connect(self) -> None:
        """Establish or re-establish the Redis connection."""
        if self._connected and self._redis is not None:
            return

        try:
            url = self._config.get_url()
            self._redis = aioredis.from_url(
                url,
                decode_responses=False,
                socket_connect_timeout=5.0,
                socket_timeout=5.0,
                retry_on_timeout=True,
            )
            # Verify connectivity
            await self._redis.ping()
            self._connected = True
            logger.info("event_bus_connected", url=url)

        except (RedisConnectionError, RedisTimeoutError, OSError) as exc:
            self._connected = False
            logger.warning("event_bus_connect_failed", error=str(exc))
            raise

    # ------------------------------------------------------------------
    # Internal: serialization
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize_event(event: Event) -> dict[str, str]:
        """Serialize an Event into a flat dict of strings for XADD."""
        return {
            "id": event.id,
            "event_type": event.event_type.value,
            "timestamp": event.timestamp.isoformat(),
            "source": event.source,
            "correlation_id": event.correlation_id,
            "payload": json.dumps(event.payload, default=str),
            "strategy_id": event.strategy_id or "",
            "symbol": event.symbol or "",
        }

    @staticmethod
    def _deserialize_event(fields: dict[str, str]) -> Event:
        """Reconstruct an Event from Redis Stream fields."""
        payload_str = fields.get("payload", "{}")
        payload = json.loads(payload_str) if payload_str else {}

        return Event(
            id=fields["id"],
            event_type=fields["event_type"],
            timestamp=datetime.fromisoformat(fields["timestamp"]),
            source=fields["source"],
            correlation_id=fields.get("correlation_id", ""),
            payload=payload,
            strategy_id=fields.get("strategy_id") or None,
            symbol=fields.get("symbol") or None,
        )

    # ------------------------------------------------------------------
    # Internal: file fallback
    # ------------------------------------------------------------------

    def _write_fallback(self, stream: str, event: Event) -> str:
        """Write an event to a JSONL fallback file when Redis is down.

        Returns a synthetic message ID based on the event ID.
        """
        record = {
            "stream": stream,
            "fallback_timestamp": datetime.now(tz=UTC).isoformat(),
            **self._serialize_event(event),
        }
        try:
            with open(self._fallback_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, default=str) + "\n")
        except OSError:
            logger.exception("event_bus_fallback_write_failed", event_id=event.id)

        return f"fallback-{event.id}"

    @property
    def connected(self) -> bool:
        """Whether the event bus currently has a live Redis connection."""
        return self._connected

    @property
    def fallback_path(self) -> Path:
        """Path to the fallback JSONL file."""
        return self._fallback_path
