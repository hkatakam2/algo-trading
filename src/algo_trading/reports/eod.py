"""End-of-Day report generator (Epic 3.4).

Queries the day's events from the Event Store, aggregates trade metrics,
risk data, and system health into a structured report, then formats as
HTML email with CSV attachment.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from algo_trading.logging import get_logger
from algo_trading.shared.models import Event, EventType

if TYPE_CHECKING:
    from algo_trading.event_store.base import EventStore

logger = get_logger("SYSTEM")

_ZERO = Decimal("0")


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------


@dataclass
class TradeRecord:
    """A single round-trip trade (entry + exit)."""

    symbol: str
    side: str
    quantity: Decimal
    entry_time: datetime | None
    exit_time: datetime | None
    entry_price: Decimal
    exit_price: Decimal
    pnl: Decimal
    slippage: Decimal
    fees: Decimal
    strategy_id: str


@dataclass
class ExecutiveSummary:
    """Top-level P&L and trade statistics."""

    total_pnl: Decimal = _ZERO
    trade_count: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: Decimal = _ZERO
    avg_win: Decimal = _ZERO
    avg_loss: Decimal = _ZERO
    largest_win: Decimal = _ZERO
    largest_loss: Decimal = _ZERO


@dataclass
class RiskMetrics:
    """Intraday risk statistics."""

    max_intraday_drawdown: Decimal = _ZERO
    max_exposure: Decimal = _ZERO
    risk_check_failures: int = 0
    risk_near_misses: list[dict[str, object]] = field(default_factory=list)
    kill_switch_activations: int = 0


@dataclass
class SystemHealth:
    """System health indicators for the trading day."""

    uptime_start: datetime | None = None
    uptime_end: datetime | None = None
    data_gaps: int = 0
    order_rejections: int = 0
    error_count: int = 0
    reconnections: int = 0


@dataclass
class EODReportData:
    """Complete end-of-day report data."""

    report_date: date
    summary: ExecutiveSummary = field(default_factory=ExecutiveSummary)
    trades: list[TradeRecord] = field(default_factory=list)
    risk: RiskMetrics = field(default_factory=RiskMetrics)
    health: SystemHealth = field(default_factory=SystemHealth)
    generated_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))


# ---------------------------------------------------------------------------
# Generator
# ---------------------------------------------------------------------------


class EODReportGenerator:
    """Queries event store and produces EOD report data, HTML, and CSV.

    Parameters
    ----------
    event_store:
        Event store to query for the day's events.
    timezone:
        Trading timezone for determining day boundaries.
    """

    def __init__(
        self,
        event_store: EventStore,
        *,
        timezone: str = "US/Eastern",
    ) -> None:
        self._event_store = event_store
        self._tz = ZoneInfo(timezone)

    async def generate(self, report_date: date | None = None) -> EODReportData:
        """Generate EOD report for a given date (defaults to today).

        Queries all events for the trading day and aggregates into
        executive summary, trade details, risk metrics, and system health.
        """
        if report_date is None:
            report_date = datetime.now(tz=self._tz).date()

        start, end = self._day_boundaries(report_date)

        logger.info("eod_report_generating", date=str(report_date))

        events = await self._event_store.replay(start=start, end=end, limit=50000)

        report = EODReportData(report_date=report_date)

        fills = [e for e in events if e.event_type == EventType.ORDER_FILLED]
        report.trades = self._build_trade_records(fills)
        report.summary = self._compute_summary(report.trades)
        report.risk = self._compute_risk_metrics(events)
        report.health = self._compute_system_health(events)

        logger.info(
            "eod_report_generated",
            date=str(report_date),
            trades=report.summary.trade_count,
            total_pnl=str(report.summary.total_pnl),
        )

        return report

    def format_html(self, report: EODReportData) -> str:
        """Render report data as an HTML email body."""
        return _render_html(report)

    def format_csv(self, report: EODReportData) -> str:
        """Render trade detail table as CSV string."""
        return _render_csv(report.trades)

    # ------------------------------------------------------------------
    # Day boundaries
    # ------------------------------------------------------------------

    def _day_boundaries(self, d: date) -> tuple[datetime, datetime]:
        """Return UTC start/end of the trading day."""
        start_local = datetime.combine(d, time(4, 0), tzinfo=self._tz)
        end_local = datetime.combine(d, time(20, 0), tzinfo=self._tz)
        return start_local.astimezone(UTC), end_local.astimezone(UTC)

    # ------------------------------------------------------------------
    # Trade record construction
    # ------------------------------------------------------------------

    def _build_trade_records(self, fill_events: list[Event]) -> list[TradeRecord]:
        """Build trade records from fill events.

        Groups fills by symbol+strategy into position entries and exits.
        A trade record is created when a position is fully closed.
        """
        # Track open position state per (symbol, strategy_id)
        positions: dict[tuple[str, str], _OpenPosition] = {}
        trades: list[TradeRecord] = []

        for event in fill_events:
            payload = event.payload
            symbol = str(payload.get("symbol", event.symbol or ""))
            strategy_id = str(payload.get("strategy_id", event.strategy_id or ""))
            side = str(payload.get("side", ""))
            fill_qty = self._dec(payload.get("fill_quantity", payload.get("filled_qty")))
            fill_price = self._dec(payload.get("fill_price", payload.get("avg_fill_price")))
            intended_price = self._dec(payload.get("intended_price"))

            key = (symbol, strategy_id)
            pos = positions.get(key)

            if pos is None:
                # Opening a new position
                positions[key] = _OpenPosition(
                    symbol=symbol,
                    side=side,
                    quantity=fill_qty,
                    avg_entry_price=fill_price,
                    entry_time=event.timestamp,
                    strategy_id=strategy_id,
                    intended_entry_price=intended_price,
                )
                continue

            if self._is_closing_fill(pos.side, side):
                close_qty = min(fill_qty, pos.quantity)
                pnl = self._compute_trade_pnl(
                    pos.side,
                    pos.avg_entry_price,
                    fill_price,
                    close_qty,
                )
                slippage = (
                    abs(fill_price - intended_price) * close_qty if intended_price > 0 else _ZERO
                )

                trades.append(
                    TradeRecord(
                        symbol=symbol,
                        side=pos.side,
                        quantity=close_qty,
                        entry_time=pos.entry_time,
                        exit_time=event.timestamp,
                        entry_price=pos.avg_entry_price,
                        exit_price=fill_price,
                        pnl=pnl,
                        slippage=slippage,
                        fees=_ZERO,
                        strategy_id=strategy_id,
                    )
                )

                remaining = pos.quantity - close_qty
                if remaining <= 0:
                    del positions[key]
                else:
                    positions[key] = _OpenPosition(
                        symbol=pos.symbol,
                        side=pos.side,
                        quantity=remaining,
                        avg_entry_price=pos.avg_entry_price,
                        entry_time=pos.entry_time,
                        strategy_id=pos.strategy_id,
                        intended_entry_price=pos.intended_entry_price,
                    )
            else:
                # Scaling in — update average entry
                total_cost = pos.avg_entry_price * pos.quantity + fill_price * fill_qty
                new_qty = pos.quantity + fill_qty
                new_avg = total_cost / new_qty if new_qty > 0 else _ZERO
                positions[key] = _OpenPosition(
                    symbol=pos.symbol,
                    side=pos.side,
                    quantity=new_qty,
                    avg_entry_price=new_avg,
                    entry_time=pos.entry_time,
                    strategy_id=pos.strategy_id,
                    intended_entry_price=pos.intended_entry_price,
                )

        return trades

    # ------------------------------------------------------------------
    # Summary computation
    # ------------------------------------------------------------------

    def _compute_summary(self, trades: list[TradeRecord]) -> ExecutiveSummary:
        """Compute executive summary from trade records."""
        if not trades:
            return ExecutiveSummary()

        total_pnl = sum((t.pnl for t in trades), _ZERO)
        winners = [t for t in trades if t.pnl > 0]
        losers = [t for t in trades if t.pnl < 0]

        return ExecutiveSummary(
            total_pnl=total_pnl,
            trade_count=len(trades),
            winning_trades=len(winners),
            losing_trades=len(losers),
            win_rate=(
                Decimal(str(len(winners))) / Decimal(str(len(trades))) * Decimal("100")
                if trades
                else _ZERO
            ),
            avg_win=(
                sum((t.pnl for t in winners), _ZERO) / Decimal(str(len(winners)))
                if winners
                else _ZERO
            ),
            avg_loss=(
                sum((t.pnl for t in losers), _ZERO) / Decimal(str(len(losers))) if losers else _ZERO
            ),
            largest_win=max((t.pnl for t in winners), default=_ZERO),
            largest_loss=min((t.pnl for t in losers), default=_ZERO),
        )

    # ------------------------------------------------------------------
    # Risk metrics
    # ------------------------------------------------------------------

    def _compute_risk_metrics(self, events: list[Event]) -> RiskMetrics:
        """Compute risk metrics from the day's events."""
        metrics = RiskMetrics()

        # Track cumulative P&L for drawdown calculation
        cumulative_pnl = _ZERO
        peak_pnl = _ZERO
        max_drawdown = _ZERO

        # Track exposure from position events
        max_exposure = _ZERO
        current_exposure = _ZERO

        for event in events:
            if event.event_type == EventType.ORDER_FILLED:
                fill_price = self._dec(
                    event.payload.get("fill_price", event.payload.get("avg_fill_price"))
                )
                fill_qty = self._dec(
                    event.payload.get("fill_quantity", event.payload.get("filled_qty"))
                )
                current_exposure += fill_price * fill_qty
                if current_exposure > max_exposure:
                    max_exposure = current_exposure

            elif event.event_type == EventType.POSITION_CLOSED:
                realized = self._dec(event.payload.get("realized_pnl"))
                cumulative_pnl += realized
                if cumulative_pnl > peak_pnl:
                    peak_pnl = cumulative_pnl
                drawdown = peak_pnl - cumulative_pnl
                if drawdown > max_drawdown:
                    max_drawdown = drawdown

            elif event.event_type == EventType.RISK_CHECK_FAILED:
                metrics.risk_check_failures += 1
                metrics.risk_near_misses.append(
                    {
                        "timestamp": str(event.timestamp),
                        "symbol": event.symbol,
                        "reason": str(event.payload.get("reason", "")),
                    }
                )

            elif event.event_type == EventType.KILL_SWITCH_ACTIVATED:
                metrics.kill_switch_activations += 1

        metrics.max_intraday_drawdown = max_drawdown
        metrics.max_exposure = max_exposure

        return metrics

    # ------------------------------------------------------------------
    # System health
    # ------------------------------------------------------------------

    def _compute_system_health(self, events: list[Event]) -> SystemHealth:
        """Compute system health metrics from the day's events."""
        health = SystemHealth()

        for event in events:
            if event.event_type == EventType.SYSTEM_STARTED:
                if health.uptime_start is None:
                    health.uptime_start = event.timestamp

            elif event.event_type == EventType.SYSTEM_STOPPED:
                health.uptime_end = event.timestamp

            elif event.event_type in (EventType.DATA_DISCONNECTED, EventType.DATA_STALE):
                health.data_gaps += 1

            elif event.event_type == EventType.DATA_RECONNECTED:
                health.reconnections += 1

            elif event.event_type == EventType.ORDER_REJECTED:
                health.order_rejections += 1

            elif event.event_type == EventType.SYSTEM_ERROR:
                health.error_count += 1

        return health

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _is_closing_fill(position_side: str, fill_side: str) -> bool:
        """Determine if a fill closes (or reduces) the current position."""
        return (position_side == "BUY" and fill_side == "SELL") or (
            position_side == "SELL" and fill_side == "BUY"
        )

    @staticmethod
    def _compute_trade_pnl(
        side: str,
        entry_price: Decimal,
        exit_price: Decimal,
        quantity: Decimal,
    ) -> Decimal:
        """Calculate trade P&L based on direction."""
        if side == "BUY":
            return (exit_price - entry_price) * quantity
        return (entry_price - exit_price) * quantity

    @staticmethod
    def _dec(value: object) -> Decimal:
        if value is None or value == "":
            return _ZERO
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))


