from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from python_components import Component

from .config import Settings
from .crypto import Crypto
from .sections.base import Context, Outcome, Section
from .store import Store

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0 MinistryOfTruth/1.0"
)
DAY_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

Renderer = Callable[[list[Outcome], datetime], str]


def _public_error(exc: BaseException) -> str:
    """Text for the public page: never str(exc), which may carry URLs, queries or secrets."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


class EditionBuilder(Component):
    retention_days = 30

    store: Store  # injected by the System

    def __init__(
        self,
        crypto: Crypto,
        settings: Settings,
        registry: dict[str, Section],
        renderer: Renderer,
    ) -> None:
        super().__init__()
        # "seed" is only an ordering dependency: defaults must exist before anything builds.
        self.using(["store", "seed"])
        self.crypto, self.settings = crypto, settings
        self.registry, self.renderer = registry, renderer
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        return None

    async def shutdown(self) -> None:
        """Cancel a build in flight and wait for it, so its run row is closed before the
        database goes away."""
        task = self._task
        if task is None or task is asyncio.current_task():
            return
        task.cancel()
        await asyncio.wait([task])

    @property
    def is_building(self) -> bool:
        return self._lock.locked()

    def edition_exists(self, day: date) -> bool:
        return (self.settings.editions_dir / day.isoformat() / "index.html").exists()

    async def build(self, trigger: str, now: datetime | None = None) -> Path | None:
        if self._lock.locked():
            return None
        async with self._lock:
            self._task = asyncio.current_task()
            tz = ZoneInfo(self.settings.timezone)
            now = now or datetime.now(tz)
            run_id = await self.store.start_run(now.date().isoformat(), trigger, now.isoformat())
            try:
                configs = await self.store.list_sections()
                sections = [
                    self.registry[c.name] for c in configs if c.enabled and c.name in self.registry
                ]
                async with httpx.AsyncClient(
                    headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=20.0
                ) as http:
                    ctx = Context(self.store, self.crypto, self.settings, now, http)
                    outcomes = list(await asyncio.gather(*(self._run(s, ctx) for s in sections)))
                for o in outcomes:
                    await self.store.add_section_status(
                        run_id, o.name, o.ok, o.error, o.duration_ms
                    )
                path = self._write(now.date(), self.renderer(outcomes, now))
                try:
                    self._prune(now.date())
                except Exception as exc:  # noqa: BLE001 - the edition is already published
                    log.warning("pruning old editions failed: %s", exc)
                return path
            finally:
                # Always close the run row; a failed build propagates its exception after this.
                await self.store.finish_run(run_id, datetime.now(tz).isoformat())
                self._task = None

    async def _run(self, section: Section, ctx: Context) -> Outcome:
        start = time.monotonic()
        public: str | None = None
        try:
            data = await asyncio.wait_for(section.fetch(ctx), timeout=section.timeout)
            if isinstance(data, dict):
                ok, error = True, None
            else:
                data, ok, error = None, False, "section returned a non-dict result"
                public = error
        except TimeoutError:
            data, ok, error = None, False, f"timed out after {section.timeout:g}s"
            public = error
        except Exception as exc:  # noqa: BLE001 - isolation is the point
            log.warning("section %s failed: %s", section.name, exc)
            data, ok, error = None, False, f"{type(exc).__name__}: {exc}"
            public = _public_error(exc)
        ms = int((time.monotonic() - start) * 1000)
        return Outcome(section.name, section.title, ok, data, error, ms, public)

    def _write(self, day: date, html: str) -> Path:
        root = self.settings.editions_dir
        day_dir = root / day.isoformat()
        day_dir.mkdir(parents=True, exist_ok=True)
        tmp = day_dir / "index.html.tmp"
        tmp.write_text(html, encoding="utf-8")
        os.replace(tmp, day_dir / "index.html")
        link, tmp_link = root / "latest", root / ".latest.tmp"
        tmp_link.unlink(missing_ok=True)
        tmp_link.symlink_to(day.isoformat())
        os.replace(tmp_link, link)
        return day_dir / "index.html"

    def _prune(self, today: date) -> None:
        cutoff = today - timedelta(days=self.retention_days)
        for d in self.settings.editions_dir.iterdir():
            if d.is_dir() and not d.is_symlink() and DAY_RE.fullmatch(d.name):
                try:
                    day = date.fromisoformat(d.name)
                except ValueError:
                    continue
                if day < cutoff:
                    shutil.rmtree(d)
