import asyncio
import sqlite3

import pytest

from ministry_of_truth import import_sqlite as imp

OLD_SCHEMA = """
CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE feeds(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL UNIQUE, grp TEXT NOT NULL,
  lang TEXT NOT NULL DEFAULT 'pt', max_items INTEGER NOT NULL DEFAULT 3,
  max_age_days INTEGER, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE calendars(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, color TEXT NOT NULL DEFAULT '#444444',
  url_enc TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE sections(
  name TEXT PRIMARY KEY, position INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE runs(
  id INTEGER PRIMARY KEY, edition_date TEXT NOT NULL, started_at TEXT NOT NULL,
  finished_at TEXT, trigger TEXT NOT NULL);
CREATE TABLE section_status(
  run_id INTEGER NOT NULL, section TEXT NOT NULL, ok INTEGER NOT NULL,
  error TEXT, duration_ms INTEGER NOT NULL);
"""


@pytest.fixture
def old_db(tmp_path):
    path = tmp_path / "app.db"
    conn = sqlite3.connect(path)
    conn.executescript(OLD_SCHEMA)
    conn.executescript(
        """
        INSERT INTO settings VALUES ('password_hash','scrypt$aa$bb'),('seeded','1');
        INSERT INTO feeds VALUES (3,'BBC','https://b.example/rss','international','en',3,2,1),
                                 (7,'Off','https://o.example/rss','tech','en',2,NULL,0);
        INSERT INTO calendars VALUES (2,'Feriados','#0d9488','ENC',1);
        INSERT INTO sections VALUES ('weather',1,1),('news',2,0);
        INSERT INTO runs VALUES
          (5,'2026-11-27','2026-11-27T04:30:00','2026-11-27T04:30:05','scheduled');
        INSERT INTO section_status VALUES (5,'weather',1,NULL,10),(5,'news',0,'boom',20);
        """
    )
    conn.commit()
    conn.close()
    return path


async def test_import_copies_every_table_and_keeps_ids(old_db, store, settings):
    counts = await imp.import_sqlite(old_db, settings.database_url)
    assert counts == {
        "settings": 2,
        "feeds": 2,
        "calendars": 1,
        "sections": 2,
        "runs": 1,
        "section_status": 2,
    }
    assert await store.get_setting("password_hash") == "scrypt$aa$bb"
    feeds = await store.list_feeds()
    assert [(f.id, f.name, f.enabled, f.max_age_days) for f in feeds] == [
        (3, "BBC", True, 2),
        (7, "Off", False, None),
    ]
    assert [(s.name, s.enabled) for s in await store.list_sections()] == [
        ("weather", True),
        ("news", False),
    ]
    run = (await store.list_runs())[0]
    assert (run.id, run.trigger) == (5, "scheduled")
    assert [(s.section, s.ok, s.error) for s in await store.section_statuses(5)] == [
        ("weather", True, None),
        ("news", False, "boom"),
    ]


async def test_import_advances_identity_sequences(old_db, store, settings):
    await imp.import_sqlite(old_db, settings.database_url)
    assert await store.add_feed("New", "https://n.example/rss", "tech") == 8
    assert await store.add_calendar("Other", "#000000", "X") == 3
    assert await store.start_run("2026-11-28", "manual", "t") == 6


async def test_import_leaves_the_sqlite_file_untouched(old_db, settings):
    before = old_db.read_bytes()
    await imp.import_sqlite(old_db, settings.database_url)
    assert old_db.read_bytes() == before


async def test_import_refuses_a_populated_database(old_db, store, settings):
    await store.set_setting("seeded", "1")
    with pytest.raises(imp.AlreadyPopulated):
        await imp.import_sqlite(old_db, settings.database_url)
    assert await store.list_feeds() == []  # nothing was copied


async def test_replace_overwrites_the_target(old_db, store, settings):
    await store.set_setting("seeded", "1")
    await store.add_feed("Stale", "https://s.example/rss", "tech")
    await imp.import_sqlite(old_db, settings.database_url, replace=True)
    assert [f.name for f in await store.list_feeds()] == ["BBC", "Off"]
    assert await store.get_setting("password_hash") == "scrypt$aa$bb"


async def test_main_runs_the_import_and_reports_a_populated_target(
    old_db, settings, monkeypatch, capsys
):
    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    assert await asyncio.to_thread(imp.main, [str(old_db)]) == 0
    assert "feeds: 2 rows" in capsys.readouterr().out
    assert await asyncio.to_thread(imp.main, [str(old_db)]) == 1
    assert "already" in capsys.readouterr().err.lower()
    assert await asyncio.to_thread(imp.main, [str(old_db), "--replace"]) == 0
