import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from ministry_of_truth.crypto import Crypto
from ministry_of_truth.edition import EditionBuilder

TZ = ZoneInfo("America/Sao_Paulo")
NOW = datetime(2026, 11, 27, 4, 30, tzinfo=TZ)


class Ok:
    name, title, timeout = "ok", "Okay", 1.0

    async def fetch(self, ctx):
        return {"marker": "FINE"}


class Boom:
    name, title, timeout = "boom", "Boom", 1.0

    async def fetch(self, ctx):
        raise RuntimeError("kaput")


class Slow:
    name, title, timeout = "slow", "Slow", 0.05

    async def fetch(self, ctx):
        await asyncio.sleep(1)


class Off(Ok):
    name = "off"


def render(outcomes, now):
    return "|".join(f"{o.name}:{o.ok}:{o.error or o.data['marker']}" for o in outcomes)


@pytest.fixture
async def builder(settings, store):
    for pos, name in enumerate(["ok", "boom", "slow", "off"], start=1):
        await store.set_section(name, pos, name != "off")
    registry = {s.name: s for s in (Ok(), Boom(), Slow(), Off())}
    b = EditionBuilder(Crypto(settings.fernet_key), settings, registry, render)
    b.store = store
    return b, store, settings


async def test_failures_are_isolated_and_edition_is_published(builder):
    b, store, settings = builder
    path = await b.build("manual", NOW)
    html = path.read_text()
    assert path == settings.editions_dir / "2026-11-27" / "index.html"
    assert html.startswith("ok:True:FINE|boom:False:RuntimeError: kaput|slow:False:")
    assert "off" not in html
    assert (settings.editions_dir / "latest").resolve() == path.parent.resolve()
    assert b.edition_exists(NOW.date())
    run = (await store.list_runs())[0]
    assert run.finished_at and run.trigger == "manual"
    assert {s.section: s.ok for s in await store.section_statuses(run.id)} == {
        "ok": True,
        "boom": False,
        "slow": False,
    }


async def test_old_editions_pruned(builder):
    b, _, settings = builder
    for day in ("2026-10-01", "2026-11-20"):
        d = settings.editions_dir / day
        d.mkdir(parents=True)
        (d / "index.html").write_text("old")
    await b.build("manual", NOW)
    assert not (settings.editions_dir / "2026-10-01").exists()
    assert (settings.editions_dir / "2026-11-20").exists()


async def test_concurrent_build_is_skipped(builder):
    b, _, _ = builder
    first = asyncio.create_task(b.build("manual", NOW))
    await asyncio.sleep(0)
    assert await b.build("manual", NOW) is None
    assert await first is not None


class NotDict:
    name, title, timeout = "none", "None", 1.0

    async def fetch(self, ctx):
        return None


class ListResult:
    name, title, timeout = "list", "List", 1.0

    async def fetch(self, ctx):
        return [1, 2]


async def test_renderer_failure_finishes_run_and_releases_lock(builder):
    b, store, settings = builder

    def broken(outcomes, now):
        raise RuntimeError("render exploded")

    b.renderer = broken
    with pytest.raises(RuntimeError, match="render exploded"):
        await b.build("manual", NOW)
    run = (await store.list_runs())[0]
    assert run.finished_at is not None
    assert {s.section for s in await store.section_statuses(run.id)} == {"ok", "boom", "slow"}
    assert not b.edition_exists(NOW.date())

    b.renderer = render
    path = await b.build("manual", NOW)
    assert path is not None and path.exists()


async def test_non_dict_fetch_result_is_a_failure(builder):
    b, store, _ = builder
    seen = []

    def capture(outcomes, now):
        seen.extend(outcomes)
        return "x"

    b.renderer = capture
    b.registry = {"none": NotDict(), "list": ListResult()}
    await store.set_section("none", 1, True)
    await store.set_section("list", 2, True)
    await b.build("manual", NOW)
    by_name = {o.name: o for o in seen}
    for name in ("none", "list"):
        assert by_name[name].ok is False
        assert by_name[name].data is None
        assert by_name[name].error == "section returned a non-dict result"


async def test_invalid_and_non_matching_day_dirs_are_ignored_by_prune(builder):
    b, _, settings = builder
    for day in ("2026-13-45", "2026-11-2x", "2026-10-01"):
        d = settings.editions_dir / day
        d.mkdir(parents=True)
        (d / "index.html").write_text("old")
    await b.build("manual", NOW)
    assert (settings.editions_dir / "2026-13-45").exists()
    assert (settings.editions_dir / "2026-11-2x").exists()
    assert not (settings.editions_dir / "2026-10-01").exists()


async def test_prune_failure_does_not_fail_published_build(builder, monkeypatch, caplog):
    b, _, settings = builder
    d = settings.editions_dir / "2026-10-01"
    d.mkdir(parents=True)
    (d / "index.html").write_text("old")

    def refuse(path, *a, **kw):
        raise OSError("disk on fire")

    monkeypatch.setattr("ministry_of_truth.edition.shutil.rmtree", refuse)
    path = await b.build("manual", NOW)
    assert path.read_text().startswith("ok:True:FINE")
    assert b.edition_exists(NOW.date())
    assert "pruning old editions failed" in caplog.text


async def test_unknown_enabled_section_name_is_skipped(builder):
    b, store, _ = builder
    seen = []

    def capture(outcomes, now):
        seen.extend(outcomes)
        return "x"

    b.renderer = capture
    await store.set_section("ghost", 9, True)
    await b.build("manual", NOW)
    assert [o.name for o in seen] == ["ok", "boom", "slow"]
    run = (await store.list_runs())[0]
    assert "ghost" not in {s.section for s in await store.section_statuses(run.id)}


async def test_shutdown_cancels_a_running_build_and_closes_its_run(builder):
    b, store, _ = builder
    started = asyncio.Event()

    class Hang:
        name, title, timeout = "hang", "Hang", 60.0

        async def fetch(self, ctx):
            started.set()
            await asyncio.sleep(30)

    b.registry = {"hang": Hang()}
    await store.set_section("hang", 1, True)
    task = asyncio.create_task(b.build("manual", NOW))
    await asyncio.wait_for(started.wait(), 5)
    await b.shutdown()
    assert task.cancelled()
    assert (await store.list_runs())[0].finished_at is not None
    assert not b.is_building


async def test_shutdown_with_no_build_is_a_noop(builder):
    b, _, _ = builder
    await b.shutdown()
