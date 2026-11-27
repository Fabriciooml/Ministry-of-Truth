from __future__ import annotations

from datetime import datetime
from importlib import resources

from jinja2 import Environment, PackageLoader

from .sections.base import Outcome
from .slogans import slogan_for

env = Environment(loader=PackageLoader("ministry_of_truth", "templates"), autoescape=True)


def _dash(value: object) -> object:
    return "–" if value is None else value


env.filters["dash"] = _dash


def _corrections(outcomes: list[Outcome]) -> list[str]:
    lines = []
    for o in outcomes:
        if not o.ok:
            lines.append(f"{o.title} is unavailable today ({o.public_error or 'unavailable'}).")
        else:
            lines.extend(o.data.get("warnings", []))
    return lines


def render_edition(outcomes: list[Outcome], now: datetime) -> str:
    css = resources.files("ministry_of_truth").joinpath("static/paper.css").read_text("utf-8")
    by_name = {o.name: o for o in outcomes}
    news = by_name.get("news")
    groups = news.data["groups"] if news and news.ok else []
    weather = by_name.get("weather")
    return env.get_template("edition.html.j2").render(
        outcomes=outcomes,
        by_name=by_name,
        rail=[o for o in outcomes if o.name != "news"],
        news=news,
        news_groups=[g for g in groups if g["key"] != "free_games"],
        free_games=next((g for g in groups if g["key"] == "free_games"), None),
        corrections=_corrections(outcomes),
        place=weather.data["label"] if weather and weather.ok else "",
        issue=now.timetuple().tm_yday,
        css=css,
        dateline=now.strftime("%A, %d %B %Y"),
        slogan=slogan_for(now.date()),
        generated_at=now.strftime("%H:%M %Z"),
    )
