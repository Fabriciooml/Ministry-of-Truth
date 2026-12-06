import socket
from datetime import date
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx

from ministry_of_truth.sections.agenda import AgendaSection, events_for_day

TZ = ZoneInfo("America/Sao_Paulo")
ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:1
DTSTAMP:20261101T000000Z
DTSTART;VALUE=DATE:20261127
DTEND;VALUE=DATE:20261128
SUMMARY:Feriado X
END:VEVENT
BEGIN:VEVENT
UID:2
DTSTAMP:20261101T000000Z
DTSTART:20261127T170000Z
DTEND:20261127T180000Z
SUMMARY:Dentist
END:VEVENT
BEGIN:VEVENT
UID:3
DTSTAMP:20261101T000000Z
DTSTART:20261101T120000Z
DTEND:20261101T123000Z
RRULE:FREQ=DAILY
SUMMARY:Standup
END:VEVENT
BEGIN:VEVENT
UID:4
DTSTAMP:20261101T000000Z
DTSTART:20261201T170000Z
DTEND:20261201T180000Z
SUMMARY:Next week
END:VEVENT
END:VCALENDAR
"""


def test_events_for_day_sorted_localized_and_recurring():
    events = events_for_day(ICS, date(2026, 11, 27), TZ, "Personal", "#123456")
    assert [(e["title"], e["all_day"], e["start"], e["end"]) for e in events] == [
        ("Feriado X", True, "", ""),
        ("Standup", False, "09:00", "09:30"),
        ("Dentist", False, "14:00", "15:00"),
    ]
    assert events[2]["source"] == "Personal" and events[2]["color"] == "#123456"


def public_resolver(host, port, **kw):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("142.250.0.1", port))]


@respx.mock
async def test_fetch_merges_calendars_and_reports_failures(ctx):
    ok_url = "https://calendar.google.com/calendar/ical/a/basic.ics"
    bad_url = "https://calendar.google.com/calendar/ical/b/basic.ics"
    await ctx.store.set_json("calendar_allowed_hosts", ["calendar.google.com"])
    await ctx.store.add_calendar("Personal", "#111111", ctx.crypto.encrypt(ok_url))
    await ctx.store.add_calendar("Broken", "#222222", ctx.crypto.encrypt(bad_url))
    respx.get(ok_url).mock(return_value=httpx.Response(200, text=ICS))
    respx.get(bad_url).mock(return_value=httpx.Response(500))
    data = await AgendaSection(resolver=public_resolver).fetch(ctx)
    assert [e["title"] for e in data["events"]] == ["Feriado X", "Standup", "Dentist"]
    assert len(data["warnings"]) == 1 and "Broken" in data["warnings"][0]
    assert ok_url not in str(data) and "secret" not in str(data)


@respx.mock
async def test_all_calendars_failing_raises(ctx):
    url = "https://calendar.google.com/calendar/ical/b/basic.ics"
    await ctx.store.add_calendar("Broken", "#222222", ctx.crypto.encrypt(url))
    respx.get(url).mock(return_value=httpx.Response(500))
    with pytest.raises(RuntimeError) as err:
        await AgendaSection(resolver=public_resolver).fetch(ctx)
    assert url not in str(err.value)


async def test_calendar_off_allowlist_is_a_warning_not_a_fetch(ctx):
    await ctx.store.add_calendar(
        "Evil", "#222222", ctx.crypto.encrypt("https://evil.example/x.ics")
    )
    with pytest.raises(RuntimeError):
        await AgendaSection(resolver=public_resolver).fetch(ctx)


@respx.mock
async def test_redirect_to_internal_address_is_not_followed(ctx):
    url = "https://calendar.google.com/calendar/ical/r/basic.ics"
    ok_url = "https://calendar.google.com/calendar/ical/f/basic.ics"
    internal = "http://169.254.169.254/latest/meta-data/"
    await ctx.store.add_calendar("Redir", "#333333", ctx.crypto.encrypt(url))
    await ctx.store.add_calendar("Fine", "#111111", ctx.crypto.encrypt(ok_url))
    respx.get(url).mock(return_value=httpx.Response(302, headers={"location": internal}))
    respx.get(ok_url).mock(return_value=httpx.Response(200, text=ICS))
    target = respx.get(internal).mock(return_value=httpx.Response(200, text=ICS))
    data = await AgendaSection(resolver=public_resolver).fetch(ctx)
    assert not target.called
    assert len(data["warnings"]) == 1 and "Redir" in data["warnings"][0]
    assert url not in str(data)


def _ics(*vevents):
    return (
        "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//t//EN\n"
        + "".join(f"BEGIN:VEVENT\nDTSTAMP:20261101T000000Z\n{v}\nEND:VEVENT\n" for v in vevents)
        + "END:VCALENDAR\n"
    )


DAY = date(2026, 11, 27)


def _titles(ics):
    return [e["title"] for e in events_for_day(ics, DAY, TZ, "S", "#000")]


def test_local_day_window_not_utc():
    ics = _ics(
        "UID:a\nDTSTART:20261128T020000Z\nDTEND:20261128T030000Z\nSUMMARY:Late",
        "UID:b\nDTSTART:20261127T010000Z\nDTEND:20261127T020000Z\nSUMMARY:PrevNight",
    )
    assert _titles(ics) == ["Late"]


def test_all_day_inclusion_and_exclusion():
    ics = _ics(
        "UID:a\nDTSTART;VALUE=DATE:20261126\nDTEND;VALUE=DATE:20261127\nSUMMARY:Yesterday",
        "UID:b\nDTSTART;VALUE=DATE:20261128\nDTEND;VALUE=DATE:20261129\nSUMMARY:Tomorrow",
        "UID:c\nDTSTART;VALUE=DATE:20261125\nDTEND;VALUE=DATE:20261129\nSUMMARY:Spanning",
    )
    assert _titles(ics) == ["Spanning"]


def test_cancelled_and_exdate_skipped():
    ics = _ics(
        "UID:a\nDTSTART:20261127T170000Z\nDTEND:20261127T180000Z\nSTATUS:CANCELLED\nSUMMARY:Gone",
        "UID:b\nDTSTART:20261101T170000Z\nDTEND:20261101T180000Z\nRRULE:FREQ=DAILY\n"
        "EXDATE:20261127T170000Z\nSUMMARY:Daily",
    )
    assert _titles(ics) == []


def test_midnight_crossing_clamps():
    ics = _ics(
        "UID:a\nDTSTART:20261127T010000Z\nDTEND:20261127T120000Z\nSUMMARY:Overnight in",
        "UID:b\nDTSTART:20261127T230000Z\nDTEND:20261128T060000Z\nSUMMARY:Overnight out",
    )
    got = {e["title"]: (e["start"], e["end"]) for e in events_for_day(ics, DAY, TZ, "S", "#0")}
    assert got["Overnight in"] == ("00:00", "09:00")
    assert got["Overnight out"] == ("20:00", "24:00")


@respx.mock
async def test_utf8_title_decoded(ctx):
    url = "https://calendar.google.com/calendar/ical/u/basic.ics"
    await ctx.store.add_calendar("U", "#111111", ctx.crypto.encrypt(url))
    body = _ics("UID:a\nDTSTART;VALUE=DATE:20261127\nSUMMARY:Reunião").encode()
    respx.get(url).mock(return_value=httpx.Response(200, content=body))
    data = await AgendaSection(resolver=public_resolver).fetch(ctx)
    assert data["events"][0]["title"] == "Reunião"


@respx.mock
async def test_hanging_calendar_is_a_warning_and_others_still_show(ctx, monkeypatch):
    import asyncio

    monkeypatch.setattr("ministry_of_truth.sections.agenda.CALENDAR_TIMEOUT", 0.2)
    ok_url = "https://calendar.google.com/calendar/ical/a/basic.ics"
    hang_url = "https://calendar.google.com/calendar/ical/h/basic.ics"
    await ctx.store.add_calendar("Hang", "#222222", ctx.crypto.encrypt(hang_url))
    await ctx.store.add_calendar("Personal", "#111111", ctx.crypto.encrypt(ok_url))
    respx.get(ok_url).mock(return_value=httpx.Response(200, text=ICS))

    async def hang(request):
        await asyncio.sleep(30)
        return httpx.Response(200, text=ICS)

    respx.get(hang_url).mock(side_effect=hang)
    data = await AgendaSection(resolver=public_resolver).fetch(ctx)
    assert "Feriado X" in [e["title"] for e in data["events"]]
    assert data["warnings"] == ["Hang: TimeoutError"]


@respx.mock
async def test_ics_expansion_runs_off_the_event_loop(ctx, monkeypatch):
    import threading

    from ministry_of_truth.sections import agenda as agenda_mod

    seen = []
    real = agenda_mod.events_for_day

    def spy(*a, **kw):
        seen.append(threading.current_thread())
        return real(*a, **kw)

    monkeypatch.setattr(agenda_mod, "events_for_day", spy)
    url = "https://calendar.google.com/calendar/ical/a/basic.ics"
    await ctx.store.add_calendar("Personal", "#111111", ctx.crypto.encrypt(url))
    respx.get(url).mock(return_value=httpx.Response(200, text=ICS))
    await AgendaSection(resolver=public_resolver).fetch(ctx)
    assert seen and all(t is not threading.main_thread() for t in seen)
