"""Unit tests for the EOD report generator (Epic 3.4)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from algo_trading.reports.eod import (
    EODReportGenerator,
)
from algo_trading.reports.scheduler import EODReportService
from algo_trading.reports.sender import EODReportSender
from algo_trading.shared.models import Event, EventType

_ZERO = Decimal("0")
_REPORT_DATE = date(2026, 3, 11)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_fill_event(
    symbol: str = "AAPL",
    side: str = "BUY",
    fill_qty: int = 10,
    fill_price: str = "150.00",
    strategy_id: str = "sma_crossover",
    timestamp: datetime | None = None,
    intended_price: str = "",
) -> Event:
    return Event(
        event_type=EventType.ORDER_FILLED,
        source="execution_gateway",
        symbol=symbol,
        strategy_id=strategy_id,
        timestamp=timestamp or datetime.now(tz=UTC),
        payload={
            "symbol": symbol,
            "side": side,
            "fill_quantity": fill_qty,
            "fill_price": fill_price,
            "avg_fill_price": fill_price,
            "strategy_id": strategy_id,
            "intended_price": intended_price,
            "status": "FILLED",
        },
    )


def _make_event(
    event_type: EventType,
    symbol: str | None = None,
    payload: dict | None = None,
    timestamp: datetime | None = None,
) -> Event:
    return Event(
        event_type=event_type,
        source="test",
        symbol=symbol,
        payload=payload or {},
        timestamp=timestamp or datetime.now(tz=UTC),
    )


def _mock_event_store(events: list[Event]) -> AsyncMock:
    store = AsyncMock()
    store.replay = AsyncMock(return_value=events)
    return store


# ---------------------------------------------------------------------------
# EODReportGenerator — generate()
# ---------------------------------------------------------------------------


class TestEODReportGenerator:
    """Tests for the report generator."""

    @pytest.mark.asyncio()
    async def test_empty_day_produces_zero_report(self) -> None:
        store = _mock_event_store([])
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert report.report_date == _REPORT_DATE
        assert report.summary.trade_count == 0
        assert report.summary.total_pnl == _ZERO
        assert report.trades == []

    @pytest.mark.asyncio()
    async def test_single_round_trip_trade(self) -> None:
        t0 = datetime(2026, 3, 11, 14, 30, tzinfo=UTC)
        t1 = datetime(2026, 3, 11, 15, 0, tzinfo=UTC)

        events = [
            _make_fill_event(
                symbol="AAPL",
                side="BUY",
                fill_qty=10,
                fill_price="150.00",
                timestamp=t0,
            ),
            _make_fill_event(
                symbol="AAPL",
                side="SELL",
                fill_qty=10,
                fill_price="155.00",
                timestamp=t1,
            ),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert report.summary.trade_count == 1
        assert report.summary.total_pnl == Decimal("50.00")
        assert report.summary.winning_trades == 1
        assert report.summary.losing_trades == 0
        assert report.summary.win_rate == Decimal("100")
        assert report.summary.largest_win == Decimal("50.00")

    @pytest.mark.asyncio()
    async def test_losing_trade(self) -> None:
        events = [
            _make_fill_event(side="BUY", fill_qty=10, fill_price="150.00"),
            _make_fill_event(side="SELL", fill_qty=10, fill_price="145.00"),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert report.summary.total_pnl == Decimal("-50.00")
        assert report.summary.losing_trades == 1
        assert report.summary.largest_loss == Decimal("-50.00")

    @pytest.mark.asyncio()
    async def test_multiple_trades_mixed(self) -> None:
        events = [
            # Trade 1: AAPL win
            _make_fill_event(symbol="AAPL", side="BUY", fill_qty=10, fill_price="150.00"),
            _make_fill_event(symbol="AAPL", side="SELL", fill_qty=10, fill_price="160.00"),
            # Trade 2: MSFT loss
            _make_fill_event(symbol="MSFT", side="BUY", fill_qty=5, fill_price="300.00"),
            _make_fill_event(symbol="MSFT", side="SELL", fill_qty=5, fill_price="295.00"),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert report.summary.trade_count == 2
        assert report.summary.total_pnl == Decimal("75.00")
        assert report.summary.winning_trades == 1
        assert report.summary.losing_trades == 1
        assert report.summary.avg_win == Decimal("100.00")
        assert report.summary.avg_loss == Decimal("-25.00")

    @pytest.mark.asyncio()
    async def test_win_rate_and_extremes(self) -> None:
        events = [
            _make_fill_event(symbol="AAPL", side="BUY", fill_qty=10, fill_price="100.00"),
            _make_fill_event(symbol="AAPL", side="SELL", fill_qty=10, fill_price="105.00"),
            _make_fill_event(symbol="MSFT", side="BUY", fill_qty=10, fill_price="200.00"),
            _make_fill_event(symbol="MSFT", side="SELL", fill_qty=10, fill_price="197.50"),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert report.summary.win_rate == Decimal("50")
        assert report.summary.largest_win == Decimal("50.00")
        assert report.summary.largest_loss == Decimal("-25.00")

    @pytest.mark.asyncio()
    async def test_short_trade(self) -> None:
        events = [
            _make_fill_event(side="SELL", fill_qty=10, fill_price="150.00"),
            _make_fill_event(side="BUY", fill_qty=10, fill_price="145.00"),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert report.summary.total_pnl == Decimal("50.00")
        assert report.summary.winning_trades == 1

    @pytest.mark.asyncio()
    async def test_partial_close(self) -> None:
        events = [
            _make_fill_event(side="BUY", fill_qty=20, fill_price="100.00"),
            _make_fill_event(side="SELL", fill_qty=10, fill_price="110.00"),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert report.summary.trade_count == 1
        assert report.summary.total_pnl == Decimal("100.00")

    @pytest.mark.asyncio()
    async def test_scale_in(self) -> None:
        events = [
            _make_fill_event(side="BUY", fill_qty=10, fill_price="100.00"),
            _make_fill_event(side="BUY", fill_qty=10, fill_price="90.00"),
            _make_fill_event(side="SELL", fill_qty=20, fill_price="100.00"),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        # avg entry = (100*10 + 90*10)/20 = 95, exit at 100, qty 20 → P&L = 100
        assert report.summary.trade_count == 1
        assert report.summary.total_pnl == Decimal("100.00")

    @pytest.mark.asyncio()
    async def test_slippage_calculation(self) -> None:
        events = [
            _make_fill_event(
                side="BUY",
                fill_qty=10,
                fill_price="150.00",
                intended_price="149.50",
            ),
            _make_fill_event(
                side="SELL",
                fill_qty=10,
                fill_price="155.00",
                intended_price="155.50",
            ),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert len(report.trades) == 1
        # Slippage on exit: |155.00 - 155.50| * 10 = 5.00
        assert report.trades[0].slippage == Decimal("5.000")


# ---------------------------------------------------------------------------
# Risk metrics
# ---------------------------------------------------------------------------


class TestRiskMetrics:
    """Tests for risk metric computation."""

    @pytest.mark.asyncio()
    async def test_risk_check_failures_counted(self) -> None:
        events = [
            _make_event(
                EventType.RISK_CHECK_FAILED,
                symbol="AAPL",
                payload={"reason": "daily_loss"},
            ),
            _make_event(
                EventType.RISK_CHECK_FAILED,
                symbol="MSFT",
                payload={"reason": "position_limit"},
            ),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert report.risk.risk_check_failures == 2
        assert len(report.risk.risk_near_misses) == 2

    @pytest.mark.asyncio()
    async def test_kill_switch_counted(self) -> None:
        events = [
            _make_event(EventType.KILL_SWITCH_ACTIVATED, payload={"reason": "daily_loss"}),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert report.risk.kill_switch_activations == 1

    @pytest.mark.asyncio()
    async def test_drawdown_calculation(self) -> None:
        events = [
            _make_event(EventType.POSITION_CLOSED, payload={"realized_pnl": "100"}),
            _make_event(EventType.POSITION_CLOSED, payload={"realized_pnl": "-150"}),
            _make_event(EventType.POSITION_CLOSED, payload={"realized_pnl": "50"}),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        # Peak at 100, drops to -50 → drawdown = 150
        assert report.risk.max_intraday_drawdown == Decimal("150")

    @pytest.mark.asyncio()
    async def test_max_exposure_calculation(self) -> None:
        events = [
            _make_fill_event(fill_qty=10, fill_price="100.00"),
            _make_fill_event(fill_qty=5, fill_price="200.00"),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert report.risk.max_exposure == Decimal("2000.00")


# ---------------------------------------------------------------------------
# System health
# ---------------------------------------------------------------------------


class TestSystemHealth:
    """Tests for system health computation."""

    @pytest.mark.asyncio()
    async def test_health_metrics(self) -> None:
        t_start = datetime(2026, 3, 11, 13, 15, tzinfo=UTC)
        t_end = datetime(2026, 3, 11, 20, 15, tzinfo=UTC)
        events = [
            _make_event(EventType.SYSTEM_STARTED, timestamp=t_start),
            _make_event(EventType.DATA_DISCONNECTED),
            _make_event(EventType.DATA_RECONNECTED),
            _make_event(EventType.DATA_STALE),
            _make_event(EventType.ORDER_REJECTED),
            _make_event(EventType.ORDER_REJECTED),
            _make_event(EventType.SYSTEM_ERROR),
            _make_event(EventType.SYSTEM_STOPPED, timestamp=t_end),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)

        assert report.health.uptime_start == t_start
        assert report.health.uptime_end == t_end
        assert report.health.data_gaps == 2
        assert report.health.reconnections == 1
        assert report.health.order_rejections == 2
        assert report.health.error_count == 1


# ---------------------------------------------------------------------------
# HTML + CSV formatting
# ---------------------------------------------------------------------------


class TestFormatting:
    """Tests for HTML and CSV output."""

    @pytest.mark.asyncio()
    async def test_html_contains_key_sections(self) -> None:
        events = [
            _make_fill_event(side="BUY", fill_qty=10, fill_price="150.00"),
            _make_fill_event(side="SELL", fill_qty=10, fill_price="155.00"),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)
        html = gen.format_html(report)

        assert "End-of-Day Trading Report" in html
        assert "Executive Summary" in html
        assert "Trade Details" in html
        assert "Risk Metrics" in html
        assert "System Health" in html
        assert "$50.00" in html
        assert "AAPL" in html

    @pytest.mark.asyncio()
    async def test_html_no_trades(self) -> None:
        store = _mock_event_store([])
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)
        html = gen.format_html(report)

        assert "No trades executed today." in html

    @pytest.mark.asyncio()
    async def test_csv_format(self) -> None:
        events = [
            _make_fill_event(side="BUY", fill_qty=10, fill_price="150.00"),
            _make_fill_event(side="SELL", fill_qty=10, fill_price="155.00"),
        ]
        store = _mock_event_store(events)
        gen = EODReportGenerator(store, timezone="US/Eastern")

        report = await gen.generate(_REPORT_DATE)
        csv_str = gen.format_csv(report)

        lines = csv_str.strip().split("\n")
        assert len(lines) == 2  # header + 1 trade
        assert "Entry Time" in lines[0]
        assert "AAPL" in lines[1]
        assert "BUY" in lines[1]


# ---------------------------------------------------------------------------
# EODReportService
# ---------------------------------------------------------------------------


class TestEODReportService:
    """Tests for the report orchestration service."""

    @pytest.mark.asyncio()
    async def test_disabled_service_returns_false(self) -> None:
        from algo_trading.config.models import EmailConfig, EODReportConfig

        config = EODReportConfig(enabled=False)
        email = EmailConfig()
        store = _mock_event_store([])

        service = EODReportService(config, email, store)
        result = await service.run(_REPORT_DATE)

        assert result is False

    @pytest.mark.asyncio()
    async def test_enabled_service_generates_report(self) -> None:
        from algo_trading.config.models import EmailConfig, EODReportConfig

        config = EODReportConfig(enabled=True, schedule="16:15")
        email = EmailConfig()
        store = _mock_event_store([])

        service = EODReportService(config, email, store)
        result = await service.run(_REPORT_DATE)

        # Sender not configured, but report generation succeeds
        assert result is True
        store.replay.assert_called_once()

    def test_schedule_time_parsing(self) -> None:
        from datetime import time as time_type

        from algo_trading.config.models import EmailConfig, EODReportConfig

        config = EODReportConfig(enabled=True, schedule="16:15")
        email = EmailConfig()
        store = AsyncMock()

        service = EODReportService(config, email, store)

        assert service.schedule_time == time_type(hour=16, minute=15)


# ---------------------------------------------------------------------------
# EODReportSender
# ---------------------------------------------------------------------------


class TestEODReportSender:
    """Tests for the email sender."""

    def test_not_configured_without_env(self) -> None:
        from algo_trading.config.models import EmailConfig

        config = EmailConfig()
        sender = EODReportSender(config)

        assert sender.is_configured() is False

    @pytest.mark.asyncio()
    async def test_send_returns_false_when_not_configured(self) -> None:
        from algo_trading.config.models import EmailConfig

        config = EmailConfig()
        sender = EODReportSender(config)

        result = await sender.send(
            subject="Test",
            html_body="<html>test</html>",
        )

        assert result is False
