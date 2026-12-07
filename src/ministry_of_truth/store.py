from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from postgres_component import PostgresComponent
from python_components import Component
from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from . import tables as t

SEEN_NEWS_DAYS = 30


@dataclass(frozen=True)
class Feed:
    id: int
    name: str
    url: str
    group: str
    lang: str
    max_items: int
    max_age_days: int | None
    enabled: bool


@dataclass(frozen=True)
class Calendar:
    id: int
    name: str
    color: str
    url_enc: str
    enabled: bool


@dataclass(frozen=True)
class SectionConfig:
    name: str
    position: int
    enabled: bool


@dataclass(frozen=True)
class Run:
    id: int
    edition_date: str
    started_at: str
    finished_at: str | None
    trigger: str


@dataclass(frozen=True)
class SectionStatus:
    section: str
    ok: bool
    error: str | None
    duration_ms: int


@dataclass(frozen=True)
class Game:
    id: int
    name: str
    url: str
    description: str
    lang: str
    position: int
    enabled: bool


class Store(Component):
    """Async persistence over the injected PostgresComponent; one transaction per method."""

    database: PostgresComponent  # injected by the System

    def __init__(self) -> None:
        super().__init__()
        self.using(["database"])

    def start(self) -> None:
        return None

    def shutdown(self) -> None:
        return None

    # settings
    async def get_setting(self, key: str, default: str | None = None) -> str | None:
        async with self.database.session() as session:
            value = await session.scalar(select(t.settings.c.value).where(t.settings.c.key == key))
        return default if value is None else value

    async def set_setting(self, key: str, value: str) -> None:
        stmt = pg_insert(t.settings).values(key=key, value=value)
        stmt = stmt.on_conflict_do_update(
            index_elements=[t.settings.c.key], set_={"value": stmt.excluded.value}
        )
        async with self.database.session() as session:
            await session.execute(stmt)

    async def get_json(self, key: str, default: Any) -> Any:
        raw = await self.get_setting(key)
        return default if raw is None else json.loads(raw)

    async def set_json(self, key: str, value: Any) -> None:
        await self.set_setting(key, json.dumps(value))

    # feeds
    @staticmethod
    def _feed(r) -> Feed:
        return Feed(r.id, r.name, r.url, r.grp, r.lang, r.max_items, r.max_age_days, r.enabled)

    async def list_feeds(self, enabled_only: bool = False) -> list[Feed]:
        stmt = select(t.feeds).order_by(t.feeds.c.id)
        if enabled_only:
            stmt = stmt.where(t.feeds.c.enabled.is_(True))
        async with self.database.session() as session:
            rows = (await session.execute(stmt)).all()
        return [self._feed(r) for r in rows]

    async def add_feed(
        self,
        name: str,
        url: str,
        group: str,
        lang: str = "pt",
        max_items: int = 3,
        max_age_days: int | None = None,
    ) -> int:
        stmt = (
            insert(t.feeds)
            .values(
                name=name,
                url=url,
                grp=group,
                lang=lang,
                max_items=max_items,
                max_age_days=max_age_days,
            )
            .returning(t.feeds.c.id)
        )
        async with self.database.session() as session:
            return int(await session.scalar(stmt))

    async def set_feed_enabled(self, feed_id: int, enabled: bool) -> None:
        async with self.database.session() as session:
            await session.execute(
                update(t.feeds).where(t.feeds.c.id == feed_id).values(enabled=enabled)
            )

    async def delete_feed(self, feed_id: int) -> None:
        async with self.database.session() as session:
            await session.execute(delete(t.feeds).where(t.feeds.c.id == feed_id))

    # calendars
    @staticmethod
    def _cal(r) -> Calendar:
        return Calendar(r.id, r.name, r.color, r.url_enc, r.enabled)

    async def list_calendars(self, enabled_only: bool = False) -> list[Calendar]:
        stmt = select(t.calendars).order_by(t.calendars.c.id)
        if enabled_only:
            stmt = stmt.where(t.calendars.c.enabled.is_(True))
        async with self.database.session() as session:
            rows = (await session.execute(stmt)).all()
        return [self._cal(r) for r in rows]

    async def add_calendar(self, name: str, color: str, url_enc: str) -> int:
        stmt = (
            insert(t.calendars)
            .values(name=name, color=color, url_enc=url_enc)
            .returning(t.calendars.c.id)
        )
        async with self.database.session() as session:
            return int(await session.scalar(stmt))

    async def set_calendar_enabled(self, cal_id: int, enabled: bool) -> None:
        async with self.database.session() as session:
            await session.execute(
                update(t.calendars).where(t.calendars.c.id == cal_id).values(enabled=enabled)
            )

    async def delete_calendar(self, cal_id: int) -> None:
        async with self.database.session() as session:
            await session.execute(delete(t.calendars).where(t.calendars.c.id == cal_id))

    # games
    @staticmethod
    def _game(r) -> Game:
        return Game(r.id, r.name, r.url, r.description, r.lang, r.position, r.enabled)

    async def list_games(self, enabled_only: bool = False) -> list[Game]:
        stmt = select(t.games).order_by(t.games.c.position, t.games.c.id)
        if enabled_only:
            stmt = stmt.where(t.games.c.enabled.is_(True))
        async with self.database.session() as session:
            rows = (await session.execute(stmt)).all()
        return [self._game(r) for r in rows]

    async def add_game(
        self, name: str, url: str, description: str, lang: str = "pt", position: int = 1
    ) -> int:
        stmt = (
            insert(t.games)
            .values(name=name, url=url, description=description, lang=lang, position=position)
            .returning(t.games.c.id)
        )
        async with self.database.session() as session:
            return int(await session.scalar(stmt))

    async def set_game_enabled(self, game_id: int, enabled: bool) -> None:
        async with self.database.session() as session:
            await session.execute(
                update(t.games).where(t.games.c.id == game_id).values(enabled=enabled)
            )

    async def set_game_position(self, game_id: int, position: int) -> None:
        async with self.database.session() as session:
            await session.execute(
                update(t.games).where(t.games.c.id == game_id).values(position=position)
            )

    async def delete_game(self, game_id: int) -> None:
        async with self.database.session() as session:
            await session.execute(delete(t.games).where(t.games.c.id == game_id))

    # sections
    async def list_sections(self) -> list[SectionConfig]:
        stmt = select(t.sections).order_by(t.sections.c.position, t.sections.c.name)
        async with self.database.session() as session:
            rows = (await session.execute(stmt)).all()
        return [SectionConfig(r.name, r.position, r.enabled) for r in rows]

    async def set_section(self, name: str, position: int, enabled: bool) -> None:
        stmt = pg_insert(t.sections).values(name=name, position=position, enabled=enabled)
        stmt = stmt.on_conflict_do_update(
            index_elements=[t.sections.c.name],
            set_={"position": stmt.excluded.position, "enabled": stmt.excluded.enabled},
        )
        async with self.database.session() as session:
            await session.execute(stmt)

    # runs
    async def start_run(self, edition_date: str, trigger: str, started_at: str) -> int:
        stmt = (
            insert(t.runs)
            .values(edition_date=edition_date, trigger=trigger, started_at=started_at)
            .returning(t.runs.c.id)
        )
        async with self.database.session() as session:
            return int(await session.scalar(stmt))

    async def finish_run(self, run_id: int, finished_at: str) -> None:
        async with self.database.session() as session:
            await session.execute(
                update(t.runs).where(t.runs.c.id == run_id).values(finished_at=finished_at)
            )

    async def add_section_status(
        self, run_id: int, section: str, ok: bool, error: str | None, duration_ms: int
    ) -> None:
        async with self.database.session() as session:
            await session.execute(
                insert(t.section_status).values(
                    run_id=run_id, section=section, ok=ok, error=error, duration_ms=duration_ms
                )
            )

    async def list_runs(self, limit: int = 20) -> list[Run]:
        stmt = select(t.runs).order_by(t.runs.c.id.desc()).limit(limit)
        async with self.database.session() as session:
            rows = (await session.execute(stmt)).all()
        return [Run(r.id, r.edition_date, r.started_at, r.finished_at, r.trigger) for r in rows]

    async def section_statuses(self, run_id: int) -> list[SectionStatus]:
        stmt = (
            select(t.section_status)
            .where(t.section_status.c.run_id == run_id)
            .order_by(t.section_status.c.id)
        )
        async with self.database.session() as session:
            rows = (await session.execute(stmt)).all()
        return [SectionStatus(r.section, r.ok, r.error, r.duration_ms) for r in rows]

    # news memory
    async def load_seen_news(self, before: date) -> tuple[set[str], set[str]]:
        """Links and titles shown in editions dated in [before - 30 days, before)."""
        since = before - timedelta(days=SEEN_NEWS_DAYS)
        stmt = select(t.seen_news.c.link, t.seen_news.c.title).where(
            t.seen_news.c.edition_date >= since, t.seen_news.c.edition_date < before
        )
        async with self.database.session() as session:
            rows = (await session.execute(stmt)).all()
        return {r.link for r in rows}, {r.title for r in rows}

    async def record_seen_news(self, day: date, items: list[tuple[str, str]]) -> None:
        """Remember today's picked items (union with earlier builds of the same day), and
        forget anything older than 30 days."""
        async with self.database.session() as session:
            existing = await session.execute(
                select(t.seen_news.c.link, t.seen_news.c.title).where(
                    t.seen_news.c.edition_date == day
                )
            )
            known = {(r.link, r.title) for r in existing}
            fresh = [
                {"edition_date": day, "link": link, "title": title}
                for link, title in dict.fromkeys(items)
                if (link, title) not in known
            ]
            if fresh:
                await session.execute(insert(t.seen_news), fresh)
            await session.execute(
                delete(t.seen_news).where(
                    t.seen_news.c.edition_date < day - timedelta(days=SEEN_NEWS_DAYS)
                )
            )
