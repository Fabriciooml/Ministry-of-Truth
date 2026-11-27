from datetime import date
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx

from ministry_of_truth.sections import REGISTRY
from ministry_of_truth.sections.releases import ReleasesSection, parse_radarr, parse_sonarr

TZ = ZoneInfo("America/Sao_Paulo")
TODAY, TOMORROW = date(2026, 11, 27), date(2026, 11, 28)
DAYS = {TODAY: "Today", TOMORROW: "Tomorrow"}

SONARR_CAL = [
    {
        "id": 10,
        "seasonNumber": 2,
        "episodeNumber": 5,
        "title": "The Thing",
        "airDateUtc": "2026-11-28T00:00:00Z",
        "series": {"title": "Show A"},
    },  # 21:00 local on 27th
    {
        "id": 11,
        "seasonNumber": 1,
        "episodeNumber": 1,
        "title": "Later",
        "airDateUtc": "2026-11-29T12:00:00Z",
        "series": {"title": "Show B"},
    },  # outside window
]
SONARR_QUEUE = [{"episodeId": 10, "estimatedCompletionTime": "2026-11-28T12:12:00Z"}]
RADARR_CAL = [
    {
        "id": 20,
        "title": "Movie D",
        "digitalRelease": "2026-11-28T00:00:00Z",
        "inCinemas": "2026-11-27T00:00:00Z",
    },
    {"id": 21, "title": "Movie P", "physicalRelease": "2026-11-27T00:00:00Z"},
    {"id": 22, "title": "Cinema only", "inCinemas": "2026-11-27T00:00:00Z"},
]
RADARR_QUEUE = [{"movieId": 21, "estimatedCompletionTime": "2026-11-27T20:00:00Z"}]


def _ep(ep_id, air, title="Show"):
    return {
        "id": ep_id,
        "seasonNumber": 1,
        "episodeNumber": ep_id,
        "title": "E",
        "airDateUtc": air,
        "series": {"title": title},
    }


def test_parse_sonarr_localizes_air_time_and_attaches_queue_eta():
    out = parse_sonarr(SONARR_CAL, SONARR_QUEUE, DAYS, TZ)
    assert out == {
        TODAY: [
            {
                "kind": "tv",
                "title": "Show A",
                "detail": "S02E05 · The Thing",
                "when": "21:00",
                "eta": "28/11 09:12",
            }
        ]
    }


def test_parse_sonarr_local_day_boundaries():
    cal = [
        _ep(1, "2026-11-27T02:59:00Z", "Prev"),  # 23:59 on the 26th local: out
        _ep(2, "2026-11-27T03:00:00Z", "StartToday"),  # 00:00 on the 27th: today
        _ep(3, "2026-11-28T01:30:00Z", "Evening"),  # 22:30 on the 27th: today
        _ep(4, "2026-11-28T03:30:00Z", "Night"),  # 00:30 on the 28th: tomorrow
        _ep(5, "2026-11-29T02:30:00Z", "LateTomorrow"),  # 23:30 on the 28th: tomorrow
        _ep(6, "2026-11-29T03:00:00Z", "Next"),  # 00:00 on the 29th: out
    ]
    out = parse_sonarr(cal, [], DAYS, TZ)
    assert [(i["title"], i["when"]) for i in out[TODAY]] == [
        ("StartToday", "00:00"),
        ("Evening", "22:30"),
    ]
    assert [(i["title"], i["when"]) for i in out[TOMORROW]] == [
        ("Night", "00:30"),
        ("LateTomorrow", "23:30"),
    ]


def test_parse_radarr_uses_calendar_dates_and_skips_cinema():
    out = parse_radarr(RADARR_CAL, RADARR_QUEUE, DAYS, TZ)
    assert out[TOMORROW] == [
        {"kind": "movie", "title": "Movie D", "detail": "Digital release", "when": "", "eta": None}
    ]
    assert out[TODAY] == [
        {
            "kind": "movie",
            "title": "Movie P",
            "detail": "Physical release",
            "when": "",
            "eta": "17:00",
        }
    ]


