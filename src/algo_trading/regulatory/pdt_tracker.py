"""Pattern Day Trader (PDT) tracking.

FINRA's PDT rule: A margin account that executes 4 or more day trades within
5 rolling business days is flagged as a pattern day trader. PDT accounts must
maintain a minimum equity of $25,000 at all times.

A "day trade" is defined as opening and closing the same security on the
same trading day (buy then sell, or short then cover).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from algo_trading.logging import get_logger
from algo_trading.order.models import OrderSide

logger = get_logger("RISK")

PDT_EQUITY_THRESHOLD = Decimal("25000")
PDT_TRADE_LIMIT = 4
PDT_ROLLING_WINDOW_DAYS = 5


@dataclass(frozen=True)
class DayTrade:
    """Record of a single day trade (open + close on same day)."""

    symbol: str
    trade_date: date
    open_side: OrderSide
    open_price: Decimal
    close_price: Decimal
    quantity: Decimal
    realized_pnl: Decimal


@dataclass
class PDTStatus:
    """Current PDT status snapshot."""

    day_trade_count: int
    rolling_window_days: int
    is_pdt_flagged: bool
    equity: Decimal
    equity_below_threshold: bool
    warning: str | None = None


class PDTTracker:
    """Tracks day trades and PDT rule compliance.

    Monitors round-trip trades (open + close on the same day) over a
    5-business-day rolling window. Warns when the account is approaching
    or has exceeded the PDT limit, especially if equity < $25k.
    """

    def __init__(self, *, is_margin_account: bool = True) -> None:
        self._is_margin_account = is_margin_account
        self._day_trades: list[DayTrade] = []
        # Tracks intraday opens: symbol -> list of (side, price, qty, timestamp)
        self._intraday_opens: dict[str, list[_IntradayOpen]] = {}
        self._current_date: date | None = None

    def on_fill(
        self,
        *,
        symbol: str,
        side: OrderSide,
        price: Decimal,
        quantity: Decimal,
        fill_time: datetime,
    ) -> DayTrade | None:
        """Process a fill and detect if it completes a day trade.

        Returns a DayTrade record if the fill closes a position opened today.
        """
        symbol = symbol.upper().strip()
        trade_date = fill_time.date()

        if self._current_date != trade_date:
            self._intraday_opens.clear()
            self._current_date = trade_date

        opens = self._intraday_opens.setdefault(symbol, [])

        # Check if this fill closes a position opened today (opposite side)
        opposite = OrderSide.SELL if side == OrderSide.BUY else OrderSide.BUY
        for i, open_record in enumerate(opens):
            if open_record.side == opposite:
                close_qty = min(quantity, open_record.remaining)
                if side == OrderSide.SELL:
                    realized = (price - open_record.price) * close_qty
                else:
                    realized = (open_record.price - price) * close_qty

                day_trade = DayTrade(
                    symbol=symbol,
                    trade_date=trade_date,
                    open_side=opposite,
                    open_price=open_record.price,
                    close_price=price,
                    quantity=close_qty,
                    realized_pnl=realized,
                )
                self._day_trades.append(day_trade)

                open_record.remaining -= close_qty
                if open_record.remaining <= 0:
                    opens.pop(i)

                logger.warning(
                    "day_trade_detected",
                    symbol=symbol,
                    trade_date=str(trade_date),
                    open_side=opposite.value,
                    quantity=str(close_qty),
                    realized_pnl=str(realized),
                    rolling_count=self._count_in_window(trade_date),
                )
                return day_trade

        # No matching close — record as a new intraday open
        opens.append(_IntradayOpen(side=side, price=price, remaining=quantity, timestamp=fill_time))
        return None

    def get_status(self, *, equity: Decimal, as_of: date | None = None) -> PDTStatus:
        """Return current PDT status with warnings."""
        as_of = as_of or date.today()
        count = self._count_in_window(as_of)
        is_flagged = count >= PDT_TRADE_LIMIT and self._is_margin_account
        below_threshold = equity < PDT_EQUITY_THRESHOLD

        warning = None
        if self._is_margin_account:
            if is_flagged and below_threshold:
                warning = (
                    f"PDT VIOLATION: {count} day trades in rolling {PDT_ROLLING_WINDOW_DAYS}-day "
                    f"window with equity ${equity} below ${PDT_EQUITY_THRESHOLD} minimum. "
                    "Account may be restricted to closing-only trades."
                )
            elif is_flagged:
                warning = (
                    f"PDT flagged: {count} day trades in rolling {PDT_ROLLING_WINDOW_DAYS}-day "
                    f"window. Maintain equity above ${PDT_EQUITY_THRESHOLD}."
                )
            elif count == PDT_TRADE_LIMIT - 1:
                warning = f"PDT warning: {count} day trades — one more will trigger PDT flag."
            elif count >= PDT_TRADE_LIMIT - 2 and below_threshold:
                warning = (
                    f"PDT caution: {count} day trades and equity ${equity} is below "
                    f"${PDT_EQUITY_THRESHOLD}. Approaching PDT limit."
                )

        if warning:
            logger.warning("pdt_status", warning=warning, count=count, equity=str(equity))

        return PDTStatus(
            day_trade_count=count,
            rolling_window_days=PDT_ROLLING_WINDOW_DAYS,
            is_pdt_flagged=is_flagged,
            equity=equity,
            equity_below_threshold=below_threshold,
            warning=warning,
        )

    @property
    def day_trades(self) -> list[DayTrade]:
        """All recorded day trades."""
        return list(self._day_trades)

    def _count_in_window(self, as_of: date) -> int:
        """Count day trades in the rolling window ending on as_of."""
        cutoff = as_of - timedelta(days=PDT_ROLLING_WINDOW_DAYS)
        return sum(1 for dt in self._day_trades if dt.trade_date > cutoff)


@dataclass
class _IntradayOpen:
    """Tracks an intraday position open for day-trade detection."""

    side: OrderSide
    price: Decimal
    remaining: Decimal
    timestamp: datetime
