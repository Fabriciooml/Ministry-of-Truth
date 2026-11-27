import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from ministry_of_truth.config import Settings
from ministry_of_truth.scheduler import SchedulerService
from ministry_of_truth.store import Store
from ministry_of_truth.web import app as app_module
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
def parts(tmp_path):
    settings = Settings(
        data_dir=tmp_path, fernet_key=Fernet.generate_key().decode(), session_secret="s"
    )
    store = Store(settings.db_path)
    store.set_setting("generate_hour", "4")
    store.set_setting("generate_minute", "30")
    return settings, store


def hm(job):
    f = {field.name: str(field) for field in job.trigger.fields}
    return f["hour"], f["minute"]


async def test_catch_up_builds_when_missing_and_past_schedule(parts):
    settings, store = parts
    builder = FakeBuilder()
    svc = SchedulerService(store, builder, settings)
    assert await svc.catch_up(datetime(2026, 11, 27, 7, 0, tzinfo=TZ)) is True
    assert builder.calls == ["catchup"]


async def test_catch_up_skips_before_schedule_or_when_present(parts):
    settings, store = parts
    early = FakeBuilder()
    assert (
        await SchedulerService(store, early, settings).catch_up(
            datetime(2026, 11, 27, 3, 0, tzinfo=TZ)
        )
        is False
    )
    assert early.calls == []
    present = FakeBuilder(exists=True)
    assert (
        await SchedulerService(store, present, settings).catch_up(
            datetime(2026, 11, 27, 7, 0, tzinfo=TZ)
        )
        is False
    )
    assert present.calls == []


async def test_catch_up_boundaries(parts):
    settings, store = parts
    at = FakeBuilder()
    assert (
        await SchedulerService(store, at, settings).catch_up(
            datetime(2026, 11, 27, 4, 30, tzinfo=TZ)
        )
        is True
    )
    before = FakeBuilder()
    assert (
        await SchedulerService(store, before, settings).catch_up(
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
        await SchedulerService(store, b, settings).catch_up(datetime(2026, 11, 27, 7, 0, tzinfo=TZ))
        is True
    )
    assert b.calls == ["catchup"]


async def test_catch_up_never_raises(parts, caplog):
    settings, store = parts
    svc = SchedulerService(store, FakeBuilder(fail=True), settings)
    with caplog.at_level(logging.ERROR):
        assert await svc.catch_up(datetime(2026, 11, 27, 7, 0, tzinfo=TZ)) is False
    assert "catch" in caplog.text.lower()


async def test_run_logs_and_swallows_build_errors(parts, caplog):
    settings, store = parts
    svc = SchedulerService(store, FakeBuilder(fail=True), settings)
    with caplog.at_level(logging.ERROR):
        await svc._run()
    assert "scheduled" in caplog.text.lower()


async def test_start_registers_daily_job_and_reschedule_updates_it(parts):
    settings, store = parts
    svc = SchedulerService(store, FakeBuilder(), settings)
    svc.start()
    try:
        job = svc._scheduler.get_job("daily")
        assert hm(job) == ("4", "30")
        assert str(job.trigger.timezone) == "America/Sao_Paulo"
        assert job.coalesce is True
        assert job.max_instances == 1
        assert job.misfire_grace_time == 3600
        store.set_setting("generate_hour", "5")
        store.set_setting("generate_minute", "0")
        svc.reschedule()
        assert hm(svc._scheduler.get_job("daily")) == ("5", "0")
    finally:
        svc.shutdown()


@pytest.mark.parametrize(
    ("hour", "minute"),
    [("abc", "30"), ("4", "xyz"), ("25", "0"), ("4", "60"), ("-1", "5"), ("", "")],
)
async def test_invalid_settings_fall_back(parts, caplog, hour, minute):
    settings, store = parts
    store.set_setting("generate_hour", hour)
    store.set_setting("generate_minute", minute)
    svc = SchedulerService(store, FakeBuilder(), settings)
    with caplog.at_level(logging.WARNING):
        svc.start()
    try:
        assert hm(svc._scheduler.get_job("daily")) == ("4", "30")
        assert "invalid" in caplog.text.lower()
    finally:
        svc.shutdown()


async def test_reschedule_adds_job_when_missing(parts):
    settings, store = parts
    svc = SchedulerService(store, FakeBuilder(), settings)
    svc.start()
    try:
        svc._scheduler.remove_job("daily")
        svc.reschedule()
        assert hm(svc._scheduler.get_job("daily")) == ("4", "30")
    finally:
        svc.shutdown()


def test_shutdown_without_start_is_safe(parts):
    settings, store = parts
    SchedulerService(store, FakeBuilder(), settings).shutdown()


async def test_shutdown_during_running_build_does_not_hang(parts):
    settings, store = parts
    started = asyncio.Event()

    class Slow(FakeBuilder):
        async def build(self, trigger, now=None):
            started.set()
            await asyncio.sleep(3600)

    svc = SchedulerService(store, Slow(), settings)
    svc.start()
    task = asyncio.create_task(svc._run())
    await asyncio.wait_for(started.wait(), 1)
    svc.shutdown()
    task.cancel()


def _settings(tmp_path):
    return Settings(
        data_dir=tmp_path, fernet_key=Fernet.generate_key().decode(), session_secret="s"
    )


def test_disabled_scheduler_starts_nothing(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("scheduler must not be created")

    monkeypatch.setattr(app_module, "SchedulerService", boom)
    app = create_app(_settings(tmp_path), enable_scheduler=False)
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert app.state.scheduler is None
        assert getattr(app.state, "catch_up_task", None) is None


def test_enabled_scheduler_starts_and_stops_with_pending_catch_up(tmp_path, monkeypatch):
    events = []
    release = {}

    class FakeScheduler:
        def __init__(self, store, builder, settings):
            events.append("init")

        def start(self):
            events.append("start")

        def shutdown(self):
            events.append("shutdown")

        async def catch_up(self):
            events.append("catch_up")
            release["ev"] = asyncio.Event()
            await release["ev"].wait()
            events.append("catch_up_finished")  # must never happen: cancelled at shutdown

    monkeypatch.setattr(app_module, "SchedulerService", FakeScheduler)
    app = create_app(_settings(tmp_path), enable_scheduler=True)
    with TestClient(app) as client:
        assert isinstance(app.state.scheduler, FakeScheduler)
        assert client.get("/healthz").json() == {"ok": True}
        assert app.state.catch_up_task is not None
        assert not app.state.catch_up_task.done()
        assert events[:2] == ["init", "start"]
        task = app.state.catch_up_task
    assert events[-1] == "shutdown"
    assert "catch_up_finished" not in events
    assert task.cancelled() or task.done()
