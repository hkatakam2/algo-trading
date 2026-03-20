"""RSI Mean-Reversion Strategy — high-frequency signal generator.

A short-period RSI strategy designed to generate frequent signals by
trading overbought/oversold conditions with aggressive thresholds:

- ENTRY_LONG when RSI drops below the oversold threshold (mean-reversion buy)
- EXIT when RSI rises above the overbought threshold (take profit / exit)

With a short lookback (default 7) and tight thresholds (default 35/65),
this strategy will fire significantly more often than a moving-average
crossover, making it useful for verifying end-to-end system operation.

Parameters (via config.parameters)
-----------------------------------
rsi_period      : int   — RSI lookback window (default 7)
oversold        : str   — RSI level to trigger ENTRY_LONG (default "35")
overbought      : str   — RSI level to trigger EXIT (default "65")
quantity        : int   — Shares per signal (default 5)
stop_loss_pct   : str   — Stop-loss as decimal fraction below entry (default "0.015")
take_profit_pct : str   — Take-profit as decimal fraction above entry (default "0.03")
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

_ZERO = Decimal("0")
_ONE = Decimal("1")
_HUNDRED = Decimal("100")


class RSIMeanReversion(Strategy):
    """RSI mean-reversion strategy plugin — generates frequent signals."""

    def __init__(self, config: StrategyPluginConfig) -> None:
        super().__init__(config)
        params = config.parameters

        self.rsi_period: int = int(params.get("rsi_period", 7))
        self.oversold: Decimal = Decimal(str(params.get("oversold", "35")))
        self.overbought: Decimal = Decimal(str(params.get("overbought", "65")))
        self.quantity: int = int(params.get("quantity", 5))
        self.stop_loss_pct: Decimal = Decimal(str(params.get("stop_loss_pct", "0.015")))
        self.take_profit_pct: Decimal = Decimal(str(params.get("take_profit_pct", "0.03")))

        if self.rsi_period < 2:
            msg = f"rsi_period ({self.rsi_period}) must be >= 2"
            raise ValueError(msg)
        if self.oversold >= self.overbought:
            msg = f"oversold ({self.oversold}) must be less than " f"overbought ({self.overbought})"
            raise ValueError(msg)

        # Per-symbol close-price buffers (need rsi_period + 1 prices for rsi_period changes)
        self._buffers: dict[str, deque[Decimal]] = {}
        # Track whether we have an open position per symbol
        self._in_position: dict[str, bool] = {}
        # Track previous RSI zone per symbol for signal dedup
        self._was_oversold: dict[str, bool] = {}

    # -- Helpers ---------------------------------------------------------------

    def _init_symbol(self, symbol: str) -> None:
        """Ensure data structures exist for *symbol*."""
        if symbol not in self._buffers:
            self._buffers[symbol] = deque(maxlen=self.rsi_period + 1)
            self._in_position[symbol] = False
            self._was_oversold[symbol] = False

    def _compute_rsi(self, prices: deque[Decimal]) -> Decimal | None:
        """Compute RSI from a price buffer. Returns None if insufficient data."""
        if len(prices) < self.rsi_period + 1:
            return None

        gains = _ZERO
        losses = _ZERO
        price_list = list(prices)

        for i in range(1, len(price_list)):
            change = price_list[i] - price_list[i - 1]
            if change > _ZERO:
                gains += change
            else:
                losses += abs(change)

        period = Decimal(str(self.rsi_period))
        avg_gain = gains / period
        avg_loss = losses / period

        if avg_loss == _ZERO:
            return _HUNDRED  # No losses → RSI = 100

        rs = avg_gain / avg_loss
        rsi = _HUNDRED - (_HUNDRED / (_ONE + rs))
        return rsi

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
            # Set initial RSI zone
            rsi = self._compute_rsi(self._buffers[symbol])
            if rsi is not None:
                self._was_oversold[symbol] = rsi < self.oversold
        return []

    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]:
        self._init_symbol(symbol)
        self._buffers[symbol].append(bar.close)

        rsi = self._compute_rsi(self._buffers[symbol])
        if rsi is None:
            return []

        signals: list[Signal] = []

        # RSI dropped below oversold → enter long (mean-reversion buy)
        if rsi < self.oversold and not self._in_position[symbol]:
            self._in_position[symbol] = True
            self._was_oversold[symbol] = True
            stop_loss = bar.close * (_ONE - self.stop_loss_pct)
            take_profit = bar.close * (_ONE + self.take_profit_pct)
            signals.append(
                Signal(
                    signal_type=SignalType.ENTRY_LONG,
                    symbol=symbol,
                    quantity=self.quantity,
                    price=bar.close,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    reason=(
                        f"RSI oversold: RSI({self.rsi_period})={rsi:.2f} "
                        f"< {self.oversold} — mean-reversion entry"
                    ),
                    strategy_id=self.strategy_id,
                    metadata={
                        "rsi": str(rsi),
                        "close": str(bar.close),
                        "threshold": str(self.oversold),
                    },
                )
            )

        # RSI rose above overbought → exit (take profit)
        elif rsi > self.overbought and self._in_position[symbol]:
            self._in_position[symbol] = False
            self._was_oversold[symbol] = False
            signals.append(
                Signal(
                    signal_type=SignalType.EXIT,
                    symbol=symbol,
                    quantity=self.quantity,
                    reason=(
                        f"RSI overbought: RSI({self.rsi_period})={rsi:.2f} "
                        f"> {self.overbought} — mean-reversion exit"
                    ),
                    strategy_id=self.strategy_id,
                    metadata={
                        "rsi": str(rsi),
                        "close": str(bar.close),
                        "threshold": str(self.overbought),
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
                        reason="End of day flatten — RSI mean-reversion shutdown",
                        strategy_id=self.strategy_id,
                    )
                )
        return signals