def test_parse_radarr_dates_not_shifted_by_timezone():
    # Midnight UTC would be 21:00 on the previous local day if (wrongly) converted.
    cal = [{"id": 1, "title": "M", "digitalRelease": "2026-11-28T00:00:00Z"}]
    assert list(parse_radarr(cal, [], DAYS, TZ)) == [TOMORROW]


@respx.mock
async def test_fetch_combines_and_tolerates_one_failing_service(ctx):
    respx.get("http://sonarr.arr.svc.cluster.local:8989/api/v3/calendar").mock(
        return_value=httpx.Response(200, json=SONARR_CAL)
    )
    respx.get("http://sonarr.arr.svc.cluster.local:8989/api/v3/queue").mock(
        return_value=httpx.Response(200, json={"records": SONARR_QUEUE})
    )
    respx.get("http://radarr.arr.svc.cluster.local:7878/api/v3/calendar").mock(
        return_value=httpx.Response(500)
    )
    respx.get("http://radarr.arr.svc.cluster.local:7878/api/v3/queue").mock(
        return_value=httpx.Response(200, json={"records": []})
    )
    data = await ReleasesSection().fetch(ctx)
    assert [d["label"] for d in data["days"]] == ["Today", "Tomorrow"]
    assert data["days"][0]["items"][0]["title"] == "Show A"
    assert data["days"][0]["items"][0]["eta"] == "28/11 09:12"
    assert len(data["warnings"]) == 1 and "Radarr" in data["warnings"][0]
    sonarr_calls = [c.request for c in respx.calls if "sonarr" in c.request.url.host]
    assert sonarr_calls and all(r.headers["x-api-key"] == "sk" for r in sonarr_calls)
    radarr_calls = [c.request for c in respx.calls if "radarr" in c.request.url.host]
    assert radarr_calls and all(r.headers["x-api-key"] == "rk" for r in radarr_calls)
    # the key is only ever sent as a header
    assert all("sk" not in str(c.request.url.params.values()) for c in respx.calls)
    assert "sk" not in str(data["warnings"])


@respx.mock
async def test_calendar_window_covers_late_local_tomorrow(ctx):
    # Local tomorrow (28th) ends at 2026-11-29T03:00Z; Sonarr's `end` may be an exclusive
    # UTC-midnight bound, so it must be at least the 30th to include 02:30Z on the 29th.
    late = _ep(7, "2026-11-29T02:30:00Z", "LateShow")
    sonarr_cal = respx.get("http://sonarr.arr.svc.cluster.local:8989/api/v3/calendar").mock(
        return_value=httpx.Response(200, json=[late])
    )
    respx.get("http://sonarr.arr.svc.cluster.local:8989/api/v3/queue").mock(
        return_value=httpx.Response(200, json={"records": []})
    )
    respx.get("http://radarr.arr.svc.cluster.local:7878/api/v3/calendar").mock(
        return_value=httpx.Response(200, json=[])
    )
    respx.get("http://radarr.arr.svc.cluster.local:7878/api/v3/queue").mock(
        return_value=httpx.Response(200, json={"records": []})
    )
    data = await ReleasesSection().fetch(ctx)
    assert data["days"][1]["items"][0]["title"] == "LateShow"
    params = sonarr_cal.calls[0].request.url.params
    assert params["start"] == "2026-11-26"
    assert params["end"] >= "2026-11-30"


@respx.mock
async def test_failing_queue_only_drops_eta(ctx):
    respx.get("http://sonarr.arr.svc.cluster.local:8989/api/v3/calendar").mock(
        return_value=httpx.Response(200, json=SONARR_CAL)
    )
    respx.get("http://sonarr.arr.svc.cluster.local:8989/api/v3/queue").mock(
        return_value=httpx.Response(500)
    )
    respx.get("http://radarr.arr.svc.cluster.local:7878/api/v3/calendar").mock(
        return_value=httpx.Response(200, json=[])
    )
    respx.get("http://radarr.arr.svc.cluster.local:7878/api/v3/queue").mock(
        side_effect=httpx.ConnectError("boom")
    )
    data = await ReleasesSection().fetch(ctx)
    assert data["warnings"] == []
    assert data["days"][0]["items"][0]["eta"] is None


