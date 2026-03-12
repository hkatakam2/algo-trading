"""EOD report scheduling and orchestration.

Ties together the report generator, sender, and event store to run
the EOD report after market close and email the results.
"""

from __future__ import annotations

from datetime import date, time
from typing import TYPE_CHECKING

from algo_trading.config.models import EmailConfig, EODReportConfig
from algo_trading.logging import get_logger
from algo_trading.reports.eod import EODReportGenerator
from algo_trading.reports.sender import EODReportSender

if TYPE_CHECKING:
    from algo_trading.event_store.base import EventStore

logger = get_logger("SYSTEM")


class EODReportService:
    """Orchestrates EOD report generation and delivery.

    Parameters
    ----------
    config:
        EOD report configuration.
    email_config:
        Email (SendGrid) configuration.
    event_store:
        Event store for querying the day's events.
    timezone:
        Trading timezone.
    """

    def __init__(
        self,
        config: EODReportConfig,
        email_config: EmailConfig,
        event_store: EventStore,
        *,
        timezone: str = "US/Eastern",
    ) -> None:
        self._config = config
        self._generator = EODReportGenerator(event_store, timezone=timezone)
        self._sender = EODReportSender(email_config)
        self._timezone = timezone

    @property
    def schedule_time(self) -> time:
        """Parse the configured schedule time (HH:MM format)."""
        hours, minutes = self._config.schedule.split(":")
        return time(hour=int(hours), minute=int(minutes))

    @property
    def enabled(self) -> bool:
        return self._config.enabled

    async def run(self, report_date: date | None = None) -> bool:
        """Generate and send the EOD report.

        Returns True if the report was generated and sent successfully.
        """
        if not self._config.enabled:
            logger.info("eod_report_disabled")
            return False

        try:
            report = await self._generator.generate(report_date)
        except Exception:
            logger.exception("eod_report_generation_failed")
            return False

        html = self._generator.format_html(report)
        csv_content = self._generator.format_csv(report)
        csv_filename = f"trades_{report.report_date.isoformat()}.csv"

        subject = (
            f"EOD Report {report.report_date.strftime('%Y-%m-%d')} "
            f"| P&L: ${report.summary.total_pnl:,.2f} "
            f"| {report.summary.trade_count} trades"
        )

        if not self._sender.is_configured():
            logger.warning("eod_report_sender_not_configured")
            logger.info(
                "eod_report_summary",
                date=str(report.report_date),
                total_pnl=str(report.summary.total_pnl),
                trades=report.summary.trade_count,
                win_rate=str(report.summary.win_rate),
            )
            return True

        sent: bool = await self._sender.send(
            subject=subject,
            html_body=html,
            csv_content=csv_content,
            csv_filename=csv_filename,
        )

        return sent
