from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from .config import Settings
from .store import Store

log = logging.getLogger(__name__)

DEFAULT_TIME = (4, 30)


class SchedulerService:
    def __init__(self, store: Store, builder, settings: Settings) -> None:
        self._store, self._builder, self._settings = store, builder, settings
        self._tz = ZoneInfo(settings.timezone)
        self._scheduler = AsyncIOScheduler(timezone=self._tz)

    def _time(self) -> tuple[int, int]:
        """Configured (hour, minute); falls back to 04:30 when missing or invalid."""
        raw_h = self._store.get_setting("generate_hour", "4")
        raw_m = self._store.get_setting("generate_minute", "30")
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

    def _trigger(self) -> CronTrigger:
        hour, minute = self._time()
        return CronTrigger(hour=hour, minute=minute, timezone=self._tz)

    async def _run(self) -> None:
        try:
            await self._builder.build("scheduled")
        except Exception:
            # Never let one failed build kill the schedule; the next day still runs.
            log.exception("scheduled edition build failed")

    def _add_job(self) -> None:
        self._scheduler.add_job(
            self._run,
            self._trigger(),
            id="daily",
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
            replace_existing=True,
        )

    def start(self) -> None:
        self._add_job()
        self._scheduler.start()

    def reschedule(self) -> None:
        if self._scheduler.get_job("daily") is None:
            self._add_job()
        else:
            self._scheduler.reschedule_job("daily", trigger=self._trigger())

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    async def catch_up(self, now: datetime | None = None) -> bool:
        """Build today's edition if it is missing and the scheduled time has passed.

        Never raises: failures are logged and reported as False.
        """
        try:
            now = now.astimezone(self._tz) if now else datetime.now(self._tz)
            hour, minute = self._time()
            if self._builder.edition_exists(now.date()) or (now.hour, now.minute) < (hour, minute):
                return False
            await self._builder.build("catchup", now)
            return True
        except Exception:
            log.exception("startup catch-up failed")
            return False