@respx.mock
async def test_both_services_failing_raises(ctx):
    respx.get(url__regex=r".*/api/v3/.*").mock(return_value=httpx.Response(500))
    with pytest.raises(RuntimeError):
        await ReleasesSection().fetch(ctx)


def test_registered():
    assert isinstance(REGISTRY["releases"], ReleasesSection)


def test_parse_sonarr_skips_malformed_records_keeps_good_ones():
    good = _ep(1, "2026-11-28T00:00:00Z", "Good")
    null_series = {**_ep(2, "2026-11-28T00:30:00Z"), "series": None}
    bad_air = _ep(3, "not-a-date", "BadAir")
    no_title = {k: v for k, v in _ep(4, "2026-11-28T01:00:00Z", "NoTitle").items() if k != "title"}
    no_numbers = {
        k: v
        for k, v in _ep(5, "2026-11-28T01:10:00Z", "NoNum").items()
        if k not in ("seasonNumber", "episodeNumber")
    }
    no_id = {k: v for k, v in _ep(6, "2026-11-28T01:20:00Z", "NoId").items() if k != "id"}
    junk = [None, "x", 5]
    out = parse_sonarr(
        [bad_air, no_id, *junk, null_series, good, no_title, no_numbers], [], DAYS, TZ
    )
    titles = [i["title"] for i in out[TODAY]]
    assert titles == ["Good", "Unknown series", "NoTitle", "NoNum"]
    assert "NoId" not in titles and "BadAir" not in titles


def test_parse_radarr_skips_malformed_records_keeps_good_ones():
    cal = [
        {"id": 1, "digitalRelease": "2026-11-28T00:00:00Z"},  # no title
        {"id": 2, "title": "Bad", "digitalRelease": "garbage"},
        None,
        {"id": 3, "title": "Good", "digitalRelease": "2026-11-28T00:00:00Z"},
    ]
    out = parse_radarr(cal, [], DAYS, TZ)
    assert [i["title"] for i in out[TOMORROW]] == ["Good"]


def test_parse_radarr_same_day_digital_and_physical_is_one_item():
    cal = [
        {
            "id": 1,
            "title": "Both",
            "digitalRelease": "2026-11-28T00:00:00Z",
            "physicalRelease": "2026-11-28T00:00:00Z",
        },
        {
            "id": 2,
            "title": "Split",
            "digitalRelease": "2026-11-27T00:00:00Z",
            "physicalRelease": "2026-11-28T00:00:00Z",
        },
    ]
    out = parse_radarr(cal, [], DAYS, TZ)
    assert [(i["title"], i["detail"]) for i in out[TOMORROW]] == [
        ("Both", "Digital + Physical release"),
        ("Split", "Physical release"),
    ]
    assert [(i["title"], i["detail"]) for i in out[TODAY]] == [("Split", "Digital release")]


def test_eta_malformed_timestamp_only_drops_that_item():
    cal = [_ep(10, "2026-11-28T00:00:00Z", "A"), _ep(11, "2026-11-28T00:05:00Z", "B")]
    queue = [
        {"episodeId": 10, "estimatedCompletionTime": "garbage"},
        {"episodeId": 11, "estimatedCompletionTime": "2026-11-28T12:12:00Z"},
    ]
    out = parse_sonarr(cal, queue, DAYS, TZ)
    assert [(i["title"], i["eta"]) for i in out[TODAY]] == [("A", None), ("B", "28/11 09:12")]


def _mock_all(queue_response):
    respx.get("http://sonarr.arr.svc.cluster.local:8989/api/v3/calendar").mock(
        return_value=httpx.Response(200, json=SONARR_CAL)
    )
    respx.get("http://sonarr.arr.svc.cluster.local:8989/api/v3/queue").mock(
        return_value=queue_response
    )
    respx.get("http://radarr.arr.svc.cluster.local:7878/api/v3/calendar").mock(
        return_value=httpx.Response(200, json=[])
    )
    respx.get("http://radarr.arr.svc.cluster.local:7878/api/v3/queue").mock(
        return_value=queue_response
    )


