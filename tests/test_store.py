from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ministry_of_truth import tables as t


async def test_settings_roundtrip(store):
    assert await store.get_setting("a") is None
    await store.set_setting("a", "1")
    await store.set_setting("a", "2")
    assert await store.get_setting("a") == "2"
    await store.set_json("j", ["x", 1])
    assert await store.get_json("j", []) == ["x", 1]
    assert await store.get_json("missing", ["d"]) == ["d"]


async def test_feeds_crud_and_unique_url(store):
    fid = await store.add_feed("BBC", "https://b.example/rss", "international", "en", 3, 2)
    feeds = await store.list_feeds()
    assert [(f.name, f.group, f.max_items, f.max_age_days, f.enabled) for f in feeds] == [
        ("BBC", "international", 3, 2, True)
    ]
    with pytest.raises(IntegrityError):
        await store.add_feed("dup", "https://b.example/rss", "tech")
    await store.set_feed_enabled(fid, False)
    assert await store.list_feeds(enabled_only=True) == []
    await store.delete_feed(fid)
    assert await store.list_feeds() == []


async def test_calendars_and_sections(store):
    cid = await store.add_calendar("Personal", "#112233", "ENC")
    assert (await store.list_calendars())[0].url_enc == "ENC"
    with pytest.raises(IntegrityError):
        await store.add_calendar("Personal", "#000000", "OTHER")
    await store.set_calendar_enabled(cid, False)
    assert await store.list_calendars(enabled_only=True) == []
    await store.delete_calendar(cid)
    await store.set_section("news", 2, True)
    await store.set_section("weather", 1, True)
    await store.set_section("news", 3, False)
    assert [(s.name, s.position, s.enabled) for s in await store.list_sections()] == [
        ("weather", 1, True),
        ("news", 3, False),
    ]


async def test_runs_and_statuses(store):
    rid = await store.start_run("2026-11-27", "scheduled", "2026-11-27T04:30:00")
    await store.add_section_status(rid, "news", False, "boom", 12)
    await store.add_section_status(rid, "agenda", True, None, 3)
    await store.finish_run(rid, "2026-11-27T04:30:05")
    run = (await store.list_runs())[0]
    assert (run.edition_date, run.trigger, run.finished_at) == (
        "2026-11-27",
        "scheduled",
        "2026-11-27T04:30:05",
    )
    statuses = await store.section_statuses(rid)
    assert [(s.section, s.ok, s.error, s.duration_ms) for s in statuses] == [
        ("news", False, "boom", 12),
        ("agenda", True, None, 3),
    ]


async def test_list_runs_is_newest_first_and_limited(store):
    for day in ("2026-11-25", "2026-11-26", "2026-11-27"):
        await store.start_run(day, "scheduled", day)
    assert [r.edition_date for r in await store.list_runs(2)] == ["2026-11-27", "2026-11-26"]


async def _count_seen(store):
    async with store.database.session() as session:
        return await session.scalar(select(func.count()).select_from(t.seen_news))


async def test_seen_news_hides_only_earlier_days_inside_the_window(store):
    day = date(2026, 11, 27)
    await store.record_seen_news(day, [("l1", "t1")])
    assert await store.load_seen_news(day) == (set(), set())  # today is never used
    assert await store.load_seen_news(date(2026, 11, 28)) == ({"l1"}, {"t1"})
    assert await store.load_seen_news(date(2026, 12, 27)) == ({"l1"}, {"t1"})  # 30 days later
    assert await store.load_seen_news(date(2026, 12, 28)) == (set(), set())  # 31 days later


async def test_record_seen_news_accumulates_without_duplicates(store):
    day = date(2026, 11, 27)
    await store.record_seen_news(day, [("l1", "t1"), ("l1", "t1")])
    await store.record_seen_news(day, [("l1", "t1"), ("l2", "t2")])
    assert await _count_seen(store) == 2
    assert await store.load_seen_news(date(2026, 11, 28)) == ({"l1", "l2"}, {"t1", "t2"})


async def test_record_seen_news_prunes_rows_older_than_30_days(store):
    await store.record_seen_news(date(2026, 11, 27), [("old", "old")])
    await store.record_seen_news(date(2026, 12, 28), [("new", "new")])
    assert await _count_seen(store) == 1


async def test_games_crud_order_and_unique_url(store):
    b = await store.add_game("B", "https://b.example/", "second", "en", 2)
    a = await store.add_game("A", "https://a.example/", "first", "pt", 1)
    games = await store.list_games()
    assert [(g.name, g.description, g.lang, g.position, g.enabled) for g in games] == [
        ("A", "first", "pt", 1, True),
        ("B", "second", "en", 2, True),
    ]
    with pytest.raises(IntegrityError):
        await store.add_game("dup", "https://a.example/", "x")
    await store.set_game_position(b, 0)
    assert [g.name for g in await store.list_games()] == ["B", "A"]
    await store.set_game_enabled(a, False)
    assert [g.name for g in await store.list_games(enabled_only=True)] == ["B"]
    await store.delete_game(a)
    assert [g.id for g in await store.list_games()] == [b]
