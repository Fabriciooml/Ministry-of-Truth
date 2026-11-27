from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS feeds(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL UNIQUE, grp TEXT NOT NULL,
  lang TEXT NOT NULL DEFAULT 'pt', max_items INTEGER NOT NULL DEFAULT 3,
  max_age_days INTEGER, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS calendars(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, color TEXT NOT NULL DEFAULT '#444444',
  url_enc TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS sections(
  name TEXT PRIMARY KEY, position INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY, edition_date TEXT NOT NULL, started_at TEXT NOT NULL,
  finished_at TEXT, trigger TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS section_status(
  run_id INTEGER NOT NULL, section TEXT NOT NULL, ok INTEGER NOT NULL,
  error TEXT, duration_ms INTEGER NOT NULL);
"""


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


class Store:
    def __init__(self, db_path: Path) -> None:
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(self._path)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    # settings
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as c:
            row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._connect() as c:
            c.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def get_json(self, key: str, default: Any) -> Any:
        raw = self.get_setting(key)
        return default if raw is None else json.loads(raw)

    def set_json(self, key: str, value: Any) -> None:
        self.set_setting(key, json.dumps(value))

    # feeds
    @staticmethod
    def _feed(r: sqlite3.Row) -> Feed:
        return Feed(
            r["id"],
            r["name"],
            r["url"],
            r["grp"],
            r["lang"],
            r["max_items"],
            r["max_age_days"],
            bool(r["enabled"]),
        )

    def list_feeds(self, enabled_only: bool = False) -> list[Feed]:
        sql = "SELECT * FROM feeds" + (" WHERE enabled=1" if enabled_only else "") + " ORDER BY id"
        with self._connect() as c:
            return [self._feed(r) for r in c.execute(sql)]

    def add_feed(
        self,
        name: str,
        url: str,
        group: str,
        lang: str = "pt",
        max_items: int = 3,
        max_age_days: int | None = None,
    ) -> int:
        with self._connect() as c:
            cur = c.execute(
                "INSERT INTO feeds(name,url,grp,lang,max_items,max_age_days) VALUES(?,?,?,?,?,?)",
                (name, url, group, lang, max_items, max_age_days),
            )
            return int(cur.lastrowid)

    def set_feed_enabled(self, feed_id: int, enabled: bool) -> None:
        with self._connect() as c:
            c.execute("UPDATE feeds SET enabled=? WHERE id=?", (int(enabled), feed_id))

    def delete_feed(self, feed_id: int) -> None:
        with self._connect() as c:
            c.execute("DELETE FROM feeds WHERE id=?", (feed_id,))

    # calendars
    @staticmethod
    def _cal(r: sqlite3.Row) -> Calendar:
        return Calendar(r["id"], r["name"], r["color"], r["url_enc"], bool(r["enabled"]))

    def list_calendars(self, enabled_only: bool = False) -> list[Calendar]:
        sql = (
            "SELECT * FROM calendars"
            + (" WHERE enabled=1" if enabled_only else "")
            + " ORDER BY id"
        )
        with self._connect() as c:
            return [self._cal(r) for r in c.execute(sql)]

    def add_calendar(self, name: str, color: str, url_enc: str) -> int:
        with self._connect() as c:
            cur = c.execute(
                "INSERT INTO calendars(name,color,url_enc) VALUES(?,?,?)", (name, color, url_enc)
            )
            return int(cur.lastrowid)

    def set_calendar_enabled(self, cal_id: int, enabled: bool) -> None:
        with self._connect() as c:
            c.execute("UPDATE calendars SET enabled=? WHERE id=?", (int(enabled), cal_id))

    def delete_calendar(self, cal_id: int) -> None:
        with self._connect() as c:
            c.execute("DELETE FROM calendars WHERE id=?", (cal_id,))

    # sections
    def list_sections(self) -> list[SectionConfig]:
        with self._connect() as c:
            rows = c.execute("SELECT * FROM sections ORDER BY position, name").fetchall()
        return [SectionConfig(r["name"], r["position"], bool(r["enabled"])) for r in rows]

    def set_section(self, name: str, position: int, enabled: bool) -> None:
        with self._connect() as c:
            c.execute(
                "INSERT INTO sections(name,position,enabled) VALUES(?,?,?) "
                "ON CONFLICT(name) DO UPDATE SET position=excluded.position, "
                "enabled=excluded.enabled",
                (name, position, int(enabled)),
            )

    # runs
    def start_run(self, edition_date: str, trigger: str, started_at: str) -> int:
        with self._connect() as c:
            cur = c.execute(
                "INSERT INTO runs(edition_date,started_at,trigger) VALUES(?,?,?)",
                (edition_date, started_at, trigger),
            )
            return int(cur.lastrowid)

    def finish_run(self, run_id: int, finished_at: str) -> None:
        with self._connect() as c:
            c.execute("UPDATE runs SET finished_at=? WHERE id=?", (finished_at, run_id))

    def add_section_status(
        self, run_id: int, section: str, ok: bool, error: str | None, duration_ms: int
    ) -> None:
        with self._connect() as c:
            c.execute(
                "INSERT INTO section_status(run_id,section,ok,error,duration_ms) VALUES(?,?,?,?,?)",
                (run_id, section, int(ok), error, duration_ms),
            )

    def list_runs(self, limit: int = 20) -> list[Run]:
        with self._connect() as c:
            rows = c.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [
            Run(r["id"], r["edition_date"], r["started_at"], r["finished_at"], r["trigger"])
            for r in rows
        ]

    def section_statuses(self, run_id: int) -> list[SectionStatus]:
        with self._connect() as c:
            rows = c.execute(
                "SELECT * FROM section_status WHERE run_id=? ORDER BY rowid", (run_id,)
            ).fetchall()
        return [
            SectionStatus(r["section"], bool(r["ok"]), r["error"], r["duration_ms"]) for r in rows
        ]