@respx.mock
@pytest.mark.parametrize(
    "resp",
    [
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json=[{"episodeId": 10}]),
        httpx.Response(200, json={"nope": 1}),
        httpx.Response(200, json={"records": None}),
    ],
)
async def test_bad_queue_body_only_drops_eta(ctx, resp):
    _mock_all(resp)
    data = await ReleasesSection().fetch(ctx)
    assert data["warnings"] == []
    assert data["days"][0]["items"][0]["title"] == "Show A"
    assert data["days"][0]["items"][0]["eta"] is None


@respx.mock
async def test_calendar_failure_warning_is_fixed_text(ctx):
    respx.get("http://sonarr.arr.svc.cluster.local:8989/api/v3/calendar").mock(
        return_value=httpx.Response(200, json=SONARR_CAL)
    )
    respx.get("http://sonarr.arr.svc.cluster.local:8989/api/v3/queue").mock(
        return_value=httpx.Response(200, json={"records": []})
    )
    respx.get("http://radarr.arr.svc.cluster.local:7878/api/v3/calendar").mock(
        return_value=httpx.Response(500)
    )
    respx.get("http://radarr.arr.svc.cluster.local:7878/api/v3/queue").mock(
        return_value=httpx.Response(200, json={"records": []})
    )
    data = await ReleasesSection().fetch(ctx)
    assert data["warnings"] == ["Radarr: calendar unavailable"]


def test_eta_today_is_bare_time_other_day_has_date():
    out = parse_radarr(RADARR_CAL, RADARR_QUEUE, DAYS, TZ)
    assert out[TODAY][0]["eta"] == "17:00"  # 27/11 local: today
    tomorrow = parse_sonarr(SONARR_CAL, SONARR_QUEUE, DAYS, TZ)
    assert tomorrow[TODAY][0]["eta"] == "28/11 09:12"


def _all_mocks(sonarr, radarr):
    for host, port, status in (("sonarr", 8989, sonarr), ("radarr", 7878, radarr)):
        base = f"http://{host}.arr.svc.cluster.local:{port}/api/v3"
        respx.get(f"{base}/calendar").mock(return_value=status)
        respx.get(f"{base}/queue").mock(return_value=httpx.Response(200, json={"records": []}))


@respx.mock
async def test_unconfigured_service_is_skipped_silently(ctx):
    from dataclasses import replace

    ctx.settings = replace(ctx.settings, radarr_key="")
    _all_mocks(httpx.Response(200, json=SONARR_CAL), httpx.Response(500))
    data = await ReleasesSection().fetch(ctx)
    assert data["warnings"] == []
    assert not [c for c in respx.calls if "radarr" in c.request.url.host]


@respx.mock
async def test_configured_service_failing_alone_fails_the_section(ctx):
    from dataclasses import replace

    ctx.settings = replace(ctx.settings, radarr_key="")
    _all_mocks(httpx.Response(500), httpx.Response(200, json=[]))
    with pytest.raises(RuntimeError):
        await ReleasesSection().fetch(ctx)


@respx.mock
async def test_no_configured_service_raises(ctx):
    from dataclasses import replace

    ctx.settings = replace(ctx.settings, radarr_key="", sonarr_key="")
    with pytest.raises(RuntimeError, match="no Sonarr/Radarr key configured"):
        await ReleasesSection().fetch(ctx)
    assert not respx.calls


@respx.mock
async def test_redirect_is_not_followed_and_counts_as_failure(ctx):
    target = respx.get("http://evil.example/api/v3/calendar").mock(
        return_value=httpx.Response(200, json=[])
    )
    _all_mocks(
        httpx.Response(302, headers={"location": "http://evil.example/api/v3/calendar"}),
        httpx.Response(200, json=[]),
    )
    data = await ReleasesSection().fetch(ctx)
    assert not target.called
    assert data["warnings"] == ["Sonarr: calendar unavailable"]
