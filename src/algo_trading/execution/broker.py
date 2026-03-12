"""Broker adapter interface and shared execution utilities."""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from threading import Lock
from typing import Protocol

from algo_trading.logging import get_logger
from algo_trading.order.models import AccountInfo, Order, OrderStatus, Position

logger = get_logger("ORDER")


class BrokerError(RuntimeError):
    """Base class for broker adapter errors."""


class CircuitBreakerOpenError(BrokerError):
    """Raised when the broker circuit breaker is open."""


class BrokerAlerter(Protocol):
    """Protocol for broker alert delivery."""

    def send_broker_alert(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, object],
    ) -> None: ...


class LoggerBrokerAlerter:
    """Default alerter that logs broker alerts."""

    def __init__(self) -> None:
        self._logger = get_logger("SYSTEM")

    def send_broker_alert(
        self,
        *,
        title: str,
        message: str,
        details: dict[str, object],
    ) -> None:
        self._logger.error(
            "broker_alert",
            title=title,
            message=message,
            details=details,
        )


@dataclass(frozen=True)
class BrokerOrderResult:
    """Result of a broker order submission."""

    broker_order_id: str
    status: OrderStatus
    submitted_at: datetime | None
    filled_qty: Decimal
    avg_fill_price: Decimal | None
    raw: object


@dataclass(frozen=True)
class OrderUpdate:
    """Normalized order update from broker streaming or polling."""

    broker_order_id: str
    status: OrderStatus
    event: str
    filled_qty: Decimal
    avg_fill_price: Decimal | None
    symbol: str | None
    client_order_id: str | None
    raw: object


class OrderUpdateHandler(Protocol):
    """Callable invoked for each order update event."""

    async def __call__(self, update: OrderUpdate) -> None: ...


class OrderStatusCallback(Protocol):
    """Callable invoked when a polled order status changes."""

    async def __call__(self, broker_order_id: str, status: OrderStatus) -> None: ...


class BrokerAdapter(ABC):
    """Abstract broker adapter interface."""

    @abstractmethod
    async def connect(self) -> bool: ...

    @abstractmethod
    async def disconnect(self) -> None: ...

    @abstractmethod
    async def get_account(self) -> AccountInfo: ...

    @abstractmethod
    async def get_positions(self) -> list[Position]: ...

    @abstractmethod
    async def submit_order(self, order: Order) -> BrokerOrderResult: ...

    @abstractmethod
    async def cancel_order(self, broker_order_id: str) -> bool: ...

    @abstractmethod
    async def get_order_status(self, broker_order_id: str) -> OrderStatus: ...

    @abstractmethod
    async def subscribe_order_updates(self, callback: OrderUpdateHandler) -> None: ...


class RateLimiter:
    """Async rate limiter using a sliding window."""

    def __init__(self, max_calls: int, interval_seconds: float = 60.0) -> None:
        if max_calls <= 0:
            msg = "max_calls must be positive"
            raise ValueError(msg)
        self._max_calls = max_calls
        self._interval = interval_seconds
        self._calls: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Wait until a call is allowed under the limit."""
        while True:
            async with self._lock:
                now = time.monotonic()
                while self._calls and (now - self._calls[0]) >= self._interval:
                    self._calls.popleft()

                if len(self._calls) < self._max_calls:
                    self._calls.append(now)
                    return

                wait_for = self._interval - (now - self._calls[0])

            if wait_for > 0:
                await asyncio.sleep(wait_for)


class CircuitBreaker:
    """Simple circuit breaker for broker API errors."""

    def __init__(
        self,
        *,
        threshold: int = 3,
        alerter: BrokerAlerter | None = None,
        name: str = "broker",
    ) -> None:
        if threshold < 1:
            msg = "threshold must be >= 1"
            raise ValueError(msg)
        self._threshold = threshold
        self._alerter = alerter or LoggerBrokerAlerter()
        self._name = name
        self._lock = Lock()
        self._error_count = 0
        self._open = False
        self._opened_at: datetime | None = None
        self._last_error: str | None = None

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def error_count(self) -> int:
        return self._error_count

    def record_success(self) -> None:
        with self._lock:
            if self._error_count > 0:
                self._error_count = 0

    def record_error(self, exc: Exception, *, context: str | None = None) -> None:
        with self._lock:
            self._error_count += 1
            self._last_error = f"{type(exc).__name__}: {exc}"
            if self._error_count < self._threshold or self._open:
                return

            self._open = True
            self._opened_at = datetime.now(tz=UTC)

        self._alerter.send_broker_alert(
            title="Broker circuit breaker opened",
            message=f"{self._name} had {self._error_count} consecutive errors",
            details={
                "context": context or "unknown",
                "error_count": self._error_count,
                "opened_at": self._opened_at.isoformat() if self._opened_at else None,
                "last_error": self._last_error,
            },
        )

        logger.error(
            "broker_circuit_breaker_open",
            name=self._name,
            error_count=self._error_count,
            context=context,
            last_error=self._last_error,
        )

    def reset(self, *, reason: str) -> None:
        with self._lock:
            self._open = False
            self._error_count = 0
            self._opened_at = None
            self._last_error = None

        logger.warning("broker_circuit_breaker_reset", name=self._name, reason=reason)

    def assert_closed(self) -> None:
        if self._open:
            raise CircuitBreakerOpenError("Broker circuit breaker is open")
