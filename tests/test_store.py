import sqlite3

import pytest

from ministry_of_truth.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "app.db")


def test_settings_roundtrip(store):
    assert store.get_setting("a") is None
    store.set_setting("a", "1")
    store.set_setting("a", "2")
    assert store.get_setting("a") == "2"
    store.set_json("j", ["x", 1])
    assert store.get_json("j", []) == ["x", 1]
    assert store.get_json("missing", ["d"]) == ["d"]


def test_feeds_crud_and_unique_url(store):
    fid = store.add_feed("BBC", "https://b.example/rss", "international", "en", 3, 2)
    feeds = store.list_feeds()
    assert [(f.name, f.group, f.max_items, f.max_age_days, f.enabled) for f in feeds] == [
        ("BBC", "international", 3, 2, True)
    ]
    with pytest.raises(sqlite3.IntegrityError):
        store.add_feed("dup", "https://b.example/rss", "tech")
    store.set_feed_enabled(fid, False)
    assert store.list_feeds(enabled_only=True) == []
    store.delete_feed(fid)
    assert store.list_feeds() == []


def test_calendars_and_sections(store):
    cid = store.add_calendar("Personal", "#112233", "ENC")
    assert store.list_calendars()[0].url_enc == "ENC"
    store.set_calendar_enabled(cid, False)
    assert store.list_calendars(enabled_only=True) == []
    store.delete_calendar(cid)
    store.set_section("news", 2, True)
    store.set_section("weather", 1, True)
    store.set_section("news", 3, False)
    assert [(s.name, s.position, s.enabled) for s in store.list_sections()] == [
        ("weather", 1, True),
        ("news", 3, False),
    ]


def test_runs_and_statuses(store):
    rid = store.start_run("2026-11-27", "scheduled", "2026-11-27T04:30:00")
    store.add_section_status(rid, "news", False, "boom", 12)
    store.finish_run(rid, "2026-11-27T04:30:05")
    run = store.list_runs()[0]
    assert (run.edition_date, run.trigger, run.finished_at) == (
        "2026-11-27",
        "scheduled",
        "2026-11-27T04:30:05",
    )
    st = store.section_statuses(rid)[0]
    assert (st.section, st.ok, st.error, st.duration_ms) == ("news", False, "boom", 12)
