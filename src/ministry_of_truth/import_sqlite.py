from __future__ import annotations

import argparse
import asyncio
import os
import sqlite3
import sys
from pathlib import Path

from postgres_component import PostgresComponent
from sqlalchemy import Boolean, insert, select, text

from . import migrate
from . import tables as t
from .config import normalize_database_url

# Parents first. seen_news is deliberately not copied: the old database has no news history.
TABLES = [t.settings, t.feeds, t.calendars, t.sections, t.runs, t.section_status]
KEEP_IDS = [t.feeds, t.calendars, t.runs]


class AlreadyPopulated(RuntimeError):
    pass


def _read_sqlite(path: Path) -> dict[str, list[dict]]:
    conn = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        data: dict[str, list[dict]] = {}
        for table in TABLES:
            bools = [c.name for c in table.c if isinstance(c.type, Boolean)]
            rows = []
            # Table names come from the fixed TABLES list above.
            for raw in conn.execute(f"SELECT * FROM {table.name} ORDER BY rowid"):
                row = dict(raw)
                for name in bools:
                    row[name] = bool(row[name])
                rows.append(row)
            data[table.name] = rows
        return data
    finally:
        conn.close()


async def import_sqlite(path: Path, database_url: str, *, replace: bool = False) -> dict[str, int]:
    data = await asyncio.to_thread(_read_sqlite, Path(path))
    database = PostgresComponent(url=database_url)
    await database.start()
    try:
        async with database.session() as session:
            populated = [
                table.name
                for table in TABLES
                if (await session.execute(select(table).limit(1))).first() is not None
            ]
            if populated and not replace:
                raise AlreadyPopulated(
                    "target database already has data in: "
                    + ", ".join(populated)
                    + " (use --replace to overwrite)"
                )
            names = ", ".join(table.name for table in TABLES)
            await session.execute(text(f"TRUNCATE {names} RESTART IDENTITY"))
            for table in TABLES:
                if data[table.name]:
                    await session.execute(insert(table), data[table.name])
            for table in KEEP_IDS:
                await session.execute(
                    text(
                        f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM {table.name}), 1), "
                        f"(SELECT MAX(id) IS NOT NULL FROM {table.name}))"
                    )
                )
    finally:
        await database.shutdown()
    return {name: len(rows) for name, rows in data.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ministry_of_truth.import_sqlite")
    parser.add_argument("sqlite_path", type=Path)
    parser.add_argument("--replace", action="store_true", help="overwrite existing Postgres data")
    args = parser.parse_args(argv)
    url = normalize_database_url(os.environ["DATABASE_URL"])
    migrate.upgrade(url)
    try:
        counts = asyncio.run(import_sqlite(args.sqlite_path, url, replace=args.replace))
    except AlreadyPopulated as exc:
        print(exc, file=sys.stderr)
        return 1
    for name, count in counts.items():
        print(f"{name}: {count} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
