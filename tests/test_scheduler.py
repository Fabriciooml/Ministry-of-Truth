import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from python_components import Component

from ministry_of_truth import system as system_module
from ministry_of_truth.scheduler import SchedulerService
from ministry_of_truth.web.app import create_app

TZ = ZoneInfo("America/Sao_Paulo")


class FakeBuilder:
    def __init__(self, exists=False, fail=False):
        self.exists, self.fail, self.calls, self.days = exists, fail, [], []

    def edition_exists(self, day):
        self.days.append(day)
        return self.exists

    async def build(self, trigger, now=None):
        self.calls.append(trigger)
        if self.fail:
            raise RuntimeError("boom")


@pytest.fixture
async def parts(settings, store):
    await store.set_setting("generate_hour", "4")
    await store.set_setting("generate_minute", "30")
    return settings, store


def make_service(store, builder, settings) -> SchedulerService:
    svc = SchedulerService(settings)
    svc.store, svc.builder = store, builder
    return svc


def hm(job):
    f = {field.name: str(field) for field in job.trigger.fields}
    return f["hour"], f["minute"]


async def test_catch_up_builds_when_missing_and_past_schedule(parts):
    settings, store = parts
    builder = FakeBuilder()
    svc = make_service(store, builder, settings)
    assert await svc.catch_up(datetime(2026, 11, 27, 7, 0, tzinfo=TZ)) is True
    assert builder.calls == ["catchup"]


async def test_catch_up_skips_before_schedule_or_when_present(parts):
    settings, store = parts
    early = FakeBuilder()
    assert (
        await make_service(store, early, settings).catch_up(datetime(2026, 11, 27, 3, 0, tzinfo=TZ))
        is False
    )
    assert early.calls == []
    present = FakeBuilder(exists=True)
    assert (
        await make_service(store, present, settings).catch_up(
            datetime(2026, 11, 27, 7, 0, tzinfo=TZ)
        )
        is False
    )
    assert present.calls == []


async def test_catch_up_boundaries(parts):
    settings, store = parts
    at = FakeBuilder()
    assert (
        await make_service(store, at, settings).catch_up(datetime(2026, 11, 27, 4, 30, tzinfo=TZ))
        is True
    )
    before = FakeBuilder()
    assert (
        await make_service(store, before, settings).catch_up(
            datetime(2026, 11, 27, 4, 29, 59, tzinfo=TZ)
        )
        is False
    )


async def test_catch_up_checks_today_not_yesterday(parts):
    settings, store = parts
    from datetime import date

    class DayBuilder(FakeBuilder):
        def edition_exists(self, day):
            return day == date(2026, 11, 26)

    b = DayBuilder()
    assert (
        await make_service(store, b, settings).catch_up(datetime(2026, 11, 27, 7, 0, tzinfo=TZ))
        is True
    )
    assert b.calls == ["catchup"]


async def test_catch_up_never_raises(parts, caplog):
    settings, store = parts
    svc = make_service(store, FakeBuilder(fail=True), settings)
    with caplog.at_level(logging.ERROR):
        assert await svc.catch_up(datetime(2026, 11, 27, 7, 0, tzinfo=TZ)) is False
    assert "catch" in caplog.text.lower()


async def test_run_logs_and_swallows_build_errors(parts, caplog):
    settings, store = parts
    svc = make_service(store, FakeBuilder(fail=True), settings)
    with caplog.at_level(logging.ERROR):
        await svc._run()
    assert "scheduled" in caplog.text.lower()


async def test_start_registers_daily_job_and_reschedule_updates_it(parts):
    settings, store = parts
    svc = make_service(store, FakeBuilder(), settings)
    await svc.start_scheduler()
    try:
        job = svc._scheduler.get_job("daily")
        assert hm(job) == ("4", "30")
        assert str(job.trigger.timezone) == "America/Sao_Paulo"
        assert job.coalesce is True
        assert job.max_instances == 1
        assert job.misfire_grace_time == 3600
        await store.set_setting("generate_hour", "5")
        await store.set_setting("generate_minute", "0")
        await svc.reschedule()
        assert hm(svc._scheduler.get_job("daily")) == ("5", "0")
    finally:
        await svc.shutdown()


@pytest.mark.parametrize(
    ("hour", "minute"),
    [("abc", "30"), ("4", "xyz"), ("25", "0"), ("4", "60"), ("-1", "5"), ("", "")],
)
async def test_invalid_settings_fall_back(parts, caplog, hour, minute):
    settings, store = parts
    await store.set_setting("generate_hour", hour)
    await store.set_setting("generate_minute", minute)
    svc = make_service(store, FakeBuilder(), settings)
    with caplog.at_level(logging.WARNING):
        await svc.start_scheduler()
    try:
        assert hm(svc._scheduler.get_job("daily")) == ("4", "30")
        assert "invalid" in caplog.text.lower()
    finally:
        await svc.shutdown()


async def test_reschedule_adds_job_when_missing(parts):
    settings, store = parts
    svc = make_service(store, FakeBuilder(), settings)
    await svc.start_scheduler()
    try:
        svc._scheduler.remove_job("daily")
        await svc.reschedule()
        assert hm(svc._scheduler.get_job("daily")) == ("4", "30")
    finally:
        await svc.shutdown()


async def test_shutdown_without_start_is_safe(parts):
    settings, store = parts
    await make_service(store, FakeBuilder(), settings).shutdown()


async def test_shutdown_during_running_build_does_not_hang(parts):
    settings, store = parts
    started = asyncio.Event()

    class Slow(FakeBuilder):
        async def build(self, trigger, now=None):
            started.set()
            await asyncio.sleep(3600)

    svc = make_service(store, Slow(), settings)
    await svc.start_scheduler()
    task = asyncio.create_task(svc._run())
    await asyncio.wait_for(started.wait(), 1)
    await svc.shutdown()
    task.cancel()


async def test_start_launches_scheduler_and_catch_up_and_shutdown_stops_both(parts, monkeypatch):
    settings, store = parts
    svc = make_service(store, FakeBuilder(), settings)
    started, release = asyncio.Event(), asyncio.Event()

    async def fake_catch_up(now=None):
        started.set()
        await release.wait()

    monkeypatch.setattr(svc, "catch_up", fake_catch_up)
    await svc.start()
    await asyncio.wait_for(started.wait(), 1)
    assert svc._scheduler.running
    task = svc._catch_up_task
    await svc.shutdown()
    assert task.cancelled()
    assert not svc._scheduler.running


def test_scheduler_declares_its_dependencies(settings):
    assert SchedulerService(settings).dependencies == {"store": "store", "builder": "builder"}


def test_disabled_scheduler_is_not_in_the_system(settings, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("scheduler must not be created")

    monkeypatch.setattr(system_module, "SchedulerService", boom)
    app = create_app(settings, enable_scheduler=False)
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert "scheduler" not in app.state.system.system_map


def test_enabled_scheduler_starts_and_stops_with_the_application(settings, monkeypatch):
    events = []

    class FakeScheduler(Component):
        def __init__(self, settings):
            super().__init__()
            self.using(["store", "builder"])

        async def start(self):
            events.append("start")

        async def shutdown(self):
            events.append("shutdown")

    monkeypatch.setattr(system_module, "SchedulerService", FakeScheduler)
    app = create_app(settings, enable_scheduler=True)
    with TestClient(app) as client:
        assert isinstance(app.state.system.get_component("scheduler"), FakeScheduler)
        assert client.get("/healthz").json() == {"ok": True}
        assert events == ["start"]
    assert events == ["start", "shutdown"]
