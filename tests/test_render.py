import re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import ministry_of_truth
from ministry_of_truth.render import render_edition
from ministry_of_truth.sections.base import Outcome
from ministry_of_truth.slogans import SLOGANS, slogan_for

NOW = datetime(2026, 11, 27, 4, 30, tzinfo=ZoneInfo("America/Sao_Paulo"))


def ok(name, title, data):
    return Outcome(name, title, True, data, None, 5)


def item(title, link, source, summary="", lang="en", when="Nov 27, 06:00"):
    return {
        "title": title,
        "link": link,
        "summary": summary,
        "source": source,
        "lang": lang,
        "when": when,
    }


def full_outcomes():
    return [
        ok(
            "weather",
            "Weather",
            {
                "label": "Belo Horizonte",
                "current": {"temp": 25, "summary": "Partly cloudy"},
                "days": [
                    {
                        "date": "2026-11-27",
                        "label": "Today",
                        "summary": "Rain",
                        "tmin": 18,
                        "tmax": 28,
                        "rain": 80,
                        "sunrise": "05:32",
                        "sunset": "18:01",
                    },
                    {
                        "date": "2026-11-28",
                        "label": "Sat",
                        "summary": "Clear",
                        "tmin": 17,
                        "tmax": 30,
                        "rain": 5,
                        "sunrise": "05:32",
                        "sunset": "18:02",
                    },
                ],
                "warnings": [],
            },
        ),
        ok(
            "agenda",
            "Agenda",
            {
                "events": [
                    {
                        "title": "Black Friday",
                        "all_day": True,
                        "start": "",
                        "end": "",
                        "source": "Feriados",
                        "color": "#0d9488",
                    },
                    {
                        "title": "<script>x</script>",
                        "all_day": False,
                        "start": "14:00",
                        "end": "15:00",
                        "source": "Personal",
                        "color": "#123456",
                    },
                ],
                "warnings": [],
            },
        ),
        ok(
            "releases",
            "Releases",
            {
                "days": [
                    {
                        "label": "Today",
                        "date": "2026-11-27",
                        "items": [
                            {
                                "kind": "tv",
                                "title": "Show A",
                                "detail": "S02E05 · The Thing",
                                "when": "21:00",
                                "eta": "09:12",
                            }
                        ],
                    }
                ],
                "warnings": [],
            },
        ),
        ok(
            "status",
            "Homelab",
            {
                "ok": False,
                "verdict": "1 alert firing",
                "alerts": [{"name": "ZpoolUsageHigh", "severity": "warning"}],
                "disk_pct": 41.2,
                "stale": [],
            },
        ),
        ok(
            "news",
            "News",
            {
                "groups": [
                    {
                        "key": "local_national",
                        "title": "Local & National",
                        "items": [
                            item(
                                "Lead headline",
                                "https://x.example/lead",
                                "Estado de Minas",
                                "Lead summary text that is long enough.",
                                "pt",
                            ),
                            item("Second headline", "https://x.example/b", "G1", "", "pt"),
                        ],
                    },
                    {
                        "key": "tech",
                        "title": "Tech",
                        "items": [
                            item(
                                "Tech headline",
                                "https://x.example/a",
                                "Ars Technica",
                                "Tech summary.",
                            )
                        ],
                    },
                    {
                        "key": "free_games",
                        "title": "Free Games",
                        "items": [
                            item("Free thing", "https://x.example/free", "Free Games Finders")
                        ],
                    },
                ],
                "warnings": ["1/5 feeds failed: Dead"],
            },
        ),
    ]


def test_slogan_is_deterministic_by_day_of_year():
    assert slogan_for(date(2026, 11, 27)) == SLOGANS[331 % len(SLOGANS)]


def test_full_edition_layout_and_content():
    html = render_edition(full_outcomes(), NOW)
    for needle in (
        "Ministry of</span> Truth",
        "Friday, 27 November 2026",
        "No. 331",
        "Belo Horizonte",
        "Rain",
        "Sat",
        "14:00",
        "Show A",
        "ETA 09:12",
        "1 alert firing",
        "ZpoolUsageHigh",
        "41.2%",
        "Lead headline",
        'class="lead"',
        'lang="pt"',
        "Second headline",
        "Tech headline",
        'href="https://x.example/a"',
        "Free of charge",
        "Free thing",
        "Corrections",
        "1/5 feeds failed: Dead",
        "regrets nothing",
        "Feriados",
        'class="coffee"',
        'class="dogear"',
        'class="crumple"',
        'class="creases"',
    ):
        assert needle in html, needle
    assert html.index("Lead headline") < html.index("Second headline")
    assert "Free thing" in html and html.count("Free thing") == 1  # classified only, not a group
    assert "<script>x</script>" not in html and "&lt;script&gt;" in html
    assert "<style>" in html and 'href="/archive"' in html
    assert "prefers-color-scheme" not in html


