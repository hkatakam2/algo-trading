"""End-of-day reporting module.

Public API:
    EODReportGenerator — queries day's events and produces HTML + CSV report
    EODReportData — structured report data model
"""

from algo_trading.reports.eod import EODReportData, EODReportGenerator

__all__ = [
    "EODReportData",
    "EODReportGenerator",
]
