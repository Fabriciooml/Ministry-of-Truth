from __future__ import annotations

from .agenda import AgendaSection
from .base import Section
from .games import GamesSection
from .news import NewsSection
from .releases import ReleasesSection
from .status import StatusSection
from .weather import WeatherSection

REGISTRY: dict[str, Section] = {
    s.name: s
    for s in (
        WeatherSection(),
        AgendaSection(),
        GamesSection(),
        ReleasesSection(),
        StatusSection(),
        NewsSection(),
    )
}
