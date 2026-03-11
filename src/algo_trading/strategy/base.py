"""Strategy abstract base class — the plugin contract.

Every strategy in the system must subclass ``Strategy`` and implement
its abstract methods. The strategy engine (plugin host) calls these
methods at the appropriate lifecycle points.

Plugin Contract Rules
=====================

1. **Strategies are pure functions of data.**
   ``on_bar()`` and ``on_tick()`` receive market data and return zero or
   more ``Signal`` objects. That is the *only* side-effect-free output.

2. **No external access.**
   Strategies must NOT access brokers, databases, the network, the
   filesystem, or the notification system. All state they need is
   provided via ``StrategyContext`` at startup and via method arguments
   during execution.

3. **Signals are requests, not orders.**
   A ``Signal`` is a *suggestion* to trade. The risk manager may reject
   it, and the order manager decides execution details. Strategies must
   not assume their signals will be executed.

4. **Deterministic replay.**
   Given the same sequence of bars/ticks/fills, a strategy must produce
   the same signals. Avoid wall-clock time, random numbers, or other
   non-deterministic inputs (unless seeded via config parameters).

5. **Lightweight and fast.**
   ``on_bar()`` and ``on_tick()`` are on the hot path. They should
   complete in < 1 ms for typical workloads. Heavy computation (ML
   inference, large-window calculations) should be pre-computed during
   ``on_start()`` warmup or amortised across ticks.

6. **Graceful shutdown.**
   ``on_stop()`` is called when the market closes or the system shuts
   down. Strategies may return final exit signals here (e.g., flatten
   positions at end of day).

7. **Fill awareness.**
   ``on_fill()`` notifies the strategy when one of its signals was
   executed. Strategies can use this to update internal tracking (e.g.,
   number of open positions) but must not assume every signal produces
   a fill.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from decimal import Decimal

from algo_trading.shared.models import Bar, Quote
from algo_trading.strategy.models import (
    Signal,
    StrategyContext,
    StrategyPluginConfig,
)


class Strategy(ABC):
    """Abstract base class that all strategy plugins must implement.

    Lifecycle
    ---------
    1. Engine instantiates the strategy (``__init__``).
    2. Engine calls ``on_start(context)`` with config, warmup data,
       and current positions.
    3. During market hours the engine routes data:
       - ``on_bar(symbol, bar)`` for each completed candlestick
       - ``on_tick(symbol, quote)`` for each quote update
       - ``on_fill(symbol, fill_price, fill_quantity, signal_id)``
         when one of this strategy's signals is executed
    4. At shutdown (market close or system stop), ``on_stop()`` is called.

    Subclasses store whatever internal state they need (indicator buffers,
    position counts, etc.) as instance attributes.
    """

    def __init__(self, config: StrategyPluginConfig) -> None:
        self._config = config
        self._strategy_id = config.name

    # -- Read-only properties -------------------------------------------------

    @property
    def strategy_id(self) -> str:
        """Unique identifier for this strategy instance."""
        return self._strategy_id

    @property
    def config(self) -> StrategyPluginConfig:
        """This strategy's configuration (name, symbols, parameters)."""
        return self._config

    # -- Lifecycle methods (called by the strategy engine) --------------------

    @abstractmethod
    def on_start(self, context: StrategyContext) -> list[Signal]:
        """Called once when the strategy is activated.

        Use this to:
        - Initialise indicator buffers from ``context.warmup_bars``
        - Note existing positions from ``context.positions``
        - Optionally return signals (e.g., exit stale positions)

        Parameters
        ----------
        context:
            Startup context with config, historical bars, and positions.

        Returns
        -------
        list[Signal]
            Zero or more signals to emit immediately on start.
        """

    @abstractmethod
    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]:
        """Called for each completed bar matching this strategy's symbols.

        This is the primary decision point for bar-based strategies.

        Parameters
        ----------
        symbol:
            The symbol this bar belongs to.
        bar:
            The completed OHLCV bar.

        Returns
        -------
        list[Signal]
            Zero or more trading signals.
        """

    @abstractmethod
    def on_tick(self, symbol: str, quote: Quote) -> list[Signal]:
        """Called for each quote update matching this strategy's symbols.

        Tick-based strategies implement their logic here. Bar-based
        strategies can return an empty list.

        Parameters
        ----------
        symbol:
            The symbol this quote belongs to.
        quote:
            The latest bid/ask quote.

        Returns
        -------
        list[Signal]
            Zero or more trading signals.
        """

    @abstractmethod
    def on_fill(
        self,
        symbol: str,
        fill_price: Decimal,
        fill_quantity: int,
        signal_id: str,
    ) -> list[Signal]:
        """Called when a signal from this strategy is filled (fully or partially).

        Use this to update internal state (e.g., tracking open position
        count). May optionally return follow-up signals (e.g., adjust
        stop-loss after partial fill).

        Parameters
        ----------
        symbol:
            The filled symbol.
        fill_price:
            The actual execution price (Decimal).
        fill_quantity:
            Number of shares filled (positive).
        signal_id:
            The ``Signal.id`` that generated this fill.

        Returns
        -------
        list[Signal]
            Zero or more follow-up signals.
        """

    @abstractmethod
    def on_stop(self) -> list[Signal]:
        """Called when the strategy is being shut down.

        Use this to emit final exit signals (e.g., close all positions
        at end of day) or perform cleanup.

        Returns
        -------
        list[Signal]
            Zero or more final signals (typically EXIT signals).
        """
