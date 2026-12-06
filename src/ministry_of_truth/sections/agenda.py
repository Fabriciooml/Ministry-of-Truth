from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
import icalendar
import recurring_ical_events

from ..security import assert_public_url
from .base import Context

CALENDAR_TIMEOUT = 15.0  # per calendar


def _local(value: datetime, tz: ZoneInfo) -> datetime:
    return value.replace(tzinfo=tz) if value.tzinfo is None else value.astimezone(tz)


def events_for_day(
    ics_text: str | bytes, day: date, tz: ZoneInfo, source: str, color: str
) -> list[dict]:
    calendar = icalendar.Calendar.from_ical(ics_text)
    events = []
    window_start = datetime.combine(day, time.min, tzinfo=tz)
    window_end = window_start + timedelta(days=1)
    for event in recurring_ical_events.of(calendar).between(window_start, window_end):
        if str(event.get("STATUS", "")).upper() == "CANCELLED":
            continue
        start = event.decoded("DTSTART")
        end = event.decoded("DTEND") if "DTEND" in event else None
        all_day = not isinstance(start, datetime)
        start_text = end_text = ""
        if not all_day:
            local_start = _local(start, tz)
            start_text = "00:00" if local_start.date() < day else local_start.strftime("%H:%M")
            if isinstance(end, datetime):
                local_end = _local(end, tz)
                end_text = "24:00" if local_end.date() > day else local_end.strftime("%H:%M")
        events.append(
            {
                "title": str(event.get("SUMMARY", "(no title)")),
                "all_day": all_day,
                "start": start_text,
                "end": end_text,
                "source": source,
                "color": color,
            }
        )
    events.sort(key=lambda e: (not e["all_day"], e["start"], e["title"]))
    return events


class AgendaSection:
    name = "agenda"
    title = "Agenda"
    timeout = 30.0

    def __init__(self, resolver=None) -> None:
        self._resolver = resolver

    async def fetch(self, ctx: Context) -> dict:
        calendars = await ctx.store.list_calendars(enabled_only=True)
        allowed = tuple(await ctx.store.get_json("calendar_allowed_hosts", ["calendar.google.com"]))
        tz = ctx.now.tzinfo
        events: list[dict] = []
        warnings: list[str] = []

        async def one(cal) -> list[dict]:
            url = ctx.crypto.decrypt(cal.url_enc)
            await asyncio.to_thread(
                assert_public_url, url, allowed_hosts=allowed, resolver=self._resolver
            )
            # Never follow redirects: the target would bypass assert_public_url.
            response = await ctx.http.get(url, follow_redirects=False)
            if not response.is_success:
                raise httpx.HTTPStatusError(
                    "unexpected status", request=response.request, response=response
                )
            return await asyncio.to_thread(
                events_for_day, response.content, ctx.now.date(), tz, cal.name, cal.color
            )

        results = await asyncio.gather(
            *(asyncio.wait_for(one(cal), CALENDAR_TIMEOUT) for cal in calendars),
            return_exceptions=True,
        )
        for cal, result in zip(calendars, results, strict=True):
            if isinstance(result, Exception):
                # Only name + exception class: the URL is a secret.
                warnings.append(f"{cal.name}: {type(result).__name__}")
            elif isinstance(result, BaseException):
                raise result  # cancellation must propagate
            else:
                events += result
        if calendars and len(warnings) == len(calendars):
            raise RuntimeError("all calendars failed: " + "; ".join(warnings))
        events.sort(key=lambda e: (not e["all_day"], e["start"], e["title"]))
        return {"events": events, "warnings": warnings}
