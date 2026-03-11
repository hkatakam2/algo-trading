"""SMA Crossover Strategy — first concrete strategy plugin.

A dual moving-average crossover strategy that generates:
- ENTRY_LONG when the fast SMA crosses above the slow SMA (golden cross)
- EXIT when the fast SMA crosses below the slow SMA (death cross)

Parameters (via config.parameters)
-----------------------------------
fast_period : int   — Fast SMA window (default 10)
slow_period : int   — Slow SMA window (default 30)
quantity    : int   — Shares per signal (default 10)
stop_loss_pct   : str — Stop-loss as decimal fraction below entry (default "0.02")
take_profit_pct : str — Take-profit as decimal fraction above entry (default "0.05")
"""

from __future__ import annotations

from collections import deque
from decimal import Decimal

from algo_trading.shared.models import Bar, Quote
from algo_trading.strategy.base import Strategy
from algo_trading.strategy.models import (
    Signal,
    SignalType,
    StrategyContext,
    StrategyPluginConfig,
)


class SMACrossover(Strategy):
    """Dual SMA crossover strategy plugin."""

    def __init__(self, config: StrategyPluginConfig) -> None:
        super().__init__(config)
        params = config.parameters

        self.fast_period: int = int(params.get("fast_period", 10))
        self.slow_period: int = int(params.get("slow_period", 30))
        self.quantity: int = int(params.get("quantity", 10))
        self.stop_loss_pct: Decimal = Decimal(str(params.get("stop_loss_pct", "0.02")))
        self.take_profit_pct: Decimal = Decimal(str(params.get("take_profit_pct", "0.05")))

        if self.fast_period >= self.slow_period:
            msg = (
                f"fast_period ({self.fast_period}) must be less than "
                f"slow_period ({self.slow_period})"
            )
            raise ValueError(msg)
        if self.fast_period < 2:
            msg = f"fast_period ({self.fast_period}) must be >= 2"
            raise ValueError(msg)

        # Per-symbol close-price buffers (sized to slow_period)
        self._buffers: dict[str, deque[Decimal]] = {}
        # Track previous crossover state per symbol: True = fast > slow
        self._was_above: dict[str, bool | None] = {}
        # Track whether we have an open position per symbol
        self._in_position: dict[str, bool] = {}

    # -- Helpers ---------------------------------------------------------------

    def _init_symbol(self, symbol: str) -> None:
        """Ensure data structures exist for *symbol*."""
        if symbol not in self._buffers:
            self._buffers[symbol] = deque(maxlen=self.slow_period)
            self._was_above[symbol] = None
            self._in_position[symbol] = False

    @staticmethod
    def _sma(values: deque[Decimal], period: int) -> Decimal | None:
        """Compute SMA over the last *period* values, or None if insufficient data."""
        if len(values) < period:
            return None
        window = list(values)[-period:]
        total: Decimal = sum(window, Decimal("0"))
        return total / period

    # -- Lifecycle methods -----------------------------------------------------

    def on_start(self, context: StrategyContext) -> list[Signal]:
        for symbol in self.config.symbols:
            self._init_symbol(symbol)
            # Note existing positions
            if symbol in context.positions and context.positions[symbol].quantity > 0:
                self._in_position[symbol] = True
            # Prime buffers with warmup bars
            for bar in context.warmup_bars.get(symbol, []):
                self._buffers[symbol].append(bar.close)
            # Set initial crossover state if enough data
            fast = self._sma(self._buffers[symbol], self.fast_period)
            slow = self._sma(self._buffers[symbol], self.slow_period)
            if fast is not None and slow is not None:
                self._was_above[symbol] = fast > slow
        return []

    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]:
        self._init_symbol(symbol)
        self._buffers[symbol].append(bar.close)

        fast = self._sma(self._buffers[symbol], self.fast_period)
        slow = self._sma(self._buffers[symbol], self.slow_period)

        if fast is None or slow is None:
            return []

        is_above = fast > slow
        was_above = self._was_above[symbol]
        self._was_above[symbol] = is_above

        signals: list[Signal] = []

        # Golden cross: fast crosses above slow → enter long
        if was_above is not None and not was_above and is_above:
            if not self._in_position[symbol]:
                self._in_position[symbol] = True
                stop_loss = bar.close * (Decimal("1") - self.stop_loss_pct)
                take_profit = bar.close * (Decimal("1") + self.take_profit_pct)
                signals.append(
                    Signal(
                        signal_type=SignalType.ENTRY_LONG,
                        symbol=symbol,
                        quantity=self.quantity,
                        price=bar.close,
                        stop_loss=stop_loss,
                        take_profit=take_profit,
                        reason=(
                            f"SMA golden cross: fast({self.fast_period})="
                            f"{fast:.4f} > slow({self.slow_period})={slow:.4f}"
                        ),
                        strategy_id=self.strategy_id,
                        metadata={
                            "fast_sma": str(fast),
                            "slow_sma": str(slow),
                            "close": str(bar.close),
                        },
                    )
                )

        # Death cross: fast crosses below slow → exit
        if was_above is not None and was_above and not is_above:
            if self._in_position[symbol]:
                self._in_position[symbol] = False
                signals.append(
                    Signal(
                        signal_type=SignalType.EXIT,
                        symbol=symbol,
                        quantity=self.quantity,
                        reason=(
                            f"SMA death cross: fast({self.fast_period})="
                            f"{fast:.4f} < slow({self.slow_period})={slow:.4f}"
                        ),
                        strategy_id=self.strategy_id,
                        metadata={
                            "fast_sma": str(fast),
                            "slow_sma": str(slow),
                            "close": str(bar.close),
                        },
                    )
                )

        return signals

    def on_tick(self, symbol: str, quote: Quote) -> list[Signal]:
        return []

    def on_fill(
        self,
        symbol: str,
        fill_price: Decimal,
        fill_quantity: int,
        signal_id: str,
    ) -> list[Signal]:
        return []

    def on_stop(self) -> list[Signal]:
        signals: list[Signal] = []
        for symbol in self.config.symbols:
            if self._in_position.get(symbol, False):
                self._in_position[symbol] = False
                signals.append(
                    Signal(
                        signal_type=SignalType.EXIT,
                        symbol=symbol,
                        quantity=self.quantity,
                        reason="End of day flatten — SMA crossover shutdown",
                        strategy_id=self.strategy_id,
                    )
                )
        return signals