@dataclass
class _OpenPosition:
    """Internal tracker for building trade records."""

    symbol: str
    side: str
    quantity: Decimal
    avg_entry_price: Decimal
    entry_time: datetime | None
    strategy_id: str
    intended_entry_price: Decimal = _ZERO


# ---------------------------------------------------------------------------
# HTML rendering
# ---------------------------------------------------------------------------


def _render_html(report: EODReportData) -> str:
    """Render the full EOD report as an HTML email."""
    s = report.summary
    r = report.risk
    h = report.health

    pnl_color = "#2e7d32" if s.total_pnl >= 0 else "#c62828"

    trades_rows = ""
    for t in report.trades:
        row_color = "#e8f5e9" if t.pnl >= 0 else "#ffebee"
        trades_rows += f"""<tr style="background-color: {row_color};">
            <td>{_fmt_time(t.entry_time)}</td>
            <td>{_fmt_time(t.exit_time)}</td>
            <td>{t.symbol}</td>
            <td>{t.side}</td>
            <td>{t.quantity}</td>
            <td>${t.entry_price:,.4f}</td>
            <td>${t.exit_price:,.4f}</td>
            <td style="color: {pnl_color};">${t.pnl:,.2f}</td>
            <td>${t.slippage:,.4f}</td>
            <td>${t.fees:,.2f}</td>
        </tr>"""

    near_miss_rows = ""
    for nm in r.risk_near_misses[:10]:
        near_miss_rows += f"""<tr>
            <td>{nm.get('timestamp', '')}</td>
            <td>{nm.get('symbol', '')}</td>
            <td>{nm.get('reason', '')}</td>
        </tr>"""

    uptime_str = ""
    if h.uptime_start and h.uptime_end:
        delta = h.uptime_end - h.uptime_start
        hours, remainder = divmod(int(delta.total_seconds()), 3600)
        minutes = remainder // 60
        uptime_str = f"{hours}h {minutes}m"
    elif h.uptime_start:
        uptime_str = f"Started {_fmt_time(h.uptime_start)}, still running"
    else:
        uptime_str = "N/A"

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
           max-width: 900px; margin: 0 auto; padding: 20px; color: #333; }}
    h1 {{ color: #1a237e; border-bottom: 2px solid #1a237e; padding-bottom: 10px; }}
    h2 {{ color: #283593; margin-top: 30px; }}
    .summary-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 15px;
                     margin: 20px 0; }}
    .metric-card {{ background: #f5f5f5; border-radius: 8px; padding: 15px;
                    text-align: center; }}
    .metric-value {{ font-size: 24px; font-weight: bold; }}
    .metric-label {{ font-size: 12px; color: #666; text-transform: uppercase;
                     margin-top: 5px; }}
    table {{ width: 100%; border-collapse: collapse; margin: 15px 0; font-size: 13px; }}
    th {{ background: #1a237e; color: white; padding: 10px 8px; text-align: left; }}
    td {{ padding: 8px; border-bottom: 1px solid #e0e0e0; }}
    .health-item {{ display: flex; justify-content: space-between; padding: 8px 0;
                    border-bottom: 1px solid #eee; }}
    .footer {{ margin-top: 40px; padding-top: 15px; border-top: 1px solid #ccc;
               font-size: 11px; color: #999; }}
</style>
</head>
<body>
    <h1>End-of-Day Trading Report</h1>
    <p style="color: #666;">{report.report_date.strftime('%A, %B %d, %Y')}</p>

    <h2>Executive Summary</h2>
    <div class="summary-grid">
        <div class="metric-card">
            <div class="metric-value" style="color: {pnl_color};">${s.total_pnl:,.2f}</div>
            <div class="metric-label">Total P&amp;L</div>
        </div>
        <div class="metric-card">
            <div class="metric-value">{s.trade_count}</div>
            <div class="metric-label">Total Trades</div>
        </div>
        <div class="metric-card">
            <div class="metric-value">{s.win_rate:.1f}%</div>
            <div class="metric-label">Win Rate</div>
        </div>
        <div class="metric-card">
            <div class="metric-value" style="color: #2e7d32;">${s.avg_win:,.2f}</div>
            <div class="metric-label">Avg Win</div>
        </div>
        <div class="metric-card">
            <div class="metric-value" style="color: #c62828;">${s.avg_loss:,.2f}</div>
            <div class="metric-label">Avg Loss</div>
        </div>
        <div class="metric-card">
            <div class="metric-value" style="color: #2e7d32;">${s.largest_win:,.2f}</div>
            <div class="metric-label">Largest Win</div>
        </div>
        <div class="metric-card">
            <div class="metric-value" style="color: #c62828;">${s.largest_loss:,.2f}</div>
            <div class="metric-label">Largest Loss</div>
        </div>
        <div class="metric-card">
            <div class="metric-value">{s.winning_trades}</div>
            <div class="metric-label">Winners</div>
        </div>
        <div class="metric-card">
            <div class="metric-value">{s.losing_trades}</div>
            <div class="metric-label">Losers</div>
        </div>
    </div>

    <h2>Trade Details</h2>
    {"<p>No trades executed today.</p>" if not report.trades else f'''<table>
        <thead>
            <tr>
                <th>Entry Time</th>
                <th>Exit Time</th>
                <th>Symbol</th>
                <th>Side</th>
                <th>Qty</th>
                <th>Entry Price</th>
                <th>Exit Price</th>
                <th>P&amp;L</th>
                <th>Slippage</th>
                <th>Fees</th>
            </tr>
        </thead>
        <tbody>
            {trades_rows}
        </tbody>
    </table>'''}

    <h2>Risk Metrics</h2>
    <div class="summary-grid">
        <div class="metric-card">
            <div class="metric-value" style="color: #c62828;">${r.max_intraday_drawdown:,.2f}</div>
            <div class="metric-label">Max Intraday Drawdown</div>
        </div>
        <div class="metric-card">
            <div class="metric-value">${r.max_exposure:,.2f}</div>
            <div class="metric-label">Max Exposure</div>
        </div>
        <div class="metric-card">
            <div class="metric-value">{r.risk_check_failures}</div>
            <div class="metric-label">Risk Check Failures</div>
        </div>
    </div>
    {"" if not r.risk_near_misses else f'''<h3>Risk Limit Near-Misses</h3>
    <table>
        <thead><tr><th>Time</th><th>Symbol</th><th>Reason</th></tr></thead>
        <tbody>{near_miss_rows}</tbody>
    </table>'''}
    {"<p style='color: #c62828; font-weight: bold;'>Kill switch activated "
     f"{r.kill_switch_activations} time(s) today.</p>"
     if r.kill_switch_activations > 0 else ""}

    <h2>System Health</h2>
    <div style="max-width: 400px;">
        <div class="health-item"><span>Uptime</span><span>{uptime_str}</span></div>
        <div class="health-item"><span>Data Gaps</span><span>{h.data_gaps}</span></div>
        <div class="health-item"><span>Reconnections</span><span>{h.reconnections}</span></div>
        <div class="health-item"><span>Order Rejections</span>
            <span>{h.order_rejections}</span></div>
        <div class="health-item"><span>Errors</span><span>{h.error_count}</span></div>
    </div>

    <div class="footer">
        Generated at {report.generated_at.strftime('%Y-%m-%d %H:%M:%S UTC')}
        &bull; Algo Trading System EOD Report
    </div>
</body>
</html>"""


def _fmt_time(dt: datetime | None) -> str:
    """Format a datetime for display."""
    if dt is None:
        return "N/A"
    return dt.strftime("%H:%M:%S")


# ---------------------------------------------------------------------------
# CSV rendering
# ---------------------------------------------------------------------------


def _render_csv(trades: list[TradeRecord]) -> str:
    """Render trade records as a CSV string."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Entry Time",
            "Exit Time",
            "Symbol",
            "Side",
            "Quantity",
            "Entry Price",
            "Exit Price",
            "P&L",
            "Slippage",
            "Fees",
            "Strategy",
        ]
    )
    for t in trades:
        writer.writerow(
            [
                _fmt_time(t.entry_time),
                _fmt_time(t.exit_time),
                t.symbol,
                t.side,
                str(t.quantity),
                str(t.entry_price),
                str(t.exit_price),
                str(t.pnl),
                str(t.slippage),
                str(t.fees),
                t.strategy_id,
            ]
        )
    return output.getvalue()
