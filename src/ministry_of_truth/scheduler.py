from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from python_components import Component

from .config import Settings
from .edition import EditionBuilder
from .store import Store

log = logging.getLogger(__name__)

DEFAULT_TIME = (4, 30)


class SchedulerService(Component):
    store: Store  # injected by the System
    builder: EditionBuilder  # injected by the System

    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.using(["store", "builder"])
        self._settings = settings
        self._tz = ZoneInfo(settings.timezone)
        self._scheduler: AsyncIOScheduler | None = None
        self._catch_up_task: asyncio.Task | None = None

    async def _time(self) -> tuple[int, int]:
        """Configured (hour, minute); falls back to 04:30 when missing or invalid."""
        raw_h = await self.store.get_setting("generate_hour", "4")
        raw_m = await self.store.get_setting("generate_minute", "30")
        try:
            hour, minute = int(raw_h), int(raw_m)
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return hour, minute
        except (TypeError, ValueError):
            pass
        log.warning(
            "invalid generation time %r:%r, falling back to %02d:%02d",
            raw_h,
            raw_m,
            *DEFAULT_TIME,
        )
        return DEFAULT_TIME

    async def _trigger(self) -> CronTrigger:
        hour, minute = await self._time()
        return CronTrigger(hour=hour, minute=minute, timezone=self._tz)

    async def _run(self) -> None:
        try:
            await self.builder.build("scheduled")
        except Exception:
            # Never let one failed build kill the schedule; the next day still runs.
            log.exception("scheduled edition build failed")

    def _add_job(self, trigger: CronTrigger) -> None:
        self._scheduler.add_job(
            self._run,
            trigger,
            id="daily",
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
            replace_existing=True,
        )

    async def start_scheduler(self) -> None:
        self._scheduler = AsyncIOScheduler(timezone=self._tz)
        self._add_job(await self._trigger())
        self._scheduler.start()

    async def start(self) -> None:
        await self.start_scheduler()
        # Background task: must not delay startup. Keep a reference so it is not GC'd.
        self._catch_up_task = asyncio.create_task(self.catch_up())

    async def reschedule(self) -> None:
        trigger = await self._trigger()
        if self._scheduler.get_job("daily") is None:
            self._add_job(trigger)
        else:
            self._scheduler.reschedule_job("daily", trigger=trigger)

    async def shutdown(self) -> None:
        task = self._catch_up_task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait([task])
        if self._scheduler is not None and self._scheduler.running:
            self._scheduler.shutdown(wait=False)
            # AsyncIOScheduler applies the shutdown via the event loop; yield so it lands.
            await asyncio.sleep(0)

    async def catch_up(self, now: datetime | None = None) -> bool:
        """Build today's edition if it is missing and the scheduled time has passed.

        Never raises: failures are logged and reported as False.
        """
        try:
            now = now.astimezone(self._tz) if now else datetime.now(self._tz)
            hour, minute = await self._time()
            if self.builder.edition_exists(now.date()) or (now.hour, now.minute) < (hour, minute):
                return False
            await self.builder.build("catchup", now)
            return True
        except Exception:
            log.exception("startup catch-up failed")
            return False