def test_failed_sections_are_listed_in_corrections_and_edition_still_renders():
    failed = Outcome(
        "news", "News", False, None, "RuntimeError: all feeds failed", 9, "RuntimeError"
    )
    weather_failed = Outcome("weather", "Weather", False, None, "TimeoutError", 9, "TimeoutError")
    html = render_edition([weather_failed, failed], NOW)
    assert "Corrections" in html and "News is unavailable today (RuntimeError)" in html
    assert "all feeds failed" not in html
    assert "Unavailable today" in html
    assert "Ministry of</span> Truth" in html


def test_no_corrections_block_when_everything_worked():
    outcomes = [o for o in full_outcomes() if o.name != "news"]
    assert "Corrections" not in render_edition(outcomes, NOW)


def test_safe_filter_only_used_for_inlined_css():
    root = Path(ministry_of_truth.__file__).parent / "templates"
    hits = []
    for path in root.rglob("*.j2"):
        for line in path.read_text("utf-8").splitlines():
            if "|safe" in line.replace(" ", "") or "|mark_safe" in line:
                hits.append((path.name, line.strip()))
    assert hits == [("edition.html.j2", "<style>{{ css|safe }}</style>")]


def test_hostile_values_are_escaped_everywhere():
    evil1 = "<img src=x onerror=1>"
    evil2 = '"><script>alert(1)</script>'
    outcomes = full_outcomes()
    weather, agenda, _, status, news = (
        outcomes[0],
        outcomes[1],
        outcomes[2],
        outcomes[3],
        outcomes[4],
    )
    weather.data["label"] = evil1
    weather.data["current"]["summary"] = evil2
    weather.data["days"][1]["label"] = evil1
    agenda.data["events"][0]["title"] = evil1
    agenda.data["events"][0]["source"] = evil2
    status.data["alerts"][0]["name"] = evil2
    status.data["verdict"] = evil1
    first = news.data["groups"][0]["items"][0]
    first["title"], first["summary"], first["source"] = evil1, evil2, evil1
    news.data["groups"][1]["items"][0]["title"] = evil2
    news.data["groups"][2]["items"][0]["title"] = evil1
    news.data["warnings"] = [evil2]
    html = render_edition(outcomes, NOW)
    assert "<img" not in html
    assert "<script>alert" not in html
    assert '"><script' not in html
    assert "&lt;img src=x onerror=1&gt;" in html


def test_non_http_link_is_not_emitted_as_href():
    outcomes = full_outcomes()
    groups = outcomes[4].data["groups"]
    groups[0]["items"][0]["link"] = "javascript:alert(1)"
    groups[0]["items"][1]["link"] = "JaVaScript:alert(2)"
    groups[1]["items"][0]["link"] = "data:text/html,x"
    groups[2]["items"][0]["link"] = "javascript:alert(3)"
    html = render_edition(outcomes, NOW)
    assert not re.search(r'href="\s*(javascript|data):', html, re.I)
    for title in ("Lead headline", "Second headline", "Tech headline", "Free thing"):
        assert title in html


def games_outcome(games, warnings=()):
    return ok("games", "Approved Deviations", {"games": games, "warnings": list(warnings)})


def game(name, url, description="desc", lang="pt"):
    return {"name": name, "url": url, "description": description, "lang": lang}


def test_games_box_lists_links_tags_and_descriptions():
    outcomes = [
        games_outcome(
            [
                game("Termo", "https://term.ooo/", "Uma palavra.", "pt"),
                game("Wordle", "https://w.example/", "Five letters.", "en"),
            ]
        )
    ]
    html = render_edition(outcomes, NOW)
    for needle in (
        "Approved Deviations",
        '<a href="https://term.ooo/">Termo</a>',
        "Uma palavra.",
        '<li class="col" lang="en">',
        ">PT<",
        ">EN<",
    ):
        assert needle in html, needle
    assert html.index("Termo") < html.index("Wordle")
    assert "No deviations approved today." not in html


def test_games_box_empty_state():
    html = render_edition([games_outcome([])], NOW)
    assert "Approved Deviations" in html and "No deviations approved today." in html


def test_dead_game_warning_goes_to_corrections():
    line = "Termo could not be reached. Its existence is under review."
    html = render_edition([games_outcome([game("Termo", "https://term.ooo/")], [line])], NOW)
    assert "Corrections" in html and line in html
    assert '<a href="https://term.ooo/">Termo</a>' in html  # still listed


def test_game_url_only_linked_when_http():
    html = render_edition([games_outcome([game("Evil", "javascript:alert(1)")])], NOW)
    assert "javascript:" not in html and "Evil" in html
