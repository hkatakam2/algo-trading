"""Task scheduler for market boot, shutdown, reconciliation, and EOD reports."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from datetime import time
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from algo_trading.config import Settings
from algo_trading.logging import get_logger
from algo_trading.reports.scheduler import EODReportService
from algo_trading.system.engine import TradingEngine, _shift_time

logger = get_logger("SYSTEM")


class TradingScheduler:
    """APScheduler wrapper for trading lifecycle tasks."""

    def __init__(
        self,
        engine: TradingEngine,
        settings: Settings,
        *,
        eod_report_service: EODReportService | None = None,
    ) -> None:
        self._engine = engine
        self._settings = settings
        self._scheduler = AsyncIOScheduler(timezone=settings.trading.timezone)
        self._tracked_tasks: set[asyncio.Task[None]] = set()
        self._running = False
        self._eod_report_service = eod_report_service

    def start(self) -> None:
        if self._running:
            return

        boot_time = self._compute_boot_time()
        shutdown_time = self._compute_shutdown_time()

        self._scheduler.add_job(
            self._wrap_async(self._engine.boot, "pre_market_boot"),
            CronTrigger(hour=boot_time.hour, minute=boot_time.minute),
            id="pre_market_boot",
            replace_existing=True,
        )
        self._scheduler.add_job(
            self._wrap_async(self._engine.shutdown, "post_market_shutdown", reason="scheduled"),
            CronTrigger(hour=shutdown_time.hour, minute=shutdown_time.minute),
            id="post_market_shutdown",
            replace_existing=True,
        )

        self._scheduler.add_job(
            self._wrap_async(
                self._engine.reconcile,
                "periodic_reconcile",
                reason="periodic",
                require_market_open=True,
            ),
            IntervalTrigger(minutes=self._settings.reconciliation.periodic_minutes),
            id="periodic_reconcile",
            replace_existing=True,
        )

        # Schedule EOD report after market close
        if self._eod_report_service and self._eod_report_service.enabled:
            eod_time = self._eod_report_service.schedule_time
            eod_service = self._eod_report_service
            assert eod_service is not None

            async def _run_eod_report() -> None:
                await eod_service.run()

            self._scheduler.add_job(
                self._wrap_async(_run_eod_report, "eod_report"),
                CronTrigger(
                    hour=eod_time.hour,
                    minute=eod_time.minute,
                    day_of_week="mon-fri",
                ),
                id="eod_report",
                replace_existing=True,
            )
            logger.info(
                "eod_report_scheduled",
                time=f"{eod_time.hour:02d}:{eod_time.minute:02d}",
            )

        self._scheduler.start()
        self._running = True
        logger.info(
            "trading_scheduler_started",
            boot_time=f"{boot_time.hour:02d}:{boot_time.minute:02d}",
            shutdown_time=f"{shutdown_time.hour:02d}:{shutdown_time.minute:02d}",
            periodic_minutes=self._settings.reconciliation.periodic_minutes,
        )

        if self._engine.should_boot_now():
            task = asyncio.create_task(self._engine.boot())
            self._track_task(task)

    def stop(self) -> None:
        if not self._running:
            return
        self._scheduler.shutdown(wait=False)
        self._running = False
        logger.info("trading_scheduler_stopped")

    def _compute_boot_time(self) -> time:
        open_time = self._parse_hhmm(self._settings.trading.market_open)
        return _shift_time(open_time, -self._settings.trading.pre_market_boot_minutes)

    def _compute_shutdown_time(self) -> time:
        close_time = self._parse_hhmm(self._settings.trading.market_close)
        return _shift_time(close_time, self._settings.trading.post_market_shutdown_minutes)

    @staticmethod
    def _parse_hhmm(value: str) -> time:
        hours, minutes = value.split(":")
        return time(hour=int(hours), minute=int(minutes))

    def _wrap_async(
        self,
        coro_fn: Callable[..., Coroutine[Any, Any, None]],
        job_name: str,
        **kwargs: object,
    ) -> Callable[[], None]:
        def _runner() -> None:
            async def _task() -> None:
                try:
                    await coro_fn(**kwargs)
                except Exception:
                    logger.exception("scheduled_job_failed", job=job_name)

            task = asyncio.create_task(_task())
            self._track_task(task)

        return _runner

    def _track_task(self, task: asyncio.Task[None]) -> None:
        self._tracked_tasks.add(task)

        def _cleanup(done_task: asyncio.Task[None]) -> None:
            self._tracked_tasks.discard(done_task)

        task.add_done_callback(_cleanup)
