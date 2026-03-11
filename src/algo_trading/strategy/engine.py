"""Strategy Engine — Plugin Host for strategy lifecycle and data routing.

The Strategy Engine is the runtime host for strategy plugins. It:
- Discovers and instantiates strategy plugins from configuration
- Subscribes to the market data stream and routes events to strategies
- Manages the full strategy lifecycle (start → data → stop)
- Collects signals and publishes them to the signals stream
- Routes fill events back to the originating strategy
- Serializes and restores strategy state across restarts
- Isolates strategy failures so one crash doesn't affect others
"""

from __future__ import annotations

import importlib
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from algo_trading.event_bus.base import EventBus
from algo_trading.logging import get_logger
from algo_trading.shared.models import Bar, Event, EventType, Quote, Timeframe
from algo_trading.strategy.base import Strategy
from algo_trading.strategy.models import (
    PositionInfo,
    Signal,
    StrategyContext,
    StrategyPluginConfig,
)

logger = get_logger("STRATEGY")

# Stream names
MARKET_DATA_STREAM = "market_data"
SIGNALS_STREAM = "signals"
ORDERS_STREAM = "orders"

# Consumer group for the strategy engine
_CONSUMER_GROUP = "strategy-engine"

# State directory for strategy serialization
_DEFAULT_STATE_DIR = Path("data/strategy_state")


