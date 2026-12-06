"""Final-review fix wave: public error sanitising, weather robustness, logging, config."""

import logging
import socket
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
from cryptography.fernet import Fernet

from ministry_of_truth.config import Settings
from ministry_of_truth.crypto import Crypto
from ministry_of_truth.edition import EditionBuilder
from ministry_of_truth.render import render_edition
from ministry_of_truth.sections import agenda as agenda_mod
from ministry_of_truth.sections import news as news_mod
from ministry_of_truth.sections.agenda import AgendaSection
from ministry_of_truth.sections.base import Outcome
from ministry_of_truth.sections.news import NewsSection
from ministry_of_truth.sections.releases import ReleasesSection
from ministry_of_truth.sections.status import StatusSection
from ministry_of_truth.sections.weather import WeatherSection, parse_forecast
from ministry_of_truth.web.app import create_app

TZ = ZoneInfo("America/Sao_Paulo")
NOW = datetime(2026, 11, 27, 4, 30, tzinfo=TZ)
LAT, LON = "-19.912345", "-43.998877"


def public_resolver(host, port, **kw):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


async def _builder(settings, store, sections):
    await store.set_setting("weather_lat", LAT)
    await store.set_setting("weather_lon", LON)
    for pos, s in enumerate(sections, start=1):
        await store.set_section(s.name, pos, True)
    registry = {s.name: s for s in sections}
    builder = EditionBuilder(Crypto(settings.fernet_key), settings, registry, render_edition)
    builder.store = store
    return builder


# --- 1. public errors -------------------------------------------------------------------


@respx.mock
async def test_http_errors_do_not_leak_urls_into_published_html(settings, store):
    b = await _builder(settings, store, [StatusSection(), WeatherSection()])
    respx.get(url__regex=r".*svc\.cluster\.local.*").mock(return_value=httpx.Response(500))
    respx.get(url__regex=r".*open-meteo.*").mock(return_value=httpx.Response(500))
    html = (await b.build("manual", NOW)).read_text()
    for secret in ("svc.cluster.local", "open-meteo", "ALERTS", "node_filesystem", LAT, LON):
        assert secret not in html, secret
    assert "HTTP 500" in html  # the sanitised form does reach the page
    # ...while the admin Runs page data keeps the full text
    errors = {
        s.section: s.error for s in await store.section_statuses((await store.list_runs())[0].id)
    }
    assert "svc.cluster.local" in errors["status"]
    assert "open-meteo" in errors["weather"]


class _Raises:
    name, title, timeout = "x", "X", 1.0

    def __init__(self, exc):
        self.exc = exc

    async def fetch(self, ctx):
        raise self.exc


async def test_public_error_is_class_name_only_for_generic_exceptions(settings, store):
    b = await _builder(settings, store, [_Raises(ValueError("password=hunter2"))])
    html = (await b.build("manual", NOW)).read_text()
    assert "hunter2" not in html and "ValueError" in html


def test_outcome_public_error_defaults_to_none_and_render_falls_back():
    o = Outcome("x", "Thing", False, None, "boom: http://secret", 1)
    assert o.public_error is None
    html = render_edition([o], NOW)
    assert "secret" not in html and "boom" not in html and "unavailable" in html


@respx.mock
async def test_builder_public_error_for_timeout_and_nondict(settings, store):
    class Slow:
        name, title, timeout = "slow", "Slow", 0.05

        async def fetch(self, ctx):
            import asyncio

            await asyncio.sleep(1)

    class NonDict:
        name, title, timeout = "nd", "ND", 1.0

        async def fetch(self, ctx):
            return [1]

    b = await _builder(settings, store, [Slow(), NonDict()])
    html = (await b.build("manual", NOW)).read_text()
    assert "timed out after 0.05s" in html and "section returned a non-dict result" in html


@respx.mock
async def test_section_warnings_contain_no_urls(ctx):
    secret = "https://calendar.google.com/calendar/ical/TOPSECRET/basic.ics"
    await ctx.store.add_calendar("Cal", "#111111", ctx.crypto.encrypt(secret))
    await ctx.store.add_calendar("Cal2", "#111111", ctx.crypto.encrypt(secret + "2"))
    await ctx.store.add_feed("Dead", "https://feed.example/KEY123/rss", "tech")
    await ctx.store.add_feed("Dead2", "https://feed2.example/KEY123/rss", "tech")
    respx.get(url__regex=r".*TOPSECRET.*").mock(
        side_effect=httpx.ConnectError("cannot connect to " + secret)
    )
    respx.get(url__regex=r".*feed2?\.example.*").mock(
        side_effect=httpx.ConnectError("cannot connect to https://feed.example/KEY123/rss")
    )
    # one working service so the releases section stays ok and keeps its warnings
    respx.get(url__regex=r".*sonarr.*").mock(side_effect=httpx.ConnectError("http://sonarr/x"))
    respx.get(url__regex=r".*radarr.*calendar").mock(return_value=httpx.Response(200, json=[]))
    respx.get(url__regex=r".*radarr.*queue").mock(return_value=httpx.Response(200, json={}))
    await ctx.store.add_feed("Fine", "https://fine.example/rss", "tech")
    respx.get("https://fine.example/rss").mock(
        return_value=httpx.Response(
            200,
            content=b'<rss version="2.0"><channel><title>t</title><item><title>A</title>'
            b"<link>https://fine.example/a</link></item></channel></rss>",
        )
    )
    await ctx.store.add_calendar("Good", "#111111", ctx.crypto.encrypt(secret.replace("TOP", "OK")))
    respx.get(url__regex=r".*OKSECRET.*").mock(
        return_value=httpx.Response(200, text="BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR\n")
    )
    results = [
        await AgendaSection(resolver=public_resolver).fetch(ctx),
        await NewsSection(resolver=public_resolver).fetch(ctx),
        await ReleasesSection().fetch(ctx),
    ]
    warnings = [w for r in results for w in r["warnings"]]
    assert len(warnings) == 4
    for w in warnings:
        assert "http" not in w and "SECRET" not in w and "KEY123" not in w


