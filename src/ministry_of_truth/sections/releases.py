from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .base import Context


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


_SKIP = (KeyError, TypeError, ValueError, AttributeError)


class _Unavailable(RuntimeError):
    pass


def _eta(queue: list[dict], key: str, item_id: int, tz: ZoneInfo, today: date) -> str | None:
    for record in queue:
        try:
            if record.get(key) == item_id and record.get("estimatedCompletionTime"):
                eta = _utc(record["estimatedCompletionTime"]).astimezone(tz)
                return eta.strftime("%H:%M" if eta.date() == today else "%d/%m %H:%M")
        except _SKIP:
            continue
    return None


def _queue_records(response: object) -> list[dict]:
    """Queue is best-effort: anything unexpected yields no records (so no ETAs)."""
    if isinstance(response, BaseException) or response.status_code != 200:
        return []
    try:
        records = response.json()["records"]
    except (ValueError, TypeError, AttributeError, KeyError):
        return []
    return records if isinstance(records, list) else []


def parse_sonarr(
    calendar: list[dict], queue: list[dict], days: dict[date, str], tz: ZoneInfo
) -> dict[date, list[dict]]:
    out: dict[date, list[dict]] = {}
    for ep in calendar:
        try:
            air = _utc(ep["airDateUtc"]).astimezone(tz)  # instant -> local day
            if air.date() not in days:
                continue
            ep_id = ep["id"]
            if ep_id is None:
                continue
            season = int(ep.get("seasonNumber") or 0)
            number = int(ep.get("episodeNumber") or 0)
            title = ep.get("title") or ""
            code = f"S{season:02d}E{number:02d}"
            item = {
                "kind": "tv",
                "title": (ep.get("series") or {}).get("title") or "Unknown series",
                "detail": f"{code} · {title}" if title else code,
                "when": air.strftime("%H:%M"),
                "eta": _eta(queue, "episodeId", ep_id, tz, min(days)),
            }
        except _SKIP:
            continue
        out.setdefault(air.date(), []).append(item)
    for items in out.values():
        items.sort(key=lambda i: (i["when"], i["title"]))
    return out


def parse_radarr(
    calendar: list[dict], queue: list[dict], days: dict[date, str], tz: ZoneInfo
) -> dict[date, list[dict]]:
    out: dict[date, list[dict]] = {}
    for movie in calendar:
        try:
            title = movie["title"]
            if not title:
                continue
            # Release values are calendar dates, not instants: no timezone shift.
            by_day: dict[date, list[str]] = {}
            for field, label in (("digitalRelease", "Digital"), ("physicalRelease", "Physical")):
                if movie.get(field):
                    by_day.setdefault(_utc(movie[field]).date(), []).append(label)
            eta = _eta(queue, "movieId", movie["id"], tz, min(days))
            items = [
                (
                    day,
                    {
                        "kind": "movie",
                        "title": title,
                        "detail": " + ".join(labels) + " release",
                        "when": "",
                        "eta": eta,
                    },
                )
                for day, labels in by_day.items()
                if day in days
            ]
        except _SKIP:
            continue
        for day, item in items:
            out.setdefault(day, []).append(item)
    for items in out.values():
        items.sort(key=lambda i: i["title"])
    return out


class ReleasesSection:
    name = "releases"
    title = "Releases"
    timeout = 30.0

    async def fetch(self, ctx: Context) -> dict:
        today = ctx.now.date()
        days = {today: "Today", today + timedelta(days=1): "Tomorrow"}
        tz = ctx.now.tzinfo
        # Local days map to UTC instants up to 3h later (America/Sao_Paulo is UTC-3), so
        # tomorrow's last hours (e.g. 23:30 local = 02:30Z on today+2) fall on UTC date
        # today+2. Sonarr may treat `end` as an exclusive UTC-midnight bound, hence
        # today+3. The parsers filter precisely by local day, so over-fetching is safe.
        params = {
            "start": (today - timedelta(days=1)).isoformat(),
            "end": (today + timedelta(days=3)).isoformat(),
            "unmonitored": "false",
        }
        configured = [
            (
                "Sonarr",
                ctx.settings.sonarr_url,
                ctx.settings.sonarr_key,
                parse_sonarr,
                {**params, "includeSeries": "true"},
            ),
            ("Radarr", ctx.settings.radarr_url, ctx.settings.radarr_key, parse_radarr, params),
        ]
        services = [s for s in configured if s[2]]  # a service without a key is "not configured"
        if not services:
            raise RuntimeError("no Sonarr/Radarr key configured")

        async def call(name, url, key, parser, query):
            headers = {"X-Api-Key": key}
            cal, queue = await asyncio.gather(
                ctx.http.get(
                    f"{url}/api/v3/calendar", params=query, headers=headers, follow_redirects=False
                ),
                ctx.http.get(
                    f"{url}/api/v3/queue",
                    params={"pageSize": 200},
                    headers=headers,
                    follow_redirects=False,
                ),
                return_exceptions=True,
            )
            if isinstance(cal, BaseException) or cal.status_code != 200:
                raise _Unavailable(f"{name}: calendar unavailable")
            try:
                calendar = cal.json()
                if not isinstance(calendar, list):
                    raise TypeError
            except (ValueError, TypeError):
                raise _Unavailable(f"{name}: calendar unavailable") from None
            records = _queue_records(queue)
            return parser(calendar, records, days, tz)

        results = await asyncio.gather(*(call(*s) for s in services), return_exceptions=True)
        warnings = [
            str(r) if isinstance(r, _Unavailable) else f"{s[0]}: {type(r).__name__}"
            for s, r in zip(services, results, strict=True)
            if isinstance(r, BaseException)
        ]
        if len(warnings) == len(services):
            raise RuntimeError("; ".join(warnings))
        merged: dict[date, list[dict]] = {}
        for r in results:
            if not isinstance(r, BaseException):
                for day, items in r.items():
                    merged.setdefault(day, []).extend(items)
        return {
            "days": [
                {
                    "label": label,
                    "date": day.isoformat(),
                    "items": sorted(
                        merged.get(day, []), key=lambda i: (i["when"] == "", i["when"])
                    ),
                }
                for day, label in days.items()
            ],
            "warnings": warnings,
        }