class StrategyEngine:
    """Plugin host that manages strategy instances and routes market data.

    Parameters
    ----------
    event_bus:
        The event bus for subscribing to market data and publishing signals.
    strategies_config:
        Mapping of strategy name → plugin config dict from settings.
    max_concurrent_strategies:
        Maximum number of strategies that can run simultaneously.
    warmup_bars:
        Number of historical bars to provide to strategies on start.
    state_dir:
        Directory for persisting strategy state files.
    """

    def __init__(
        self,
        event_bus: EventBus,
        strategies_config: dict[str, dict[str, Any]],
        *,
        max_concurrent_strategies: int = 5,
        warmup_bars: int = 50,
        state_dir: Path | None = None,
    ) -> None:
        self._event_bus = event_bus
        self._strategies_config = strategies_config
        self._max_concurrent = max_concurrent_strategies
        self._warmup_bars_count = warmup_bars
        self._state_dir = state_dir or _DEFAULT_STATE_DIR

        # Active strategy instances keyed by strategy_id
        self._strategies: dict[str, Strategy] = {}

        # Symbol → list of strategy_ids that want data for that symbol
        self._symbol_routing: dict[str, list[str]] = {}

        # Signal ID → strategy_id for routing fill events back
        self._signal_to_strategy: dict[str, str] = {}

        self._running = False
        self._started = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(
        self,
        warmup_bars: dict[str, list[Bar]] | None = None,
        positions: dict[str, PositionInfo] | None = None,
    ) -> list[Signal]:
        """Start the strategy engine: load plugins, call on_start, subscribe to events.

        Parameters
        ----------
        warmup_bars:
            Historical bars keyed by symbol for strategy warmup.
            If None, strategies start with empty warmup data.
        positions:
            Current positions keyed by symbol, passed to strategies.

        Returns
        -------
        list[Signal]
            Any signals emitted by strategies during on_start.
        """
        if self._running:
            logger.warning("strategy_engine_already_running")
            return []

        warmup_bars = warmup_bars or {}
        positions = positions or {}

        # Load and instantiate strategy plugins
        self._load_strategies()

        if not self._strategies:
            logger.warning("no_strategies_loaded")

        # Build symbol routing table
        self._build_routing_table()

        self._running = True

        # Call on_start for each strategy
        all_signals: list[Signal] = []
        for _strategy_id, strategy in self._strategies.items():
            signals = await self._call_on_start(
                strategy,
                warmup_bars,
                positions,
            )
            all_signals.extend(signals)

        # Subscribe to market data and order fill events
        await self._event_bus.subscribe(
            MARKET_DATA_STREAM,
            self._handle_market_data_event,
            group=_CONSUMER_GROUP,
        )
        await self._event_bus.subscribe(
            ORDERS_STREAM,
            self._handle_order_event,
            group=_CONSUMER_GROUP,
        )

        # Publish any startup signals
        for signal in all_signals:
            await self._publish_signal(signal)

        self._started = True

        logger.info(
            "strategy_engine_started",
            strategies_loaded=len(self._strategies),
            symbols_routed=len(self._symbol_routing),
            startup_signals=len(all_signals),
        )
        return all_signals

    async def stop(self) -> list[Signal]:
        """Stop the strategy engine: call on_stop, save state, clean up.

        Returns
        -------
        list[Signal]
            Any final signals emitted by strategies during on_stop (e.g., exit signals).
        """
        if not self._running:
            return []

        self._running = False
        all_signals: list[Signal] = []

        # Call on_stop for each strategy
        for strategy_id, strategy in self._strategies.items():
            signals = self._safe_call(
                strategy_id,
                "on_stop",
                strategy.on_stop,
            )
            all_signals.extend(signals)

            # Save strategy state
            self._save_state(strategy)

        # Publish final signals
        for signal in all_signals:
            await self._publish_signal(signal)

        self._started = False

        logger.info(
            "strategy_engine_stopped",
            strategies=len(self._strategies),
            final_signals=len(all_signals),
        )

        # Clear internal state
        self._strategies.clear()
        self._symbol_routing.clear()
        self._signal_to_strategy.clear()

        return all_signals

    # ------------------------------------------------------------------
    # Strategy loading
    # ------------------------------------------------------------------

    def _load_strategies(self) -> None:
        """Discover and instantiate strategy plugins from config.

        Config format (in strategy.plugins):
            strategy_name:
                class: "module.path.ClassName"
                symbols: ["AAPL", "MSFT"]
                timeframe: "1m"
                parameters:
                    fast_period: 10
                    slow_period: 20
        """
        loaded = 0
        for name, plugin_cfg in self._strategies_config.items():
            if loaded >= self._max_concurrent:
                logger.warning(
                    "max_strategies_reached",
                    max=self._max_concurrent,
                    skipped=name,
                )
                break

            try:
                strategy = self._instantiate_strategy(name, plugin_cfg)
                self._strategies[strategy.strategy_id] = strategy
                loaded += 1

                logger.info(
                    "strategy_loaded",
                    strategy_id=strategy.strategy_id,
                    class_name=plugin_cfg.get("class", "unknown"),
                    symbols=strategy.config.symbols,
                    timeframe=strategy.config.timeframe.value,
                )
            except Exception:
                logger.exception(
                    "strategy_load_failed",
                    strategy_name=name,
                    class_name=plugin_cfg.get("class", "unknown"),
                )

    def _instantiate_strategy(
        self,
        name: str,
        plugin_cfg: dict[str, Any],
    ) -> Strategy:
        """Instantiate a single strategy from its config.

        Parameters
        ----------
        name:
            The strategy instance name (becomes strategy_id).
        plugin_cfg:
            Dict with 'class', 'symbols', 'timeframe', 'parameters'.

        Returns
        -------
        Strategy
            The instantiated strategy plugin.
        """
        class_path = plugin_cfg["class"]
        symbols = plugin_cfg.get("symbols", [])
        timeframe_str = plugin_cfg.get("timeframe", "1m")
        parameters = plugin_cfg.get("parameters", {})

        # Resolve the strategy class
        strategy_cls = self._resolve_class(class_path)

        # Build the plugin config
        config = StrategyPluginConfig(
            name=name,
            symbols=symbols,
            timeframe=Timeframe(timeframe_str),
            parameters=parameters,
        )

        return strategy_cls(config)

    @staticmethod
    def _resolve_class(class_path: str) -> type[Strategy]:
        """Import and return a Strategy subclass from a dotted path.

        Parameters
        ----------
        class_path:
            Fully qualified class name, e.g. "algo_trading.strategies.sma.SMACrossover".
        """
        module_path, _, class_name = class_path.rpartition(".")
        if not module_path:
            msg = f"Invalid class path '{class_path}': must be 'module.ClassName'"
            raise ValueError(msg)

        module = importlib.import_module(module_path)
        cls = getattr(module, class_name)

        if not (isinstance(cls, type) and issubclass(cls, Strategy)):
            msg = f"'{class_path}' is not a Strategy subclass"
            raise TypeError(msg)

        return cls

    # ------------------------------------------------------------------
    # Routing table
    # ------------------------------------------------------------------

    def _build_routing_table(self) -> None:
        """Build the symbol → strategies routing table."""
        self._symbol_routing.clear()
        for strategy_id, strategy in self._strategies.items():
            for symbol in strategy.config.symbols:
                self._symbol_routing.setdefault(symbol, []).append(strategy_id)

        logger.debug(
            "routing_table_built",
            routes=dict(self._symbol_routing),
        )

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    async def _handle_market_data_event(self, event: Event) -> None:
        """Route a market data event to the appropriate strategies."""
        if not self._running:
            return

        if event.event_type == EventType.BAR_ARRIVED:
            await self._route_bar(event)
        elif event.event_type == EventType.QUOTE_UPDATED:
            await self._route_quote(event)

    async def _route_bar(self, event: Event) -> None:
        """Parse a BAR_ARRIVED event and route to subscribed strategies."""
        symbol = event.symbol
        if not symbol or symbol not in self._symbol_routing:
            return

        bar = self._parse_bar(event.payload)
        if bar is None:
            return

        for strategy_id in self._symbol_routing[symbol]:
            strategy = self._strategies.get(strategy_id)
            if strategy is None:
                continue

            start_ns = time.monotonic_ns()
            signals = self._safe_call(
                strategy_id,
                "on_bar",
                strategy.on_bar,
                symbol,
                bar,
            )
            elapsed_us = (time.monotonic_ns() - start_ns) / 1000

            logger.debug(
                "strategy_on_bar",
                strategy_id=strategy_id,
                symbol=symbol,
                signals_count=len(signals),
                elapsed_us=round(elapsed_us, 1),
            )

            for signal in signals:
                self._signal_to_strategy[signal.id] = strategy_id
                await self._publish_signal(signal)

    async def _route_quote(self, event: Event) -> None:
        """Parse a QUOTE_UPDATED event and route to subscribed strategies."""
        symbol = event.symbol
        if not symbol or symbol not in self._symbol_routing:
            return

        quote = self._parse_quote(event.payload)
        if quote is None:
            return

        for strategy_id in self._symbol_routing[symbol]:
            strategy = self._strategies.get(strategy_id)
            if strategy is None:
                continue

            start_ns = time.monotonic_ns()
            signals = self._safe_call(
                strategy_id,
                "on_tick",
                strategy.on_tick,
                symbol,
                quote,
            )
            elapsed_us = (time.monotonic_ns() - start_ns) / 1000

            logger.debug(
                "strategy_on_tick",
                strategy_id=strategy_id,
                symbol=symbol,
                signals_count=len(signals),
                elapsed_us=round(elapsed_us, 1),
            )

            for signal in signals:
                self._signal_to_strategy[signal.id] = strategy_id
                await self._publish_signal(signal)

    async def _handle_order_event(self, event: Event) -> None:
        """Route fill events back to the originating strategy."""
        if not self._running:
            return

        if event.event_type not in (
            EventType.ORDER_FILLED,
            EventType.ORDER_PARTIALLY_FILLED,
        ):
            return

        payload = event.payload
        signal_id = str(payload.get("signal_id", ""))
        if not signal_id:
            return

        strategy_id = self._signal_to_strategy.get(signal_id) or str(payload.get("strategy_id", ""))
        if not strategy_id:
            return

        strategy = self._strategies.get(strategy_id)
        if strategy is None:
            return

        symbol = str(payload.get("symbol", event.symbol or ""))
        fill_price = Decimal(str(payload.get("fill_price", "0")))
        fill_quantity = int(str(payload.get("fill_quantity", 0)))

        if not symbol or fill_price <= 0 or fill_quantity <= 0:
            logger.warning(
                "invalid_fill_event",
                signal_id=signal_id,
                strategy_id=strategy_id,
                payload=payload,
            )
            return

        signals = self._safe_call(
            strategy_id,
            "on_fill",
            strategy.on_fill,
            symbol,
            fill_price,
            fill_quantity,
            signal_id,
        )

        logger.info(
            "strategy_on_fill",
            strategy_id=strategy_id,
            symbol=symbol,
            fill_price=str(fill_price),
            fill_quantity=fill_quantity,
            signal_id=signal_id,
            follow_up_signals=len(signals),
        )

        for signal in signals:
            self._signal_to_strategy[signal.id] = strategy_id
            await self._publish_signal(signal)

    # ------------------------------------------------------------------
    # Signal publishing
    # ------------------------------------------------------------------

    async def _publish_signal(self, signal: Signal) -> None:
        """Wrap a Signal in an Event and publish to the signals stream."""
        event = Event(
            event_type=EventType.SIGNAL_GENERATED,
            source="strategy_engine",
            strategy_id=signal.strategy_id,
            symbol=signal.symbol,
            payload={
                "signal_id": signal.id,
                "signal_type": signal.signal_type.value,
                "symbol": signal.symbol,
                "quantity": signal.quantity,
                "price": str(signal.price) if signal.price is not None else None,
                "stop_loss": str(signal.stop_loss) if signal.stop_loss is not None else None,
                "take_profit": str(signal.take_profit) if signal.take_profit is not None else None,
                "reason": signal.reason,
                "urgency": signal.urgency.value,
                "strategy_id": signal.strategy_id,
                "timestamp": signal.timestamp.isoformat(),
                "metadata": signal.metadata,
            },
        )
        await self._event_bus.publish(SIGNALS_STREAM, event)

        logger.info(
            "signal_published",
            signal_id=signal.id,
            signal_type=signal.signal_type.value,
            symbol=signal.symbol,
            quantity=signal.quantity,
            strategy_id=signal.strategy_id,
            reason=signal.reason,
        )

    # ------------------------------------------------------------------
    # Strategy lifecycle helpers
    # ------------------------------------------------------------------

    async def _call_on_start(
        self,
        strategy: Strategy,
        warmup_bars: dict[str, list[Bar]],
        positions: dict[str, PositionInfo],
    ) -> list[Signal]:
        """Build context and call on_start for a single strategy."""
        strategy_id = strategy.strategy_id

        # Filter warmup bars and positions to only this strategy's symbols
        strategy_symbols = set(strategy.config.symbols)
        filtered_warmup = {
            sym: bars for sym, bars in warmup_bars.items() if sym in strategy_symbols
        }
        filtered_positions = {sym: pos for sym, pos in positions.items() if sym in strategy_symbols}

        # Try to restore saved state
        self._restore_state(strategy)

        context = StrategyContext(
            config=strategy.config,
            warmup_bars=filtered_warmup,
            positions=filtered_positions,
        )

        signals = self._safe_call(
            strategy_id,
            "on_start",
            strategy.on_start,
            context,
        )

        logger.info(
            "strategy_started",
            strategy_id=strategy_id,
            symbols=strategy.config.symbols,
            warmup_bars_provided={sym: len(bars) for sym, bars in filtered_warmup.items()},
            positions_provided=list(filtered_positions.keys()),
            startup_signals=len(signals),
        )

        return signals

    def _safe_call(
        self,
        strategy_id: str,
        method_name: str,
        fn: Callable[..., list[Signal]],
        *args: object,
    ) -> list[Signal]:
        """Call a strategy method, catching and logging any exceptions.

        Strategy errors must never crash the engine.
        """
        try:
            result = fn(*args)
            if not isinstance(result, list):
                logger.error(
                    "strategy_invalid_return",
                    strategy_id=strategy_id,
                    method=method_name,
                    returned_type=type(result).__name__,
                )
                return []
            return result
        except Exception:
            logger.exception(
                "strategy_error",
                strategy_id=strategy_id,
                method=method_name,
            )
            return []

    # ------------------------------------------------------------------
    # Payload parsing
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_bar(payload: dict[str, object]) -> Bar | None:
        """Reconstruct a Bar from an event payload."""
        try:
            return Bar(
                symbol=str(payload["symbol"]),
                timestamp=datetime.fromisoformat(str(payload["timestamp"])),
                open=Decimal(str(payload["open"])),
                high=Decimal(str(payload["high"])),
                low=Decimal(str(payload["low"])),
                close=Decimal(str(payload["close"])),
                volume=int(str(payload["volume"])),
                timeframe=Timeframe(str(payload["timeframe"])),
            )
        except Exception:
            logger.warning("bar_parse_failed", payload=payload, exc_info=True)
            return None

    @staticmethod
    def _parse_quote(payload: dict[str, object]) -> Quote | None:
        """Reconstruct a Quote from an event payload."""
        try:
            return Quote(
                symbol=str(payload["symbol"]),
                timestamp=datetime.fromisoformat(str(payload["timestamp"])),
                bid=Decimal(str(payload["bid"])),
                ask=Decimal(str(payload["ask"])),
                bid_size=int(str(payload["bid_size"])),
                ask_size=int(str(payload["ask_size"])),
            )
        except Exception:
            logger.warning("quote_parse_failed", payload=payload, exc_info=True)
            return None

    # ------------------------------------------------------------------
    # State serialization
    # ------------------------------------------------------------------

    def _save_state(self, strategy: Strategy) -> None:
        """Save strategy state to a JSON file for restart recovery.

        Saves any public instance attributes that are JSON-serializable.
        """
        state_file = self._state_dir / f"{strategy.strategy_id}.json"
        try:
            self._state_dir.mkdir(parents=True, exist_ok=True)

            # Extract serializable state from the strategy
            state: dict[str, Any] = {}
            for attr_name in vars(strategy):
                if attr_name.startswith("_"):
                    continue
                value = getattr(strategy, attr_name)
                try:
                    json.dumps(value, default=str)
                    state[attr_name] = value
                except (TypeError, ValueError):
                    continue

            state["_saved_at"] = datetime.now(tz=UTC).isoformat()
            state["_strategy_id"] = strategy.strategy_id

            with open(state_file, "w", encoding="utf-8") as f:
                json.dump(state, f, default=str, indent=2)

            logger.debug(
                "strategy_state_saved",
                strategy_id=strategy.strategy_id,
                state_file=str(state_file),
                keys=list(state.keys()),
            )
        except Exception:
            logger.warning(
                "strategy_state_save_failed",
                strategy_id=strategy.strategy_id,
                exc_info=True,
            )

    def _restore_state(self, strategy: Strategy) -> None:
        """Restore strategy state from a previously saved JSON file.

        Sets public attributes on the strategy instance that match
        keys in the saved state.
        """
        state_file = self._state_dir / f"{strategy.strategy_id}.json"
        if not state_file.exists():
            return

        try:
            with open(state_file, encoding="utf-8") as f:
                state = json.load(f)

            # Verify the state belongs to this strategy
            if state.get("_strategy_id") != strategy.strategy_id:
                logger.warning(
                    "strategy_state_id_mismatch",
                    expected=strategy.strategy_id,
                    found=state.get("_strategy_id"),
                )
                return

            restored_keys = []
            for key, value in state.items():
                if key.startswith("_"):
                    continue
                if hasattr(strategy, key):
                    setattr(strategy, key, value)
                    restored_keys.append(key)

            logger.info(
                "strategy_state_restored",
                strategy_id=strategy.strategy_id,
                saved_at=state.get("_saved_at"),
                restored_keys=restored_keys,
            )
        except Exception:
            logger.warning(
                "strategy_state_restore_failed",
                strategy_id=strategy.strategy_id,
                exc_info=True,
            )

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        """Whether the engine is actively running."""
        return self._running

    @property
    def strategies(self) -> dict[str, Strategy]:
        """Currently loaded strategies keyed by strategy_id."""
        return dict(self._strategies)

    @property
    def symbol_routing(self) -> dict[str, list[str]]:
        """Symbol → strategy_id routing table."""
        return {sym: list(ids) for sym, ids in self._symbol_routing.items()}

    @property
    def strategy_count(self) -> int:
        """Number of loaded strategies."""
        return len(self._strategies)