# --- 3. weather -------------------------------------------------------------------------

_PAYLOAD = {
    "current": {"temperature_2m": 24.6, "weather_code": 2},
    "daily": {
        "time": ["2026-11-27"],
        "weather_code": [63],
        "temperature_2m_max": [28.4],
        "temperature_2m_min": [18.2],
        "precipitation_probability_max": [80],
        "sunrise": ["2026-11-27T05:32"],
        "sunset": ["2026-11-27T18:01"],
    },
}


def _payload(**daily):
    return {**_PAYLOAD, "daily": {**_PAYLOAD["daily"], **daily}}


def test_parse_forecast_empty_days_raises():
    with pytest.raises(RuntimeError, match="no days"):
        parse_forecast(_payload(time=[]), "x")


def test_parse_forecast_null_values_become_none():
    out = parse_forecast(
        _payload(
            precipitation_probability_max=[None],
            temperature_2m_max=[None],
            temperature_2m_min=[None],
        ),
        "x",
    )
    day = out["days"][0]
    assert day["rain"] is None and day["tmax"] is None and day["tmin"] is None


def _weather_outcome(days, label="BH"):
    return Outcome(
        "weather",
        "Weather",
        True,
        {"label": label, "current": {"temp": 25, "summary": "Clear"}, "days": days},
        None,
        1,
    )


def test_render_survives_weather_with_no_days():
    html = render_edition([_weather_outcome([])], NOW)
    assert "Ministry of</span> Truth" in html


def test_render_prints_dash_for_none_values():
    day = {
        "date": "2026-11-27",
        "label": "Today",
        "summary": "Rain",
        "tmin": None,
        "tmax": None,
        "rain": None,
        "sunrise": "05:32",
        "sunset": "18:01",
    }
    html = render_edition([_weather_outcome([day])], NOW)
    assert "None" not in html and "↑–°" in html


@respx.mock
async def test_weather_empty_daily_through_builder_still_publishes(settings, store):
    b = await _builder(settings, store, [WeatherSection()])
    respx.get(url__regex=r".*open-meteo.*").mock(
        return_value=httpx.Response(200, json=_payload(time=[]))
    )
    html = (await b.build("manual", NOW)).read_text()
    assert "Ministry of</span> Truth" in html and "RuntimeError" in html


@respx.mock
async def test_weather_null_values_through_builder_still_publishes(settings, store):
    b = await _builder(settings, store, [WeatherSection()])
    respx.get(url__regex=r".*open-meteo.*").mock(
        return_value=httpx.Response(
            200, json=_payload(precipitation_probability_max=[None], temperature_2m_max=[None])
        )
    )
    html = (await b.build("manual", NOW)).read_text()
    assert "Sun rises" in html and "None" not in html


# --- 4. logging -------------------------------------------------------------------------


def test_create_app_keeps_httpx_loggers_quiet(tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        fernet_key=Fernet.generate_key().decode(),
        session_secret="s" * 32,
        database_url="postgresql+asyncpg://u:p@127.0.0.1:1/x",
    )
    logging.getLogger("httpx").setLevel(logging.NOTSET)
    create_app(settings, enable_scheduler=False)
    assert logging.getLogger("httpx").level >= logging.WARNING
    assert logging.getLogger("httpcore").level >= logging.WARNING


def test_create_app_configures_logging_only_without_handlers(tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        fernet_key=Fernet.generate_key().decode(),
        session_secret="s" * 32,
        database_url="postgresql+asyncpg://u:p@127.0.0.1:1/x",
    )
    root = logging.getLogger()
    saved, level = root.handlers[:], root.level
    try:
        root.handlers = []
        create_app(settings, enable_scheduler=False)
        assert root.handlers and root.level == logging.INFO
        assert "%(asctime)s" in root.handlers[0].formatter._fmt
        assert logging.getLogger("httpx").level >= logging.WARNING
        added = root.handlers[:]
        create_app(settings, enable_scheduler=False)
        assert root.handlers == added  # not configured twice
    finally:
        root.handlers, root.level = saved, level


# --- 5a. config -------------------------------------------------------------------------


def _env(**over):
    base = {
        "FERNET_KEY": Fernet.generate_key().decode(),
        "SESSION_SECRET": "s" * 32,
        "DATABASE_URL": "postgresql://u:p@h/db",
    }
    return {**base, **over}


def test_from_env_accepts_valid_secrets():
    assert Settings.from_env(_env()).session_secret == "s" * 32


def test_from_env_rejects_short_session_secret_without_echoing_it():
    with pytest.raises(ValueError, match="SESSION_SECRET") as err:
        Settings.from_env(_env(SESSION_SECRET="short-secret"))
    assert "short-secret" not in str(err.value)


def test_from_env_rejects_bad_fernet_key_without_echoing_it():
    with pytest.raises(ValueError, match="FERNET_KEY") as err:
        Settings.from_env(_env(FERNET_KEY="not-a-key-xyz"))
    assert "not-a-key-xyz" not in str(err.value)


def test_news_and_agenda_feed_timeout_constants_exist():
    assert news_mod.FEED_TIMEOUT == 15 and agenda_mod.CALENDAR_TIMEOUT == 15
